"""Beta 5.4B：待复核近似候选公平续跑、完成条件共用、v20->v21 兼容与应用内跟进接口回归。"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import date, datetime, timedelta

import psycopg
import pytest

from shiyuan import db, knowledge, migrations, store
from shiyuan.personal_agent import followups
from test_personal_agent_beta54a_followups import (
    BASE,
    FU,
    XINGQIAO_RULE,
    _add_doc,
    _configure_external_model,
    _create,
    _findings,
    _index,
    _ready,
    _run,
    _uid,
    fu_env,
)

PARAPHRASE = "星桥研究规定：剔除作答时长低于 30 秒的受试者。"
OVERVIEW = f"{FU}/overview"


def _provider(env, monkeypatch, *, selected=None, error=None, delay: float = 0.0, calls: list | None = None):
    _configure_external_model(env["conn"])
    log = calls if calls is not None else []

    def stub(settings, messages, timeout, **kwargs):
        log.append(1)
        if delay:
            time.sleep(delay)
        if error is not None:
            raise error
        return json.dumps({"selected_ids": ["C1"] if selected is None else selected})

    monkeypatch.setattr(knowledge, "_request", stub)
    return log


def _add_paraphrase(env, name: str = "补充.md", body: str = PARAPHRASE):
    return _add_doc(env, "lib_b", env["src_b"], name, "# 组会纪要\n" + body + "\n")


def _cards(client) -> dict:
    resp = client.get(OVERVIEW)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _overview_card(client, fid: str) -> dict:
    data = _cards(client)
    found = [c for c in data["items"] if c["followup_id"] == fid]
    cursor = data["next_cursor"] if not found else None
    while not found and cursor:
        nxt = client.get(OVERVIEW, params={"cursor": cursor}).json()
        found = [c for c in nxt["items"] if c["followup_id"] == fid]
        cursor = nxt["next_cursor"]
    if not found:
        raise AssertionError(f"overview 中找不到跟进 {fid}")
    return found[0]


# ---- 第 1 节三项转移补测 ----


def test_transition_existing_paraphrase(fu_env, monkeypatch):
    client = fu_env["client"]
    calls = _provider(fu_env, monkeypatch)
    _add_paraphrase(fu_env)
    fid = _create(client)["followup_id"]
    for _ in range(3):
        _run(client)
    assert len(calls) == 1 and len(_ready(client, fid)) == 1


def test_transition_budget_continues(fu_env, monkeypatch):
    client = fu_env["client"]
    calls = _provider(fu_env, monkeypatch)
    ids = [_create(client, gap_text=f"星桥研究报告{i}需要样本排除标准")["followup_id"] for i in range(5)]
    _add_paraphrase(fu_env)
    counts = []
    for _ in range(3):
        _run(client)
        counts.append((len(calls), sum(len(_ready(client, fid)) for fid in ids)))
    assert counts[0][0] <= 4 and counts[-1] == (5, 5)
    assert len(calls) == 5


def test_transition_near_round_unconfirmed(fu_env, monkeypatch):
    client = fu_env["client"]
    calls = _provider(fu_env, monkeypatch)
    fid = _create(client, gap_text="仅跟进星桥第一轮的样本排除标准", qualifiers=["第一轮", "样本排除标准"])["followup_id"]
    _add_paraphrase(fu_env)
    _run(client)
    details = client.get(f"{FU}/{fid}").json()
    cards = _ready(client, fid)
    assert details["status"] == "active"
    assert cards and all(c["provisional"] and "round_unconfirmed" in c["blockers"] for c in cards)
    assert len(calls) == 1


# ---- 同义改写的完成条件 ----


def test_paraphrase_expired_quote_is_provisional(fu_env, monkeypatch):
    client = fu_env["client"]
    _provider(fu_env, monkeypatch)
    expired = (date.today() - timedelta(days=30)).isoformat()
    fid = _create(client, gap_text="星桥问卷的样本排除标准（过期同义）")["followup_id"]
    _add_paraphrase(fu_env, "过期同义.md", PARAPHRASE.rstrip("。") + f"，有效期至 {expired}。")
    _run(client)
    card, = _ready(client, fid)
    assert card["provisional"] is True and "expired_quote" in card["blockers"]
    assert any("已过期" in p for p in card["pending"])
    assert client.get(f"{FU}/{fid}").json()["status"] == "active"


def test_paraphrase_negated_action_is_provisional(fu_env, monkeypatch):
    client = fu_env["client"]
    _provider(fu_env, monkeypatch)
    fid = _create(client, gap_text="星桥问卷的样本排除标准（否定同义）")["followup_id"]
    _add_paraphrase(fu_env, "否定同义.md", "星桥研究规定：作答时长低于 30 秒的受试者不再剔除。")
    _run(client)
    card, = _ready(client, fid)
    assert card["provisional"] is True and "negated_statement" in card["blockers"]


def test_paraphrase_different_action_is_provisional(fu_env, monkeypatch):
    client = fu_env["client"]
    _provider(fu_env, monkeypatch)
    fid = _create(client, gap_text="星桥问卷的样本排除标准（动作同义）")["followup_id"]
    _add_paraphrase(fu_env, "保留同义.md", "星桥研究规定：作答时长低于 30 秒的受试者予以保留。")
    _run(client)
    card, = _ready(client, fid)
    assert card["provisional"] is True and "action_mismatch" in card["blockers"]


def test_paraphrase_explicit_round_delivers_and_conflict_blocks(fu_env, monkeypatch):
    client = fu_env["client"]
    calls = _provider(fu_env, monkeypatch)
    ok = _create(client, gap_text="只需要第一轮问卷的星桥样本排除标准", qualifiers=["第一轮", "样本排除标准"])["followup_id"]
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "第一轮同义.md", "# 组会纪要\n## 第一轮问卷\n" + PARAPHRASE + "\n")
    _run(client)
    card, = _ready(client, ok)
    assert card["blockers"] == [] and client.get(f"{FU}/{ok}").json()["status"] == "resolved"
    assert len(calls) == 1

    bad = _create(
        client, gap_text="只需要第一轮问卷的星桥样本排除标准（轮次冲突）", qualifiers=["第一轮", "样本排除标准"]
    )["followup_id"]
    # 新跟进会看到已入库的第一轮同义句（近似候选待复核）以及第二轮冲突句（本地拦截）
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "第二轮同义.md", "# 组会纪要\n## 第二轮问卷\n" + PARAPHRASE + "\n")
    _run(client)
    assert any(c["silence_reason"] == "cohort_mismatch:第二轮" for c in _findings(client, bad))
    assert not [f for f in _ready(client, bad) if any(e["doc_name"] == "第二轮同义.md" for e in f["evidence"])]


# ---- 待复核队列：旧数据、超时、拒绝、无模型、暂停/取消/撤出、崩溃与并发 ----


def test_pending_legacy_is_not_bulk_resent_and_manual_retry_works(fu_env, monkeypatch):
    client = fu_env["client"]
    conn = fu_env["conn"]
    calls = _provider(fu_env, monkeypatch)
    _add_paraphrase(fu_env, "旧版待核实.md")
    created = _create(client, gap_text="星桥问卷的样本排除标准（旧版待核实）")
    fid = created["followup_id"]
    pending = [f for f in created["findings"] if f["review_state"] == "pending"]
    assert pending and pending[0]["pending_reason"]
    conn.execute("UPDATE pa_findings SET review_state = 'legacy' WHERE finding_id = ?", (pending[0]["finding_id"],))
    conn.commit()
    _run(client)
    assert not calls and not _ready(client, fid)
    legacy = next(f for f in _findings(client, fid) if f["finding_id"] == pending[0]["finding_id"])
    assert legacy["review_state"] == "legacy" and legacy["can_retry"] and "旧版本" in legacy["pending_reason"]
    resp = client.post(f"{BASE}/findings/{pending[0]['finding_id']}/retry")
    assert resp.status_code == 200 and resp.json()["review_state"] == "pending"
    _run(client)
    assert len(calls) == 1 and len(_ready(client, fid)) == 1


def test_pending_timeout_is_bounded_then_manual_retry(fu_env, monkeypatch):
    client = fu_env["client"]
    calls = _provider(fu_env, monkeypatch, error=TimeoutError("simulated timeout"))
    _add_paraphrase(fu_env, "超时同义.md")
    fid = _create(client, gap_text="星桥问卷的样本排除标准（超时同义）")["followup_id"]
    for _ in range(3):
        _run(client)
    assert len(calls) == 3 and not _ready(client, fid)
    finding = next(f for f in _findings(client, fid) if f["review_state"] == "exhausted")
    assert finding["can_retry"] and finding["pending_reason"]
    assert "多次未完成" in finding["summary"]
    assert client.get(f"{FU}/{fid}").json()["status"] == "active"
    _provider(fu_env, monkeypatch, selected=["C1"])
    client.post(f"{BASE}/findings/{finding['finding_id']}/retry").raise_for_status()
    _run(client)
    assert len(_ready(client, fid)) == 1


def test_pending_rejected_stays_silent_and_charged_once(fu_env, monkeypatch):
    client = fu_env["client"]
    conn = fu_env["conn"]
    calls = _provider(fu_env, monkeypatch, selected=[])
    _add_paraphrase(fu_env, "拒绝同义.md")
    fid = _create(client, gap_text="星桥问卷的样本排除标准（模型拒绝）")["followup_id"]
    for _ in range(3):
        _run(client)
    finding = next(f for f in _findings(client, fid) if f["review_state"] == "rejected")
    assert len(calls) == 1 and not finding["can_retry"]
    assert conn.execute("SELECT COUNT(*) AS n FROM cognitive_usage_ledger").fetchone()["n"] == 1
    assert not _ready(client, fid)


def test_pending_model_disabled_then_enabled(fu_env, monkeypatch):
    client = fu_env["client"]
    _add_paraphrase(fu_env, "待启用模型.md")
    fid = _create(client, gap_text="星桥问卷的样本排除标准（待启用模型）")["followup_id"]
    followups.run_once(fu_env["conn"], use_model=True)
    finding = next(f for f in _findings(client, fid) if f["review_state"] == "pending")
    assert finding["state"] == "candidate" and finding["review_attempts"] == 0
    calls = _provider(fu_env, monkeypatch, selected=["C1"])
    _run(client)
    assert len(calls) == 1 and len(_ready(client, fid)) == 1


def test_pending_pause_keeps_and_resume_continues(fu_env, monkeypatch):
    client = fu_env["client"]
    calls = _provider(fu_env, monkeypatch)
    _add_paraphrase(fu_env, "暂停同义.md")
    fid = _create(client, gap_text="星桥问卷的样本排除标准（等待时暂停）")["followup_id"]
    client.post(f"{FU}/{fid}/pause").raise_for_status()
    _run(client)
    assert not calls and not _ready(client, fid)
    kept = next(f for f in _findings(client, fid) if f["review_state"] == "pending")
    assert kept["state"] == "candidate"
    client.post(f"{FU}/{fid}/resume").raise_for_status()
    _run(client)
    assert len(calls) == 1 and len(_ready(client, fid)) == 1


def test_pending_cancel_invalidates_without_model_call(fu_env, monkeypatch):
    client = fu_env["client"]
    calls = _provider(fu_env, monkeypatch)
    _add_paraphrase(fu_env, "取消同义.md")
    fid = _create(client, gap_text="星桥问卷的样本排除标准（等待时取消）")["followup_id"]
    client.delete(f"{FU}/{fid}").raise_for_status()
    _run(client)
    assert not calls and not _ready(client, fid)
    assert "user_cancelled" in {f["silence_reason"] for f in _findings(client, fid)}


def test_pending_withdraw_invalidates_candidate(fu_env, monkeypatch):
    client = fu_env["client"]
    conn = fu_env["conn"]
    calls = _provider(fu_env, monkeypatch)
    path = _add_paraphrase(fu_env, "撤出同义.md")
    fid = _create(client, gap_text="星桥问卷的样本排除标准（等待时撤出）")["followup_id"]
    conn.execute("UPDATE asset_locations SET selected = 0 WHERE path = ?", (str(path),))
    conn.commit()
    _run(client)
    assert not calls and not _ready(client, fid)
    assert "evidence_unavailable" in {f["silence_reason"] for f in _findings(client, fid)}


def test_pending_crash_recovery(fu_env, monkeypatch):
    client = fu_env["client"]
    conn = fu_env["conn"]
    calls = _provider(fu_env, monkeypatch)
    _add_paraphrase(fu_env, "崩溃恢复.md")
    crash = _create(client, gap_text="星桥问卷的样本排除标准（崩溃恢复）")
    finding_id = next(f for f in crash["findings"] if f["review_state"] == "pending")["finding_id"]
    stale = (datetime.now() - timedelta(seconds=1200)).isoformat(timespec="microseconds")
    conn.execute(
        "UPDATE pa_findings SET state = 'reviewing', review_state = 'reviewing', claimed_at = ? WHERE finding_id = ?",
        (stale, finding_id),
    )
    conn.commit()
    _run(client)
    assert len(calls) == 1 and len(_ready(client, crash["followup_id"])) == 1
    assert conn.execute("SELECT review_attempts FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()["review_attempts"] == 1


def test_pending_stale_exhausted_is_not_retried(fu_env, monkeypatch):
    client = fu_env["client"]
    conn = fu_env["conn"]
    calls = _provider(fu_env, monkeypatch)
    _add_paraphrase(fu_env, "耗尽同义.md")
    exhausted = _create(client, gap_text="星桥问卷的样本排除标准（耗尽恢复）")
    ex_id = next(f for f in exhausted["findings"] if f["review_state"] == "pending")["finding_id"]
    stale = (datetime.now() - timedelta(seconds=1200)).isoformat(timespec="microseconds")
    conn.execute(
        "UPDATE pa_findings SET state = 'reviewing', review_state = 'reviewing', review_attempts = 2, claimed_at = ? WHERE finding_id = ?",
        (stale, ex_id),
    )
    conn.commit()
    _run(client)
    assert calls == []
    row = conn.execute("SELECT state, review_state FROM pa_findings WHERE finding_id = ?", (ex_id,)).fetchone()
    assert row["state"] == "candidate" and row["review_state"] == "exhausted"


def test_pending_concurrent_claim_calls_model_once(fu_env, monkeypatch):
    client = fu_env["client"]
    conn = fu_env["conn"]
    calls = _provider(fu_env, monkeypatch, delay=0.5)
    _add_paraphrase(fu_env, "并发同义.md")
    fid = _create(client, gap_text="星桥问卷的样本排除标准（并发等待）")["followup_id"]
    results: list[dict] = []

    def worker() -> None:
        other = db.connect(fu_env["tmp_path"] / "beta54a.db")
        try:
            results.append(followups.run_once(other, use_model=True))
        finally:
            other.close()

    thread = threading.Thread(target=worker)
    thread.start()
    time.sleep(0.1)
    followups.run_once(conn, use_model=True)
    thread.join(timeout=30)
    assert len(calls) == 1 and len(_ready(client, fid)) == 1


def test_v20_to_v21_migration_marks_legacy_without_auto_resend(tmp_path, monkeypatch):
    schema = f"upg21_{_uid()}"
    with monkeypatch.context() as p:
        p.setenv("SHIYUAN_DATABASE_SCHEMA", schema)
        upg = db.connect(tmp_path / "upg21.db")
        try:
            with monkeypatch.context() as p2:
                p2.setattr(migrations, "MIGRATIONS", tuple(m for m in migrations.MIGRATIONS if m.version <= 20))
                p2.setattr(db, "SCHEMA_VERSION", 20)
                db.init_db(upg)
                now = store.now_iso_us()
                upg.execute(
                    "INSERT INTO pa_followups (followup_id, subject, gap_text, scope_type, status, idempotency_key, created_at, updated_at)"
                    " VALUES ('pafu_legacy', '星桥', '历史跟进', 'all', 'active', 'k_legacy', ?, ?)",
                    (now, now),
                )
                for fid, key, state, model in (
                    ("pf_legacy_near", "rk_legacy", "candidate", "{}"),
                    ("pf_ready", "rk_ready", "ready", "{}"),
                ):
                    upg.execute(
                        "INSERT INTO pa_findings (finding_id, followup_id, dedup_key, review_key, state, summary, evidence_json, pending_json, model_json, depends_json, asset_id, version_id, observed_at, created_at, updated_at)"
                        " VALUES (?, 'pafu_legacy', ?, ?, ?, '旧摘要', '[]'::jsonb, '{}'::jsonb, ?::jsonb, '{}'::jsonb, 'ast_x', 'ver_x', ?, ?, ?)",
                        (fid, "review:" + key, key, state, model, now, now, now),
                    )
                upg.commit()

            applied = migrations.apply_all(upg)
            assert 21 in applied and migrations.apply_all(upg) == []
            assert migrations.current_version(upg) == db.SCHEMA_VERSION and db.SCHEMA_VERSION >= 21
            rows = {
                r["finding_id"]: r
                for r in upg.execute("SELECT finding_id, state, summary, review_state, seen_at FROM pa_findings").fetchall()
            }
            assert rows["pf_legacy_near"]["review_state"] == "legacy"
            assert rows["pf_ready"]["review_state"] is None and rows["pf_ready"]["seen_at"] is None
            assert rows["pf_ready"]["state"] == "ready" and rows["pf_ready"]["summary"] == "旧摘要"
            db.init_db(upg)
            assert migrations.apply_all(upg) == []

            data = followups.list_followups_overview(upg)
            card = data["items"][0]
            assert card["pending_reason"] and card["can_retry"] and "旧版本" in card["pending_reason"]

            calls: list[int] = []
            monkeypatch.setattr(knowledge, "_request", lambda *a, **k: calls.append(1))
            stats = followups.run_once(upg, use_model=True)
            assert calls == [] and stats["candidate"] == 0
            still = upg.execute("SELECT review_state, model_json FROM pa_findings WHERE finding_id = 'pf_legacy_near'").fetchone()
            assert still["review_state"] == "legacy" and still["model_json"] == {}
        finally:
            upg.close()
            try:
                with psycopg.connect(os.environ["SHIYUAN_DATABASE_URL"], autocommit=True) as raw:
                    raw.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            except Exception:  # noqa: BLE001
                pass


def test_v20_to_v21_migration_failure_rolls_back(tmp_path, monkeypatch):
    """v20->v21 迁移钩子中途失败：DDL 与数据整体回滚，仍为 v20；随后正常升级成功。"""
    from dataclasses import replace

    schema = f"upg21r_{_uid()}"
    with monkeypatch.context() as p:
        p.setenv("SHIYUAN_DATABASE_SCHEMA", schema)
        upg = db.connect(tmp_path / "upg21r.db")
        try:
            with monkeypatch.context() as p2:
                p2.setattr(migrations, "MIGRATIONS", tuple(m for m in migrations.MIGRATIONS if m.version <= 20))
                p2.setattr(db, "SCHEMA_VERSION", 20)
                db.init_db(upg)
                now = store.now_iso_us()
                upg.execute(
                    "INSERT INTO pa_followups (followup_id, subject, gap_text, scope_type, status, idempotency_key, created_at, updated_at)"
                    " VALUES ('pafu_fail', '星桥', '迁移失败回滚', 'all', 'active', 'k_fail', ?, ?)",
                    (now, now),
                )
                upg.execute(
                    "INSERT INTO pa_findings (finding_id, followup_id, dedup_key, review_key, state, summary, evidence_json, pending_json, model_json, depends_json, asset_id, version_id, observed_at, created_at, updated_at)"
                    " VALUES ('pf_fail', 'pafu_fail', 'review:rk_fail', 'rk_fail', 'candidate', '旧摘要', '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, 'ast_x', 'ver_x', ?, ?, ?)",
                    (now, now, now),
                )
                upg.commit()

            def boom(_conn):
                raise RuntimeError("simulated v21 hook failure")

            broken = tuple(replace(m, hook=boom) if m.version == 21 else m for m in migrations.MIGRATIONS)
            with monkeypatch.context() as p3:
                p3.setattr(migrations, "MIGRATIONS", broken)
                with pytest.raises(RuntimeError):
                    migrations.apply_all(upg)

            assert migrations.current_version(upg) == 20
            cols = {
                r["column_name"]
                for r in upg.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'pa_findings'"
                ).fetchall()
            }
            assert "review_state" not in cols and "seen_at" not in cols
            old = upg.execute("SELECT state, summary FROM pa_findings WHERE finding_id = 'pf_fail'").fetchone()
            assert old["state"] == "candidate" and old["summary"] == "旧摘要"

            applied = migrations.apply_all(upg)
            assert 21 in applied and migrations.apply_all(upg) == []
            assert migrations.current_version(upg) == db.SCHEMA_VERSION and db.SCHEMA_VERSION >= 21
            after = upg.execute("SELECT review_state FROM pa_findings WHERE finding_id = 'pf_fail'").fetchone()
            assert after["review_state"] == "legacy"
        finally:
            upg.close()
            try:
                with psycopg.connect(os.environ["SHIYUAN_DATABASE_URL"], autocommit=True) as raw:
                    raw.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            except Exception:  # noqa: BLE001
                pass


# ---- 交付评审补充：一次性跟进重绑、失效状态、未读同步与目标/来源计数 ----


def test_once_followup_rebind_after_open_first_then_background(fu_env):
    """先开列表（引用被标为版本失效）再跑后台：同一资产同一语境仍唯一重绑，保留发现 ID 与已读状态。"""
    client = fu_env["client"]
    fid = _create(client, gap_text="星桥问卷的样本排除标准（先开列表）")["followup_id"]
    path = _add_doc(fu_env, "lib_b", fu_env["src_b"], "重绑先开.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    first = _overview_card(client, fid)
    finding_id = first["primary"]["finding_id"]
    client.post(f"{FU}/{fid}/seen").raise_for_status()
    assert _overview_card(client, fid)["unread_count"] == 0

    path.write_text("# 组会纪要\n" + XINGQIAO_RULE + "\n会议室改至二楼。\n", encoding="utf-8")
    _index(fu_env, fu_env["src_b"])
    after_open = _overview_card(client, fid)
    assert after_open["primary"] is None and after_open["status_label"] == "原依据已失效"
    _run(client)
    restored = _overview_card(client, fid)
    assert restored["primary"] and restored["primary"]["finding_id"] == finding_id
    assert "30 秒" in restored["primary"]["summary"] and "30 秒" in restored["primary"]["evidence"][0]["snippet"]
    assert restored["status_label"] == "已找到" and restored["unread_count"] == 0


def test_once_followup_unrelated_edit_keeps_single_unread(fu_env):
    client = fu_env["client"]
    fid = _create(client, gap_text="星桥问卷的样本排除标准（后台先跑）")["followup_id"]
    path = _add_doc(fu_env, "lib_b", fu_env["src_b"], "重绑后台.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    first = _overview_card(client, fid)
    assert first["unread_count"] == 1 and first["primary"]
    path.write_text("# 组会纪要\n" + XINGQIAO_RULE + "\n会议室改至二楼。\n", encoding="utf-8")
    _index(fu_env, fu_env["src_b"])
    _run(client)
    after = _overview_card(client, fid)
    assert after["primary"] and after["primary"]["finding_id"] == first["primary"]["finding_id"]
    assert after["unread_count"] == 1 and "30 秒" in after["primary"]["summary"]
    assert len(_ready(client, fid)) == 1


def test_once_followup_material_change_invalidates_without_reopening_search(fu_env):
    client = fu_env["client"]
    fid = _create(client, gap_text="星桥问卷的样本排除标准（实质修改）")["followup_id"]
    path = _add_doc(fu_env, "lib_b", fu_env["src_b"], "实质修改.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    assert _overview_card(client, fid)["primary"]
    path.write_text("# 组会纪要\n" + XINGQIAO_RULE.replace("30", "45") + "\n", encoding="utf-8")
    _index(fu_env, fu_env["src_b"])
    _run(client)
    card = _overview_card(client, fid)
    assert card["primary"] is None and card["unread_count"] == 0
    assert card["status_label"] == "原依据已失效"
    assert "此前找到的原文已变化" in (card["stopped_reason_label"] or "")
    assert "已找到满足条件" not in (card["stopped_reason_label"] or "")
    assert card["can_reopen"] is True
    # 已结束的一次性事项不会因其他新材料重新开启全库搜索
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "其他材料.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    assert _overview_card(client, fid)["primary"] is None


def test_once_followup_duplicate_sentence_is_not_rebound(fu_env, monkeypatch):
    client = fu_env["client"]
    calls: list[int] = []
    monkeypatch.setattr(knowledge, "_request", lambda *a, **k: calls.append(1))
    dup = _create(client, gap_text="星桥问卷的样本排除标准（重复句）")["followup_id"]
    path = _add_doc(fu_env, "lib_b", fu_env["src_b"], "重复句.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    assert _overview_card(client, dup)["primary"]
    path.write_text("# 组会纪要\n" + XINGQIAO_RULE + "\n" + XINGQIAO_RULE + "\n", encoding="utf-8")
    _index(fu_env, fu_env["src_b"])
    _run(client)
    dup_card = _overview_card(client, dup)
    assert dup_card["primary"] is None and dup_card["can_reopen"] is True
    assert not calls, "一次性重绑不应重新调用模型"


def test_once_followup_round_change_invalidates(fu_env):
    client = fu_env["client"]
    round_fid = _create(client, gap_text="星桥问卷的样本排除标准（轮次改变）")["followup_id"]
    rpath = _add_doc(fu_env, "lib_b", fu_env["src_b"], "轮次改变.md", "# 组会纪要\n## 第一轮问卷\n" + XINGQIAO_RULE + "\n")
    _run(client)
    assert _overview_card(client, round_fid)["primary"]
    rpath.write_text("# 组会纪要\n## 第二轮问卷\n" + XINGQIAO_RULE + "\n", encoding="utf-8")
    _index(fu_env, fu_env["src_b"])
    _run(client)
    round_card = _overview_card(client, round_fid)
    assert round_card["primary"] is None and round_card["can_reopen"] is True


def test_continuous_followup_keeps_new_unread_after_resolving_current(fu_env):
    client = fu_env["client"]
    fid = _create(
        client,
        gap_text="工作站采购需要有效的报价，包含金额和有效期（持续）",
        subject="工作站采购",
        qualifiers=["报价", "金额", "有效期"],
        completion={"once": False},
    )["followup_id"]
    old_day = (date.today() - timedelta(days=30)).isoformat()
    new_day = (date.today() + timedelta(days=30)).isoformat()
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "持续旧报价.md", f"# 组会纪要\n工作站采购报价金额 3 万元，有效期至 {old_day}。\n")
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "持续有效报价.md", f"# 组会纪要\n工作站采购报价金额 4 万元，有效期至 {new_day}。\n")
    _run(client)
    card = _overview_card(client, fid)
    assert card["status"] == "active" and card["primary"] and "4 万元" in card["primary"]["summary"]
    primary_id = card["primary"]["finding_id"]
    client.post(f"{BASE}/findings/{primary_id}/feedback", json={"feedback": "resolved"}).raise_for_status()
    still_active = _overview_card(client, fid)
    assert still_active["status"] == "active"
    before_unread = still_active["unread_count"]
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "持续新报价.md", f"# 组会纪要\n工作站采购报价金额 5 万元，有效期至 {new_day}。\n")
    _run(client)
    after = _overview_card(client, fid)
    assert after["status"] == "active" and after["unread_count"] > before_unread
    assert "5 万元" in after["primary"]["summary"]


def test_overview_followup_filter_keeps_global_counts_and_target_semantics(fu_env):
    client = fu_env["client"]
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "多来源甲.md", "# 组会纪要\n多来源研究规则：作答时间不足 41 秒的样本排除。\n")
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "多来源乙.md", "# 组会纪要\n多来源研究规则：作答时间不足 42 秒的样本排除。\n")
    multi = _create(
        client,
        gap_text="多来源研究需要样本排除标准",
        subject="多来源",
        qualifiers=["样本排除标准"],
        completion={"once": False},
    )["followup_id"]
    data = _cards(client)
    card = _overview_card(client, multi)
    assert card["unread_count"] == 2
    assert data["counts"]["new"] >= 1 and data["unread_total"] == 2
    # 同一目标两份来源：目标数 1、来源条数 2
    assert data["counts"]["new"] == sum(1 for c in data["items"] if c["unread_count"] > 0)
    assert data["unread_total"] == sum(c["unread_count"] for c in data["items"])

    filtered = client.get(OVERVIEW, params={"followup_id": multi})
    assert filtered.status_code == 200
    body = filtered.json()
    assert [c["followup_id"] for c in body["items"]] == [multi]
    assert body["unread_total"] == 2 and body["counts"]["new"] >= 1
    missing = client.get(OVERVIEW, params={"followup_id": "pafu_missing"}).json()
    assert missing["items"] == [] and missing["unread_total"] == 2

    client.post(f"{FU}/{multi}/seen").raise_for_status()
    after = _cards(client)
    assert after["unread_total"] == 0 and after["counts"]["new"] == 0


# ---- 应用内跟进接口 ----


def test_overview_unread_seen_and_conversation_origin(fu_env):
    client = fu_env["client"]
    conv = client.post(f"{BASE}/conversations", json={"title": "研究方法"}).json()["conversation_id"]
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "纪要.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    created = _create(client, conversation_id=conv, gap_text="星桥问卷的样本排除标准（对话建立）")
    fid = created["followup_id"]
    assert created["status"] == "resolved"

    data = _cards(client)
    assert data["unread_total"] == 1 and data["counts"]["new"] == 1
    card = _overview_card(client, fid)
    assert card["card_state"] == "found" and card["status_label"] == "已找到"
    assert card["unread_count"] == 1 and card["conversation_title"] == "研究方法"
    assert "星桥" in card["title"]
    primary = card["primary"]
    assert "不足 30 秒" in primary["summary"]
    assert primary["evidence"] and primary["evidence"][0]["finding_id"] == primary["finding_id"]
    assert primary["evidence"][0]["evidence_index"] == 0

    seen = client.post(f"{FU}/{fid}/seen")
    assert seen.status_code == 200 and seen.json()["marked"] == 1 and seen.json()["unread_count"] == 0
    assert _cards(client)["unread_total"] == 0 and _overview_card(client, fid)["unread_count"] == 0
    assert client.get(f"{FU}/{fid}").json()["status"] == "resolved"
    assert _cards(client)["unread_total"] == 0 and client.post(f"{FU}/{fid}/seen").json()["marked"] == 0


def test_overview_continuous_rebind_keeps_seen_state(fu_env):
    client = fu_env["client"]
    fid = _create(client, gap_text="星桥问卷的样本排除标准（持续重绑）", completion={"once": False})["followup_id"]
    path = _add_doc(fu_env, "lib_b", fu_env["src_b"], "纪要-重绑.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    card = _overview_card(client, fid)
    assert card["card_state"] == "found" and card["unread_count"] == 1
    client.post(f"{FU}/{fid}/seen").raise_for_status()
    assert _overview_card(client, fid)["unread_count"] == 0
    path.write_text("# 组会纪要\n" + XINGQIAO_RULE + "\n下次汇报在线下会议室进行。\n", encoding="utf-8")
    _index(fu_env, fu_env["src_b"])
    assert _overview_card(client, fid)["card_state"] != "found"
    _run(client)
    card2 = _overview_card(client, fid)
    assert card2["card_state"] == "found" and card2["unread_count"] == 0
    assert card2["primary"]["finding_id"] == card["primary"]["finding_id"]


def test_overview_wrong_link_restores_and_ended_stays_ended(fu_env):
    client = fu_env["client"]
    fid = _create(client, gap_text="星桥问卷的样本排除标准（错误关联恢复）")["followup_id"]
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "旧研究.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    card = _overview_card(client, fid)
    assert card["card_state"] == "found" and card["status"] == "resolved"
    primary = card["primary"]
    resp = client.post(f"{BASE}/findings/{primary['finding_id']}/feedback", json={"feedback": "wrong_link"})
    assert resp.status_code == 200 and resp.json()["state"] == "dismissed"
    restored = _overview_card(client, fid)
    assert restored["status"] == "active" and restored["had_wrong_link"] is True
    assert restored["status_label"] == "已继续跟进" and restored["unread_count"] == 0
    assert client.get(f"{FU}/{fid}").json()["status"] == "active"
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "本次研究.md", "# 组会纪要\n" + XINGQIAO_RULE.replace("30", "55") + "\n")
    _run(client)
    fixed = _overview_card(client, fid)
    assert fixed["card_state"] == "found" and "55 秒" in fixed["primary"]["summary"]
    assert client.get(f"{FU}/{fid}").json()["status"] == "resolved"

    ended = _create(client, gap_text="星桥问卷的样本排除标准（明确取消）", completion={"once": False})["followup_id"]
    _run(client)
    client.delete(f"{FU}/{ended}").raise_for_status()
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "取消后.md", "# 组会纪要\n" + XINGQIAO_RULE.replace("30", "57") + "\n")
    _run(client)
    assert client.get(f"{FU}/{ended}").json()["status"] == "cancelled"
    end_card = _overview_card(client, ended)
    assert end_card["status_label"] == "已取消" and end_card["primary"] is None
    assert not [f for f in _ready(client, ended) if "57 秒" in f["summary"]]


def test_overview_provisional_then_valid_quote_folds_old_card(fu_env):
    client = fu_env["client"]
    fid = _create(
        client,
        gap_text="工作站采购需要有效的报价，包含金额和有效期",
        subject="工作站采购",
        qualifiers=["报价", "金额", "有效期"],
    )["followup_id"]
    old_day = (date.today() - timedelta(days=30)).isoformat()
    new_day = (date.today() + timedelta(days=30)).isoformat()
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "旧报价.md", f"# 组会纪要\n工作站采购报价金额 3 万元，有效期至 {old_day}。\n")
    _run(client)
    first = _overview_card(client, fid)
    assert first["card_state"] == "following" and first["status_label"] == "仍在跟进"
    assert first["primary"]["provisional"] is True and "expired_quote" in first["primary"]["blockers"]
    assert any("已过期" in p for p in first["primary"]["pending"])
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "有效报价.md", f"# 组会纪要\n工作站采购报价金额 4 万元，有效期至 {new_day}。\n")
    _run(client)
    final = _overview_card(client, fid)
    assert final["card_state"] == "found" and final["status_label"] == "已找到"
    assert "4 万元" in final["primary"]["summary"] and final["primary"]["provisional"] is False
    assert final["findings_total"] == 2 and len(final["others"]) == 1
    assert "3 万元" in final["others"][0]["summary"]


def test_overview_pagination_and_read_only_refresh(fu_env, monkeypatch):
    client = fu_env["client"]
    conn = fu_env["conn"]
    calls = _provider(fu_env, monkeypatch)
    _add_paraphrase(fu_env, "只读刷新.md")
    pending = _create(client, gap_text="星桥问卷的样本排除标准（只读刷新）")
    before_row = conn.execute(
        "SELECT cursor_json, last_checked_at FROM pa_followups WHERE followup_id = ?", (pending["followup_id"],)
    ).fetchone()
    before_state = conn.execute("SELECT last_run_at FROM pa_followup_state WHERE singleton_id = 1").fetchone()
    data = _cards(client)
    assert calls == [] and data["unread_total"] == 0
    after_row = conn.execute(
        "SELECT cursor_json, last_checked_at FROM pa_followups WHERE followup_id = ?", (pending["followup_id"],)
    ).fetchone()
    after_state = conn.execute("SELECT last_run_at FROM pa_followup_state WHERE singleton_id = 1").fetchone()
    assert dict(before_row) == dict(after_row) and dict(before_state) == dict(after_state)
    assert _overview_card(client, pending["followup_id"])["card_state"] == "unverified"

    now = store.now_iso_us()
    for i in range(24):
        conn.execute(
            "INSERT INTO pa_followups (followup_id, subject, gap_text, scope_type, status, idempotency_key, created_at, updated_at)"
            " VALUES (?, '批次', ?, 'all', 'active', ?, ?, ?)",
            (f"pafu_page_{i:02}", f"历史目标{i}", f"k_page_{i}", now, now),
        )
    conn.commit()
    seen_ids: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": 10}
        if cursor:
            params["cursor"] = cursor
        resp = client.get(OVERVIEW, params=params)
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["items"]) <= 10
        seen_ids.extend(c["followup_id"] for c in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert pages == 3 and len(seen_ids) == 25 and len(set(seen_ids)) == 25
    assert "pafu_page_00" in seen_ids
    bad = client.get(OVERVIEW, params={"cursor": "!!bad"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_cursor"


def test_evidence_verify_current_withdraw_and_version(fu_env):
    client = fu_env["client"]
    conn = fu_env["conn"]
    fid = _create(client, gap_text="星桥问卷的样本排除标准（证据核验）", completion={"once": False})["followup_id"]
    path = _add_doc(fu_env, "lib_b", fu_env["src_b"], "核验.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    card = _overview_card(client, fid)
    finding_id = card["primary"]["finding_id"]
    ok = client.post(f"{BASE}/findings/{finding_id}/evidence/0/verify")
    assert ok.status_code == 200
    body = ok.json()
    assert body["state"] == "current" and body["path"] == str(path)
    assert "不足 30 秒" in body["snippet"] and body["ref"]["location_id"]
    assert client.post(f"{BASE}/findings/{finding_id}/evidence/5/verify").status_code == 404

    conn.execute("UPDATE asset_locations SET selected = 0 WHERE path = ?", (str(path),))
    conn.commit()
    gone = client.post(f"{BASE}/findings/{finding_id}/evidence/0/verify").json()
    assert gone["state"] == "unavailable" and gone["reason"] == "evidence_unavailable"
    assert gone["snippet"] is None and gone["path"] is None
    raw = conn.execute("SELECT state, evidence_json, summary FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    assert raw["state"] == "invalidated" and raw["evidence_json"] == [] and "不足 30 秒" not in raw["summary"]
    refreshed = _overview_card(client, fid)
    assert refreshed["primary"] is None and refreshed["unread_count"] == 0

    fid2 = _create(client, gap_text="星桥问卷的样本排除标准（改版核验）", completion={"once": False})["followup_id"]
    path2 = _add_doc(fu_env, "lib_b", fu_env["src_b"], "改版核验.md", "# 组会纪要\n" + XINGQIAO_RULE + "\n")
    _run(client)
    card2 = _overview_card(client, fid2)
    finding2 = card2["primary"]["finding_id"]
    path2.write_text("# 组会纪要\n" + XINGQIAO_RULE.replace("30", "45") + "\n", encoding="utf-8")
    _index(fu_env, fu_env["src_b"])
    changed = client.post(f"{BASE}/findings/{finding2}/evidence/0/verify").json()
    assert changed["state"] == "unavailable" and changed["reason"] == "version_superseded"
    assert changed["snippet"] is None


def test_evidence_verify_task_deleted_returns_unavailable(fu_env):
    client = fu_env["client"]
    conn = fu_env["conn"]
    tid = f"patask_{_uid()}"
    now = store.now_iso_us()
    conn.execute(
        "INSERT INTO pa_tasks (task_id, source_id, source_label, revision, created_at, updated_at) VALUES (?, ?, '乙库', 1, ?, ?)",
        (tid, fu_env["src_b"], now, now),
    )
    conn.commit()
    fid = _create(client, task_id=tid, gap_text="星桥问卷的样本排除标准（任务删除核验）", completion={"once": False})["followup_id"]
    _add_doc(fu_env, "lib_b", fu_env["src_b"], "任务核验.md", "# 组会纪要\n" + XINGQIAO_RULE.replace("30", "58") + "\n")
    _run(client)
    card = _overview_card(client, fid)
    finding_id = card["primary"]["finding_id"]
    deleted = client.delete(f"{BASE}/tasks/{tid}", params={"revision": 1})
    assert deleted.status_code == 200
    resp = client.post(f"{BASE}/findings/{finding_id}/evidence/0/verify")
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "unavailable" and body["snippet"] is None
    assert body["reason"] in ("task_deleted", "evidence_unavailable", "user_cancelled")
    assert _overview_card(client, fid)["primary"] is None


def test_suggest_and_idempotent_condition_guard(fu_env):
    client = fu_env["client"]
    sug = client.post(f"{FU}/suggest", json={"text": "星桥研究第一轮的样本排除标准"})
    assert sug.status_code == 200
    body = sug.json()
    assert body["subject"] == "星桥" and "第一轮" in body["qualifiers"] and "研究" not in body["qualifiers"]

    base = {
        "gap_text": "星桥问卷的样本排除标准（幂等条件）",
        "subject": "星桥",
        "qualifiers": ["样本排除标准"],
        "scope_type": "all",
        "idempotency_key": f"idem_{_uid()}",
    }
    first = client.post(FU, json=base)
    assert first.status_code == 201
    same = client.post(FU, json=base)
    assert same.status_code == 201 and same.json()["followup_id"] == first.json()["followup_id"]
    for patch in (
        {"gap_text": "星桥问卷的样本排除标准（条件已改）"},
        {"subject": "星桥研究"},
        {"qualifiers": ["第一轮", "样本排除标准"]},
        {"completion": {"once": False}},
        {"due_at": "2099-01-01"},
    ):
        changed = client.post(FU, json={**base, **patch})
        assert changed.status_code == 409, changed.text
        assert changed.json()["detail"]["code"] == "idempotency_conflict"

    key_base = {"gap_text": "默认键条件区分", "subject": "星桥", "scope_type": "all"}
    a = client.post(FU, json={**key_base, "qualifiers": ["样本排除标准"]}).json()["followup_id"]
    b = client.post(FU, json={**key_base, "qualifiers": ["第一轮", "样本排除标准"]}).json()["followup_id"]
    c = client.post(FU, json={**key_base, "qualifiers": ["样本排除标准"], "completion": {"once": False}}).json()["followup_id"]
    assert len({a, b, c}) == 3


def test_background_toggle_pause_controls_and_independent_maintenance(fu_env, monkeypatch):
    client = fu_env["client"]
    calls = _provider(fu_env, monkeypatch)
    _add_paraphrase(fu_env, "后台开关同义.md")
    fid = _create(client, gap_text="星桥问卷的样本排除标准（后台开关）", completion={"once": False})["followup_id"]
    off = client.patch(f"{FU}/settings", json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False
    paused = _run(client)
    assert paused["paused"] is True and not calls and not _ready(client, fid)
    assert _cards(client)["state"]["enabled"] is False
    maint = client.get(f"{BASE}/maintenance/status")
    assert maint.status_code == 200 and maint.json()["enabled"] is True
    client.patch(f"{BASE}/maintenance/settings", json={"enabled": False}).raise_for_status()
    client.patch(f"{FU}/settings", json={"enabled": True}).raise_for_status()
    assert _cards(client)["state"]["enabled"] is True
    assert client.get(f"{BASE}/maintenance/status").json()["enabled"] is False
    _run(client)
    assert len(calls) == 1 and len(_ready(client, fid)) == 1


def test_overview_lifecycle_states_and_actions(fu_env):
    client = fu_env["client"]
    fid = _create(client, gap_text="星桥问卷的样本排除标准（生命周期）", completion={"once": False})["followup_id"]
    paused = client.post(f"{FU}/{fid}/pause")
    assert paused.status_code == 200
    card = _overview_card(client, fid)
    assert card["status"] == "paused" and card["status_label"] == "已暂停" and card["card_state"] == "paused"
    resumed = client.post(f"{FU}/{fid}/resume")
    assert resumed.status_code == 200
    assert _overview_card(client, fid)["status"] == "active"
    past = (date.today() - timedelta(days=1)).isoformat()
    expired = _create(client, gap_text="星桥问卷的样本排除标准（到期显示）", due_at=past, subject="到期事项", qualifiers=["样本排除标准"])
    assert expired["status"] == "expired"
    e_card = _overview_card(client, expired["followup_id"])
    assert e_card["status"] == "expired" and e_card["status_label"] == "已到期" and e_card["card_state"] == "expired"
    assert e_card["stopped_reason_label"]
