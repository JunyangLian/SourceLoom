"""Personal Agent（Beta 5.4A / v0.13 架构瘦身）主动跟进门面与后台调度服务。

具体实现按职责拆分至：
- followup_rules：请求模型、常量、纯函数规则抽取与评价、基础状态辅助；
- followup_review：版本扫描、待复核队列、模型复核与换版重绑引擎；
- followup_store：跟进 CRUD、卡片投影、反馈核验、v19/v20 兼容迁移。
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from typing import Any, Callable

from .. import db, store
from . import resume_model
from .followup_review import (
    _attempt_once_rebind,
    _available_versions,
    _check_version,
    _claim_review,
    _clause_occurrence_count,
    _completion_once,
    _dependency_alive,
    _finding_blockers,
    _followup_active,
    _handle_existing_review,
    _has_complete_evidence,
    _invalidate_finding,
    _load_version_for_review,
    _mark_once_evidence_lost,
    _model_judgement,
    _once_required_hashes,
    _process_pending_reviews,
    _process_versions,
    _queue_pending_review,
    _rebind_finding,
    _reconcile_once_findings,
    _record_candidate,
    _recover_stale_reviews,
    _resolve_scope,
    _scope_blocked_for_findings,
    _stored_heading,
    _subject_in_version,
    _version_gone_reason,
)
from .followup_rules import (
    BASE_BACKOFF_S,
    DEFAULT_INTERVAL_S,
    DEFAULT_MAX_FOLLOWUPS,
    DEFAULT_MAX_VERSIONS,
    INITIAL_BATCH,
    LOOKBACK_BATCH,
    LOOKBACK_WINDOW_S,
    MAX_BACKOFF_S,
    MAX_DIRECT_REFS,
    MAX_NEAR_REFS,
    MAX_REVIEW_ATTEMPTS,
    MODEL_MAX_CALLS_PER_RUN,
    MODEL_TOTAL_BUDGET_S,
    PENDING_REVIEW_BATCH,
    STALE_CLAIM_S,
    _Clause,
    _REVIEW_DEFER_ERRORS,
    _SILENCE_TEXT,
    _STOP_REASON_TEXT,
    CreateFollowupRequest,
    FollowupFeedbackRequest,
    FollowupSettingsRequest,
    SuggestFollowupRequest,
    _build_ref,
    _candidate_key,
    _clause_hash,
    _current_version_for_asset,
    _cursor_tuple,
    _decode_cursor,
    _due_reached,
    _encode_cursor,
    _ensure_baseline,
    _evaluate_clause,
    _evidence_payload,
    _existing_conditions,
    _expand_qualifiers,
    _expire_if_due,
    _expiry_note,
    _followup_conditions,
    _followup_display_title,
    _gap_action,
    _has_column,
    _hash_key,
    _infer_blockers,
    _json_dict,
    _json_list,
    _legacy_blockers,
    _legacy_review_key,
    _load_followup,
    _local_summary,
    _location_label,
    _new_stats,
    _prepare,
    _review_key,
    _scope_fingerprint,
    _shift_iso,
    _split_words,
    _stop_followup,
    _uid,
    extract_clauses,
    get_state,
    judge_clause,
    record_error,
    status,
    suggest_from_text,
)
from .followup_store import (
    _build_followup_card,
    _card_finding,
    _check_idempotency,
    _followup_scope_dead,
    _project_finding,
    _project_followup,
    _refresh_finding,
    _restore_after_wrong_link,
    _validate_scope,
    compat_v19_records,
    compat_v20_records,
    conversation_followup_counts,
    create_followup,
    feedback_finding,
    get_followup,
    handle_task_deleted,
    list_findings,
    list_followups,
    list_followups_overview,
    mark_followup_seen,
    reconcile_orphans,
    retry_finding,
    set_followup_status,
    suggest_followup,
    update_settings,
    verify_finding_evidence,
)

def run_once(
    conn,
    *,
    max_followups: int = DEFAULT_MAX_FOLLOWUPS,
    max_versions: int = DEFAULT_MAX_VERSIONS,
    use_model: bool = True,
    semantic_recall: bool = True,
    now: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """后台一轮：先核对范围与停止条件，再按复合游标前向核对有限批次，并用独立预算做回看补查。"""
    state = get_state(conn)
    if not state["enabled"]:
        return {"paused": True, "followups": 0, **_new_stats()}
    now_ts = (now or store.now_iso_us)()
    now_dt = datetime.fromisoformat(now_ts)
    _ensure_baseline(conn, now_ts)
    budget = resume_model.ResumeBudget(
        total_s=MODEL_TOTAL_BUDGET_S, cutoff_s=MODEL_TOTAL_BUDGET_S - 2, max_model_calls=MODEL_MAX_CALLS_PER_RUN
    ) if use_model else None
    rows = conn.execute(
        """
        SELECT * FROM pa_followups
        WHERE status = 'active'
        ORDER BY COALESCE(last_checked_at, '') ASC, created_at ASC
        LIMIT ?
        """,
        (max(1, min(100, max_followups)),),
    ).fetchall()
    totals = {"followups": 0, "stopped": 0, **_new_stats()}
    for row in rows:
        followup = dict(row)
        fid = str(followup["followup_id"])
        # 显式限定的范围失效时阻断（不退化成全部资料），并关停跟进
        source_id, blocked = _resolve_scope(conn, followup)
        if blocked:
            with conn:
                _stop_followup(conn, fid, "cancelled", blocked, now_ts)
            totals["stopped"] += 1
            continue
        if _due_reached(followup, now_dt):
            _expire_if_due(conn, followup, now_ts=now_ts, now_dt=now_dt)
            totals["stopped"] += 1
            continue
        subject = str(followup["subject"] or "")
        cursor = _json_dict(followup.get("cursor_json"))
        after: tuple[str, str, str] | None
        if cursor.get("at"):
            after = (str(cursor["at"]), str(cursor.get("version_id") or ""), str(cursor.get("location_id") or ""))
        else:
            baseline = str(state.get("baseline_at") or followup["created_at"])
            after = (max(baseline, str(followup["created_at"])), "", "")
        stats = _new_stats()
        # 正向进度：严格位于游标之后，批次填满时游标推进到最后一项，下一轮继续
        forward = _available_versions(conn, after=after, limit=max_versions, source_id=source_id, subject=subject)
        stopped = _process_versions(
            conn, followup=followup, versions=forward, now_ts=now_ts, now_dt=now_dt, budget=budget, stats=stats,
            semantic_recall=semantic_recall,
        )
        new_cursor = _cursor_tuple(forward[-1]) if forward else after
        # 回看补查：覆盖游标之前最近 24 小时内“已观察但延迟确认”的版本，与正向分开计预算
        lookback_from = str(followup.get("lookback_at") or _shift_iso(new_cursor[0], -LOOKBACK_WINDOW_S))
        lookback_until = new_cursor[0]
        lookback = _available_versions(
            conn, after=(lookback_from, "", ""), until_at=lookback_until, limit=LOOKBACK_BATCH, source_id=source_id, subject=subject
        ) if (not stopped and lookback_from < lookback_until) else []
        if lookback:
            _process_versions(
                conn, followup=followup, versions=lookback, now_ts=now_ts, now_dt=now_dt, budget=budget, stats=stats,
                semantic_recall=semantic_recall,
            )
        lookback_next = _cursor_tuple(lookback[-1])[0] if len(lookback) >= LOOKBACK_BATCH else _shift_iso(lookback_until, -LOOKBACK_WINDOW_S)
        with conn:
            conn.execute(
                "UPDATE pa_followups SET cursor_json = ?::jsonb, checked_until = ?, lookback_at = ?, last_checked_at = ?, last_check_count = ?, updated_at = ? WHERE followup_id = ? AND status = 'active'",
                (
                    json.dumps({"at": new_cursor[0], "version_id": new_cursor[1], "location_id": new_cursor[2]}),
                    new_cursor[0],
                    lookback_next,
                    now_ts,
                    int(stats["versions"]),
                    now_ts,
                    fid,
                ),
            )
        totals["followups"] += 1
        for k in _new_stats():
            totals[k] += int(stats[k])
    # 已结束的一次性跟进：只对原发现做同资产新版重绑或失效，不重新开启全库搜索
    _reconcile_once_findings(conn, now_ts=now_ts, stats=totals)
    # 待复核近似候选：独立于游标与回看窗口续跑；预算不足或模型不可用时留待下一轮
    _process_pending_reviews(conn, now_ts=now_ts, now_dt=now_dt, budget=budget, stats=totals)
    with conn:
        conn.execute("UPDATE pa_followup_state SET last_run_at = ?, last_error = NULL, updated_at = ? WHERE singleton_id = 1", (now_ts, now_ts))
    return {"paused": False, **totals}


class FollowupService:
    """独立后台线程：按间隔与索引唤醒信号做有限批次核对；异常退避，可取消，崩溃后按游标补查。"""

    def __init__(self, store_path: str | None = None, *, interval_s: float = DEFAULT_INTERVAL_S) -> None:
        self.store_path = store_path
        self.interval_s = max(1.0, float(interval_s))
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._backoff = 0.0
        self.last_stats: dict[str, Any] | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="pa-followups", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def wake(self, _source_id: str | None = None) -> None:
        """索引完成等外部信号只用于唤醒；实际核对仍以数据库现状为准。"""
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self.interval_s + self._backoff)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                conn = db.connect(self.store_path)
                try:
                    self.last_stats = run_once(conn)
                finally:
                    conn.close()
                self._backoff = 0.0
            except Exception as exc:  # noqa: BLE001 - 后台失败退避重试，不向前端抛出
                self._backoff = min(MAX_BACKOFF_S, (self._backoff or BASE_BACKOFF_S) * 2)
                record_error(self.store_path, exc)
                time.sleep(0.05)
