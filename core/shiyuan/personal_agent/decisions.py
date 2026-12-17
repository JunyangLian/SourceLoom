"""Personal Agent（Beta 4）只读方案评估、只追加决策持久化及依据变更核验服务。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .. import store
from . import decision_rules, evidence
from .models import DecisionCreateRequest, DecisionEvaluateRequest, PaError

_REF_FIELDS = (
    "source_id",
    "location_id",
    "asset_id",
    "version_id",
    "chunk_id",
    "start",
    "end",
    "normalization",
    "quote_hash",
)


def _canon_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _archive_ref(ref: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(ref, dict):
        return None
    out: dict[str, Any] = {}
    for k in _REF_FIELDS:
        if k in ref:
            out[k] = ref[k]
    return out


def _archive_cell(cell: dict[str, Any]) -> dict[str, Any]:
    raw_ex = cell.get("extracted")
    extracted = (
        {
            "value": raw_ex.get("value"),
            "range_high": raw_ex.get("range_high"),
            "unit": raw_ex.get("unit"),
            "unit_family": raw_ex.get("unit_family"),
            "operator": raw_ex.get("operator"),
            "negated": bool(raw_ex.get("negated", False)),
        }
        if isinstance(raw_ex, dict)
        else None
    )
    raw_sp = cell.get("selected_span")
    selected_span = (
        {"start": int(raw_sp["start"]), "end": int(raw_sp["end"])}
        if isinstance(raw_sp, dict) and "start" in raw_sp and "end" in raw_sp
        else None
    )
    raw_cit = cell.get("citation")
    citation = (
        {
            "ref": _archive_ref(raw_cit.get("ref")),
            "name": Path(str(raw_cit.get("name") or "")).name,
            "version_id": raw_cit.get("version_id"),
            "page": raw_cit.get("page"),
            "sheet": raw_cit.get("sheet"),
            "relation_mode": raw_cit.get("relation_mode") or "same_metric",
            "confirmed": bool(raw_cit.get("confirmed", False)),
        }
        if isinstance(raw_cit, dict)
        else None
    )
    return {
        "option_id": cell.get("option_id"),
        "constraint_id": cell.get("constraint_id"),
        "status": cell.get("status"),
        "status_label": cell.get("status_label"),
        "reason_code": cell.get("reason_code"),
        "reason": cell.get("reason"),
        "next_question": cell.get("next_question"),
        "display_value": cell.get("display_value"),
        "extracted": extracted,
        "selected_span": selected_span,
        "candidates": [],
        "citation": citation,
    }


def _archive_evaluation(evaluation: dict[str, Any]) -> dict[str, Any]:
    """严格字段白名单投影：不归档原文 snippet、完整候选数组或本地磁盘路径。"""
    archived: dict[str, Any] = {
        "rule_version": evaluation.get("rule_version"),
        "recommended_option": None,
        "summary_text": evaluation.get("summary_text"),
        "both_passed": bool(evaluation.get("both_passed", False)),
        "comparison_note": evaluation.get("comparison_note"),
        "option_summaries": [dict(s) for s in list(evaluation.get("option_summaries") or [])],
        "cells": [_archive_cell(c) for c in list(evaluation.get("cells") or []) if isinstance(c, dict)],
        "open_questions": list(evaluation.get("open_questions") or []),
    }
    if "fingerprint" in evaluation:
        archived["fingerprint"] = evaluation["fingerprint"]
    return archived


def _decision_fingerprint(
    *,
    task_id: str,
    revision: int,
    question: str,
    options: list[dict[str, Any]],
    constraints: list[dict[str, Any]],
    bindings: list[dict[str, Any]],
    evaluation: dict[str, Any],
) -> str:
    """生成绑定检查点、输入、已核验原文身份、确认状态与规则结论的确定性指纹（不含易变 checked_at 与原始 snippet）。"""
    spec_by_id = {c["constraint_id"]: decision_rules._constraint_spec(c) for c in constraints}  # noqa: SLF001
    norm_constraints = []
    for c in constraints:
        cs = spec_by_id[c["constraint_id"]]
        norm_constraints.append(
            {
                **c,
                "start_event": decision_rules._normalize_start_event(c.get("start_event")),  # noqa: SLF001
                "scope_note": decision_rules._parse_scope_note(c.get("scope_note")) or c.get("scope_note"),  # noqa: SLF001
                "source_ref": _archive_ref(c.get("source_ref")),
                "canonical_unit": cs["canonical_unit"],
                "canonical_interval": [str(x) if x is not None else None for x in cs["interval"]],
            }
        )
    archived_eval = _archive_evaluation(evaluation)
    return _canon_hash(
        {
            "task_id": task_id,
            "revision": revision,
            "rule_version": decision_rules.RULE_VERSION,
            "question": question,
            "options": options,
            "constraints": norm_constraints,
            "constraint_provenance": list(evaluation.get("constraint_provenance") or []),
            "bindings": [{**b, "ref": _archive_ref(b.get("ref"))} for b in bindings],
            "evaluation": archived_eval,
        }
    )


def _save_payload_digest(req: DecisionCreateRequest) -> str:
    return _canon_hash(
        {
            "task_id": req.task_id,
            "base_revision": req.base_revision,
            "question": req.question,
            "options": [o.model_dump() for o in req.options],
            "constraints": [c.model_dump() for c in req.constraints],
            "bindings": [b.model_dump() for b in req.bindings],
            "fingerprint": req.fingerprint,
            "choice": req.choice,
            "rationale": req.rationale,
            "next_step": req.next_step,
        }
    )


def _collect_all_refs(req: DecisionEvaluateRequest) -> list[dict[str, Any]]:
    refs_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    for b in req.bindings:
        d = b.ref.model_dump()
        refs_by_key[evidence.ref_identity(d)] = d
    for c in req.constraints:
        if c.source_ref is not None:
            d = c.source_ref.model_dump()
            refs_by_key[evidence.ref_identity(d)] = d
    return list(refs_by_key.values())


def _compute_in_snapshot(conn, req: DecisionEvaluateRequest) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """在既有事务（只读快照或写锁内）验证检查点、核验引用当前有效并运行纯规则计算。"""
    task_row = conn.execute(
        "SELECT task_id, source_id, revision FROM pa_tasks WHERE task_id = ?",
        (req.task_id,),
    ).fetchone()
    if task_row is None:
        raise PaError(404, "task_not_found", "任务不存在或已删除")

    current_rev = int(task_row["revision"])
    if current_rev != req.base_revision:
        raise PaError(
            409,
            "revision_conflict",
            "任务已在其他窗口更新，请重新核对最新检查点后再评估或保存决定。",
            {"current_revision": current_rev},
        )

    _, scope_issue = evidence.resolve_scope(conn, task_row["source_id"])
    if scope_issue is not None:
        raise PaError(409, "scope_unavailable", scope_issue["message"], {"scope_issue": scope_issue})

    cp_row = conn.execute(
        "SELECT evidence_refs FROM pa_checkpoints WHERE task_id = ? AND revision = ?",
        (req.task_id, current_rev),
    ).fetchone()
    if cp_row is None:
        raise PaError(404, "task_not_found", "任务检查点不存在")

    saved_by_key = {
        evidence.ref_identity(item): dict(item)
        for item in list(cp_row["evidence_refs"] or [])
    }

    input_refs = _collect_all_refs(req)
    refs_to_verify: list[dict[str, Any]] = []
    for raw_ref in input_refs:
        rk = evidence.ref_identity(raw_ref)
        if rk not in saved_by_key:
            raise PaError(
                409,
                "reference_not_in_checkpoint",
                "所选依据尚未保存到当前任务检查点，请先点击「保存进度」再评估方案。",
            )
        refs_to_verify.append(saved_by_key[rk])

    verified_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    checked_at = store.now_iso_us()
    if refs_to_verify:
        verified = evidence.verify_references(conn, refs_to_verify, task_row["source_id"])
        checked_at = verified["checked_at"]
        changed_names: list[str] = []
        for item in verified["items"]:
            if item["state"] != "current" or not item.get("snippet"):
                changed_names.append(item.get("current_name") or item["name"])
            verified_by_key[evidence.ref_identity(item["ref"])] = item
        if changed_names:
            raise PaError(
                409,
                "reference_changed",
                f"以下所选依据已变化、待确认或不可用（{'、'.join(changed_names)}），请先处理「需要复核」依据后再继续。",
                {"affected": changed_names},
            )

    options_raw = [o.model_dump() for o in req.options]
    constraints_raw = [c.model_dump() for c in req.constraints]
    bindings_raw = [b.model_dump() for b in req.bindings]

    evaluation = decision_rules.evaluate_matrix(
        options=options_raw,
        constraints=constraints_raw,
        bindings=bindings_raw,
        verified_by_ref_key=verified_by_key,
        ref_key_fn=evidence.ref_identity,
    )
    fp = _decision_fingerprint(
        task_id=req.task_id,
        revision=current_rev,
        question=req.question,
        options=options_raw,
        constraints=constraints_raw,
        bindings=bindings_raw,
        evaluation=evaluation,
    )
    evaluation.pop("constraint_provenance", None)
    evaluation["fingerprint"] = fp

    result = {
        "task_id": req.task_id,
        "revision": current_rev,
        "checked_at": checked_at,
        "question": req.question,
        "options": options_raw,
        "constraints": constraints_raw,
        "bindings": bindings_raw,
        "evaluation": evaluation,
        "fingerprint": fp,
    }
    return result, refs_to_verify


def evaluate_decision(conn, req: DecisionEvaluateRequest) -> dict[str, Any]:
    """只读评估双方案对硬约束的满足情况，绝不写入数据库。"""
    with evidence.readonly_snapshot(conn):
        result, _ = _compute_in_snapshot(conn, req)
        return result


def _check_existing_decision(conn, request_id: str, expected_hash: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT decision_id, task_id, task_revision, request_hash, choice, created_at"
        " FROM pa_decisions WHERE request_id = ?",
        (request_id,),
    ).fetchone()
    if row is None:
        return None
    if row["request_hash"] != expected_hash:
        raise PaError(409, "request_id_reused", "该决策请求编号已用于其他保存内容，请刷新后重试")
    return {
        "decision_id": row["decision_id"],
        "task_id": row["task_id"],
        "task_revision": int(row["task_revision"]),
        "choice": row["choice"],
        "created_at": row["created_at"],
        "deduplicated": True,
    }


def save_decision(conn, req: DecisionCreateRequest) -> dict[str, Any]:
    """经用户确认后重算并校验指纹，保存只追加决定记录（不覆盖历史，不自动修改任务检查点）。"""
    req_hash = _save_payload_digest(req)
    replay = _check_existing_decision(conn, req.request_id, req_hash)
    if replay is not None:
        return replay

    if req.choice in ("A", "B") and not req.rationale.strip():
        raise PaError(422, "rationale_required", "选择最终方案时请写明决策理由，方便后续回溯。")

    decision_id = store.new_id("pad")
    now = store.now_iso_us()

    try:
        with conn:
            locked = conn.execute(
                "SELECT task_id, revision FROM pa_tasks WHERE task_id = ? FOR UPDATE",
                (req.task_id,),
            ).fetchone()
            if locked is None:
                raise PaError(404, "task_not_found", "任务不存在或已删除")

            computed, _ = _compute_in_snapshot(conn, req)
            if computed["fingerprint"] != req.fingerprint:
                raise PaError(
                    409,
                    "fingerprint_mismatch",
                    "方案约束、依据状态或原文内容在评估后发生变化，已暂停保存。请先重新评估并核对最新结果。",
                    {"current_fingerprint": computed["fingerprint"]},
                )

            conn.execute(
                "INSERT INTO pa_decisions (decision_id, task_id, task_revision, request_id, request_hash,"
                " question, options_json, constraints_json, bindings_json, evaluation_json,"
                " rule_version, fingerprint, choice, rationale, next_step, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    decision_id,
                    req.task_id,
                    computed["revision"],
                    req.request_id,
                    req_hash,
                    req.question,
                    Jsonb(computed["options"]),
                    Jsonb(computed["constraints"]),
                    Jsonb(computed["bindings"]),
                    Jsonb(_archive_evaluation(computed["evaluation"])),
                    decision_rules.RULE_VERSION,
                    computed["fingerprint"],
                    req.choice,
                    req.rationale,
                    req.next_step,
                    now,
                ),
            )
    except psycopg.errors.UniqueViolation as exc:
        replay = _check_existing_decision(conn, req.request_id, req_hash)
        if replay is not None:
            return replay
        raise PaError(409, "request_id_reused", "该决策请求编号已用于其他保存内容") from exc

    return {
        "decision_id": decision_id,
        "task_id": req.task_id,
        "task_revision": computed["revision"],
        "choice": req.choice,
        "fingerprint": computed["fingerprint"],
        "created_at": now,
    }


def list_decisions(conn, task_id: str, *, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    """只读分页返回该任务的决策历史：区分「当时的决定」与「当前依据状态」，原依据变化只标待复核、绝不篡改历史记录。"""
    with evidence.readonly_snapshot(conn):
        task_row = conn.execute(
            "SELECT task_id, source_id, revision FROM pa_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if task_row is None:
            raise PaError(404, "task_not_found", "任务不存在或已删除")

        current_task_rev = int(task_row["revision"])
        total = conn.execute(
            "SELECT COUNT(*) FROM pa_decisions WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0]

        rows = conn.execute(
            "SELECT decision_id, task_id, task_revision, question, options_json, constraints_json,"
            " bindings_json, evaluation_json, rule_version, fingerprint, choice, rationale, next_step, created_at"
            " FROM pa_decisions WHERE task_id = ?"
            " ORDER BY created_at DESC, decision_id DESC LIMIT ? OFFSET ?",
            (task_id, limit, offset),
        ).fetchall()

        cp_cache: dict[int, dict[tuple[Any, ...], dict[str, Any]]] = {}

        def _saved_meta(rev: int) -> dict[tuple[Any, ...], dict[str, Any]]:
            if rev not in cp_cache:
                cp = conn.execute(
                    "SELECT evidence_refs FROM pa_checkpoints WHERE task_id = ? AND revision = ?",
                    (task_id, rev),
                ).fetchone()
                cp_cache[rev] = {
                    evidence.ref_identity(it): dict(it)
                    for it in list((cp["evidence_refs"] if cp else None) or [])
                }
            return cp_cache[rev]

        items: list[dict[str, Any]] = []
        for row in rows:
            bindings = list(row["bindings_json"] or [])
            constraints = list(row["constraints_json"] or [])
            cp_meta = _saved_meta(int(row["task_revision"]))

            refs_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
            for b in bindings:
                rk = evidence.ref_identity(b["ref"])
                raw = dict(cp_meta.get(rk) or b["ref"])
                refs_by_key[rk] = raw
            for c in constraints:
                if c.get("source_ref"):
                    rk = evidence.ref_identity(c["source_ref"])
                    raw = dict(cp_meta.get(rk) or c["source_ref"])
                    refs_by_key[rk] = raw

            ref_list = list(refs_by_key.values())
            if ref_list:
                verified = evidence.verify_references(conn, ref_list, task_row["source_id"])
                checked_at = verified["checked_at"]
                scope_issue = verified["scope_issue"]
                item_states = verified["items"]
            else:
                _, scope_issue = evidence.resolve_scope(conn, task_row["source_id"])
                checked_at = store.now_iso_us()
                item_states = []

            affected_items = [
                {
                    "name": it.get("current_name") or it["name"],
                    "state": it["state"],
                    "reason": it.get("reason"),
                    "ref": it["ref"],
                }
                for it in item_states
                if it["state"] != "current"
            ]
            stale_task_revision = int(row["task_revision"]) != current_task_rev
            needs_review = bool(affected_items) or scope_issue is not None or stale_task_revision

            if affected_items:
                summary_status = f"依据已变化或不可用（{len(affected_items)} 处），待复核"
            elif scope_issue is not None:
                summary_status = f"原知识库范围不可用（{scope_issue['message']}）"
            elif stale_task_revision:
                summary_status = f"任务已演进至第 {current_task_rev} 版（记录于第 {row['task_revision']} 版），建议复核"
            elif ref_list:
                summary_status = "所依赖全部依据当前版本未变"
            else:
                summary_status = "本次决定未绑定原文依据（仅记录人工设定或暂缓说明）"

            projected_items: list[dict[str, Any]] = []
            for it in item_states:
                item_copy = dict(it)
                if item_copy["state"] != "current" or scope_issue is not None:
                    item_copy["snippet"] = None
                    item_copy["saved_snippet"] = None
                    item_copy["saved_excerpt_available"] = False
                    item_copy["path"] = None
                    item_copy["current_preview"] = None
                projected_items.append(item_copy)

            safe_constraints = [
                {
                    **c,
                    "source_ref": _archive_ref(c.get("source_ref")),
                }
                for c in constraints
            ]
            safe_bindings = [
                {
                    **b,
                    "ref": _archive_ref(b.get("ref")),
                }
                for b in bindings
            ]

            items.append(
                {
                    "decision_id": row["decision_id"],
                    "task_id": row["task_id"],
                    "task_revision": int(row["task_revision"]),
                    "rule_version": row["rule_version"],
                    "fingerprint": row["fingerprint"],
                    "created_at": row["created_at"],
                    "recorded": {
                        "question": row["question"],
                        "options": list(row["options_json"] or []),
                        "constraints": safe_constraints,
                        "bindings": safe_bindings,
                        "evaluation": _archive_evaluation(dict(row["evaluation_json"] or {})),
                        "choice": row["choice"],
                        "rationale": row["rationale"],
                        "next_step": row["next_step"],
                    },
                    "current_evidence_status": {
                        "checked_at": checked_at,
                        "needs_review": needs_review,
                        "stale_task_revision": stale_task_revision,
                        "scope_issue": scope_issue,
                        "summary": summary_status,
                        "affected_items": affected_items,
                        "items": projected_items,
                    },
                }
            )

        return {
            "task_id": task_id,
            "current_revision": current_task_rev,
            "items": items,
            "total": int(total),
            "limit": limit,
            "offset": offset,
        }
