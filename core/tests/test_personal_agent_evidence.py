"""Personal Agent（Beta 2）依据检索、状态核验、换版与隔离验收测试（对应 PA01–07、09、13–16）。"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, scanner, store, task_context, versioning
from shiyuan.personal_agent import evidence as pa_evidence

SPEC_PATH = Path(__file__).resolve().parents[2] / "docs" / "fixtures" / "personal_agent_beta2_cases.json"
SPEC = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
CANARY = "BETA_SCOPE_CANARY_42"


def _uuid() -> str:
    return uuid.uuid4().hex


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _spec_file(alias: str) -> dict:
    return next(item for item in SPEC["files"] if item["file"] == alias)


def _select_ref(candidates_payload: dict, substring: str, *, name: str | None = None) -> dict:
    for item in candidates_payload["evidence"]:
        if name is not None and item.get("name") != name:
            continue
        text = item.get("excerpt") or item.get("snippet") or ""
        if substring in text:
            assert item["ref"] is not None, f"Expected valid ref for {substring!r}"
            return item
    raise AssertionError(f"Missing candidate containing {substring!r} (name={name}): {candidates_payload['evidence']}")


def _build_ab_workspace(tmp_path: Path, *, selection_mode_a: bool = False):
    conn = db.connect(tmp_path / "beta2_evidence.db")
    db.init_db(conn)

    dir_a = tmp_path / "lib_A"
    dir_b = tmp_path / "lib_B"
    dir_a.mkdir()
    dir_b.mkdir()

    hashes: dict[Path, str] = {}
    for entry in SPEC["files"]:
        target_dir = dir_a if entry["source"] == "A" else dir_b
        file_path = target_dir / entry["name"]
        file_path.write_text(entry["v1"], encoding="utf-8")
        hashes[file_path] = _file_sha256(file_path)

    src_a = store.add_source(conn, dir_a, label="项目资料", selection_mode=selection_mode_a)["source_id"]
    src_b = store.add_source(conn, dir_b, label="乙库资料")["source_id"]
    for sid in (src_a, src_b):
        scanner.scan_source(conn, sid)
        if sid == src_a and selection_mode_a:
            loc_ids = [r["location_id"] for r in store.list_locations(conn, sid)]
            store.set_locations_selected(conn, loc_ids, True)
            conn.commit()
        indexer.index_pending(conn, sid, ignore_budget=True)

    return conn, src_a, src_b, dir_a, dir_b, hashes


@pytest.fixture()
def ab_env(tmp_path, monkeypatch):
    assert len(SPEC["cases"]) == 16
    conn, src_a, src_b, dir_a, dir_b, hashes = _build_ab_workspace(tmp_path)
    monkeypatch.setattr(
        task_context.search.embeddings,
        "semantic_chunks",
        lambda *a, **kw: pytest.fail("Beta 2 candidate search must not call embeddings"),
    )
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)

    def create_base_task():
        task_spec = SPEC["task"]
        cands = client.post(
            "/api/personal-agent/candidates",
            json={
                "goal": task_spec["goal"],
                "hard_constraints": task_spec["hard_constraints"],
                "source_id": src_a,
            },
        )
        assert cands.status_code == 200, cands.text
        c_body = cands.json()
        assert c_body["meta"]["model_calls"] == 0
        assert CANARY not in cands.text

        ev_contract = _select_ref(c_body, "72 小时", name="设备采购合同.md")
        ev_plan = _select_ref(c_body, "交付清单", name="项目执行方案.md")
        assert ev_contract["name"] == "设备采购合同.md"
        assert ev_plan["name"] == "项目执行方案.md"

        created = client.post(
            "/api/personal-agent/tasks",
            json={
                "request_id": _uuid(),
                "goal": task_spec["goal"],
                "source_id": src_a,
                "hard_constraints": task_spec["hard_constraints"],
                "progress": task_spec["progress"],
                "next_step": task_spec["next_step"],
                "references": [ev_contract["ref"], ev_plan["ref"]],
            },
        )
        assert created.status_code == 201, created.text
        return created.json()["task_id"], ev_contract, ev_plan

    try:
        yield conn, client, src_a, src_b, dir_a, dir_b, hashes, create_base_task
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        assert conn.execute("SELECT COUNT(*) FROM task_contexts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM task_decisions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM smart_search_sessions").fetchone()[0] == 0
        conn.close()


def test_pa01_reopen_unchanged_preserves_state_and_zero_writes(ab_env):
    conn, client, _src_a, _src_b, _dir_a, _dir_b, hashes, create_base_task = ab_env
    tid, ev_a1, ev_a2 = create_base_task()

    before = conn.execute("SELECT revision, updated_at FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
    listing = client.get("/api/personal-agent/tasks")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    reopened = client.get(f"/api/personal-agent/tasks/{tid}")
    assert reopened.status_code == 200
    body = reopened.json()
    assert CANARY not in reopened.text
    assert body["checkpoint"]["goal"] == SPEC["task"]["goal"]
    assert body["checkpoint"]["progress"] == SPEC["task"]["progress"]
    assert body["checkpoint"]["next_step"] == SPEC["task"]["next_step"]
    assert body["review"]["scope_issue"] is None
    items = body["review"]["items"]
    assert [it["state"] for it in items] == ["current", "current"]
    assert items[0]["saved_version_id"] == ev_a1["ref"]["version_id"]
    assert items[1]["saved_version_id"] == ev_a2["ref"]["version_id"]
    assert "72 小时" in items[0]["snippet"]
    assert "交付清单" in items[1]["snippet"]

    after = conn.execute("SELECT revision, updated_at FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
    assert dict(after) == dict(before)
    assert conn.execute("SELECT COUNT(*) FROM pa_checkpoints WHERE task_id = ?", (tid,)).fetchone()[0] == 1
    for p, digest in hashes.items():
        assert _file_sha256(p) == digest


def test_pa02_candidate_rank_shift_still_verifies_saved_ref_as_current(ab_env):
    conn, client, src_a, _src_b, dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, _ev_a2 = create_base_task()

    # 往 A 库写入多份高匹配干扰文档，将 contract 挤出本次候选前 8 名
    for i in range(12):
        (dir_a / f"同类干扰方案_{i:02d}.md").write_text(
            f"# 比较项目验收要求 专项方案 {i}\n"
            f"连续运行标准 交付清单 海上试验 项目验收要求 第 {i} 号。\n" * 2,
            encoding="utf-8",
        )
    scanner.scan_source(conn, src_a)
    indexer.index_pending(conn, src_a, ignore_budget=True)

    cands = client.post(
        "/api/personal-agent/candidates",
        json={
            "task_id": tid,
            "goal": SPEC["task"]["goal"],
            "hard_constraints": SPEC["task"]["hard_constraints"],
        },
    ).json()
    top_chunks = {item["chunk_id"] for item in cands["evidence"]}
    assert ev_a1["ref"]["chunk_id"] not in top_chunks

    reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
    assert [it["state"] for it in reopened["review"]["items"]] == ["current", "current"]


def test_pa03_pending_update_keeps_old_version_usable_without_auto_attaching(ab_env):
    conn, client, src_a, _src_b, _dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, _ev_a2 = create_base_task()

    conn.execute(
        "INSERT INTO version_candidates(candidate_id, source_id, asset_id, kind, state, created_at, updated_at)"
        " VALUES('cand_pa03', ?, ?, 'overwrite', 'pending', 'now', 'now')",
        (src_a, ev_a1["ref"]["asset_id"]),
    )
    conn.commit()

    reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
    items = reopened["review"]["items"]
    assert items[0]["state"] == "pending"
    assert items[0]["reason"] == "pending_update"
    assert items[0]["saved_version_id"] == ev_a1["ref"]["version_id"]
    assert items[0]["current_version_id"] == ev_a1["ref"]["version_id"]
    assert "72 小时" in items[0]["snippet"]
    assert items[1]["state"] == "current"


def test_pa04_adopted_version_change_controlled_and_explicit_replacement(ab_env):
    conn, client, src_a, _src_b, dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, ev_a2 = create_base_task()

    # 将 A 库合同替换为 v2（96 小时），保持 location 與 asset 身份且已索引确认
    contract_path = dir_a / "设备采购合同.md"
    contract_v2 = _spec_file("contract")["v2"]
    st_before = os.stat(contract_path)
    contract_path.write_text(contract_v2, encoding="utf-8")
    os.utime(contract_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 5_000_000_000))
    scanner.scan_source(conn, src_a)
    indexer.index_pending(conn, src_a, ignore_budget=True)

    reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
    items = reopened["review"]["items"]
    assert items[0]["state"] == "changed"
    assert items[0]["reason"] == "version_changed"
    assert items[0]["snippet"] is None  # 禁止把新内容塞进旧引用，且不出现在当前依据
    assert items[0]["saved_version_id"] == ev_a1["ref"]["version_id"]
    assert items[0]["current_version_id"] != ev_a1["ref"]["version_id"]
    assert items[1]["state"] == "current"

    # 查找新版出处并由用户显式替换后保存为第 2 次检查点
    focus = client.post(
        "/api/personal-agent/candidates",
        json={
            "task_id": tid,
            "goal": SPEC["task"]["goal"],
            "hard_constraints": SPEC["task"]["hard_constraints"],
            "focus_asset_id": ev_a1["ref"]["asset_id"],
        },
    )
    assert focus.status_code == 200
    ev_new = _select_ref(focus.json(), "96 小时")
    assert ev_new["ref"]["version_id"] == items[0]["current_version_id"]

    upd = client.put(
        f"/api/personal-agent/tasks/{tid}",
        json={
            "request_id": _uuid(),
            "base_revision": 1,
            "goal": SPEC["task"]["goal"],
            "hard_constraints": SPEC["task"]["hard_constraints"],
            "progress": "已核对并替换为新版 96 小时条款。",
            "next_step": SPEC["task"]["next_step"],
            "references": [ev_new["ref"], ev_a2["ref"]],
        },
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["revision"] == 2

    reopened2 = client.get(f"/api/personal-agent/tasks/{tid}").json()
    assert [it["state"] for it in reopened2["review"]["items"]] == ["current", "current"]
    assert "96 小时" in reopened2["review"]["items"][0]["snippet"]
    assert "72 小时" not in (reopened2["review"]["items"][0]["snippet"] or "")

    # 历史检查点第 1 版仍保留原 ver_1
    hist = client.get(f"/api/personal-agent/tasks/{tid}/history").json()
    assert hist["total"] == 2
    rev2_cp, rev1_cp = hist["items"]
    assert rev1_cp["revision"] == 1
    assert rev1_cp["evidence_refs"][0]["version_id"] == ev_a1["ref"]["version_id"]
    assert rev2_cp["revision"] == 2
    assert rev2_cp["evidence_refs"][0]["version_id"] == ev_new["ref"]["version_id"]


def test_pa04_real_selection_mode_overwrite_and_adopt_workflow(tmp_path):
    """PA04 真实换版流（selection_mode=True）：磁盘覆盖 -> pending -> versioning.act 确认 -> 索引激活 -> changed。"""
    conn, src_a, _src_b, dir_a, _dir_b, _hashes = _build_ab_workspace(tmp_path, selection_mode_a=True)
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    try:
        cands = client.post(
            "/api/personal-agent/candidates",
            json={
                "goal": SPEC["task"]["goal"],
                "hard_constraints": SPEC["task"]["hard_constraints"],
                "source_id": src_a,
            },
        ).json()
        ev_contract = _select_ref(cands, "72 小时")
        tid = client.post(
            "/api/personal-agent/tasks",
            json={
                "request_id": _uuid(),
                "goal": SPEC["task"]["goal"],
                "source_id": src_a,
                "hard_constraints": SPEC["task"]["hard_constraints"],
                "references": [ev_contract["ref"]],
            },
        ).json()["task_id"]

        contract_path = dir_a / "设备采购合同.md"
        st = os.stat(contract_path)
        contract_path.write_text(_spec_file("contract")["v2"], encoding="utf-8")
        os.utime(contract_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        scanner.scan_source(conn, src_a)

        vc = conn.execute(
            "SELECT candidate_id FROM version_candidates WHERE source_id = ? AND asset_id = ? AND state = 'pending'",
            (src_a, ev_contract["ref"]["asset_id"]),
        ).fetchone()
        assert vc is not None
        versioning.act(conn, vc["candidate_id"], "current", trigger=False)
        indexer.index_pending(conn, src_a, ignore_budget=True)

        reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
        item = reopened["review"]["items"][0]
        assert item["state"] == "changed"
        assert item["reason"] == "version_changed"
        assert item["snippet"] is None
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


def test_pa05_location_reassigned_to_different_asset_is_unavailable(ab_env):
    conn, client, src_a, _src_b, dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, ev_a2 = create_base_task()

    # 新建另一独立资产并把原 location_id 改绑给新资产，模拟同路径换资产
    new_aid = store.new_id("ast")
    conn.execute("INSERT INTO assets(asset_id, kind, lifecycle, created_at) VALUES(?, 'file', 'active', 'now')", (new_aid,))
    conn.execute(
        "INSERT INTO content_versions(version_id, asset_id, hash, size, mtime_ns, observed_at, is_current, state)"
        " VALUES(?, ?, 'sha256:other', 10, 1, 'now', 1, 'confirmed')",
        (store.new_id("ver"), new_aid),
    )
    conn.execute(
        "UPDATE asset_locations SET asset_id = ? WHERE location_id = ?",
        (new_aid, ev_a1["ref"]["location_id"]),
    )
    conn.commit()

    reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
    items = reopened["review"]["items"]
    assert items[0]["state"] == "unavailable"
    assert items[0]["reason"] == "asset_replaced"
    assert items[0]["snippet"] is None
    assert items[0]["path"] is None
    assert items[0]["current_preview"] is None
    assert items[1]["state"] == "current"


def test_pa06_unselected_location_hides_path_and_text(ab_env):
    conn, client, _src_a, _src_b, _dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, _ev_a2 = create_base_task()

    conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (ev_a1["ref"]["location_id"],))
    conn.commit()

    reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
    items = reopened["review"]["items"]
    assert items[0]["state"] == "unavailable"
    assert items[0]["reason"] == "unselected"
    assert items[0]["path"] is None
    assert items[0]["snippet"] is None
    assert items[0]["saved_snippet"] is None
    assert items[1]["state"] == "current"


def test_pa07_paused_and_removed_source_keep_notes_without_cross_library_fallback(ab_env):
    conn, client, src_a, _src_b, _dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, _ev_a1, _ev_a2 = create_base_task()

    # 1. 先停用 A 库
    conn.execute("UPDATE sources SET state = 'paused' WHERE source_id = ?", (src_a,))
    conn.commit()
    paused_resp = client.get(f"/api/personal-agent/tasks/{tid}")
    assert paused_resp.status_code == 200
    paused = paused_resp.json()
    assert CANARY not in paused_resp.text
    assert paused["review"]["scope_issue"]["code"] == "source_inactive"
    assert [it["state"] for it in paused["review"]["items"]] == ["unavailable", "unavailable"]
    assert paused["checkpoint"]["progress"] == SPEC["task"]["progress"]

    cand_paused = client.post(
        "/api/personal-agent/candidates",
        json={"task_id": tid, "goal": SPEC["task"]["goal"]},
    )
    assert cand_paused.status_code == 409
    assert CANARY not in cand_paused.text

    # 2. 再彻底移除 A 库，保留 B 库同名文件；依然只能看笔记，不能跨库替代
    store.remove_source(conn, src_a)
    removed_resp = client.get(f"/api/personal-agent/tasks/{tid}")
    assert removed_resp.status_code == 200
    removed = removed_resp.json()
    assert CANARY not in removed_resp.text
    assert removed["review"]["scope_issue"]["code"] == "source_removed"
    assert [it["state"] for it in removed["review"]["items"]] == ["unavailable", "unavailable"]
    assert all(it["snippet"] is None and it["path"] is None for it in removed["review"]["items"])

    # 来源移除后仍允许只编辑保存文字笔记
    note_upd = client.put(
        f"/api/personal-agent/tasks/{tid}",
        json={
            "request_id": _uuid(),
            "base_revision": 1,
            "goal": SPEC["task"]["goal"],
            "hard_constraints": SPEC["task"]["hard_constraints"],
            "progress": "A库已移除，仅保留我的手写结论。",
            "next_step": "另建范围继续核查",
            "references": [],
        },
    )
    assert note_upd.status_code == 200
    assert note_upd.json()["revision"] == 2


def test_pa09_rejects_foreign_or_forged_refs_without_leaking(ab_env):
    conn, client, src_a, src_b, _dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, _ev_a2 = create_base_task()

    # 从乙库拿到一条合法 ref
    cands_b = client.post(
        "/api/personal-agent/candidates",
        json={"goal": SPEC["task"]["goal"], "hard_constraints": ["120 小时"], "source_id": src_b},
    ).json()
    ev_b = _select_ref(cands_b, "120 小时")

    # 1. 创建 A 范围任务时注入 B 引用 -> 整次拒绝，不泄漏 B
    bad_create = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": SPEC["task"]["goal"],
            "source_id": src_a,
            "hard_constraints": SPEC["task"]["hard_constraints"],
            "references": [ev_b["ref"]],
        },
    )
    assert bad_create.status_code == 409
    assert CANARY not in bad_create.text
    assert conn.execute("SELECT COUNT(*) FROM pa_tasks").fetchone()[0] == 1

    # 2. 更新任务时传入错误的 quote_hash -> 拒绝整次提交，revision 和历史不变
    forged_ref = {**ev_a1["ref"], "quote_hash": "f" * 64}
    bad_update = client.put(
        f"/api/personal-agent/tasks/{tid}",
        json={
            "request_id": _uuid(),
            "base_revision": 1,
            "goal": SPEC["task"]["goal"],
            "hard_constraints": SPEC["task"]["hard_constraints"],
            "progress": "不应该写入",
            "next_step": "不应该写入",
            "references": [forged_ref],
        },
    )
    assert bad_update.status_code == 409
    assert bad_update.json()["detail"]["code"] == "reference_changed"
    reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
    assert reopened["task"]["revision"] == 1
    assert reopened["checkpoint"]["progress"] == SPEC["task"]["progress"]
    assert client.get(f"/api/personal-agent/tasks/{tid}/history").json()["total"] == 1

    # 3. POST /review 对跨范围 ref 只报 unavailable/scope_mismatch，不返回 B 正文
    rev_foreign = client.post(
        "/api/personal-agent/review",
        json={"task_id": tid, "base_revision": 1, "references": [ev_b["ref"]]},
    )
    assert rev_foreign.status_code == 200
    assert CANARY not in rev_foreign.text
    assert rev_foreign.json()["items"][0]["state"] == "unavailable"
    assert rev_foreign.json()["items"][0]["reason"] == "scope_mismatch"


def test_pa13_same_chunk_distinct_excerpts_and_ambiguous_phrase_guard(tmp_path):
    conn = db.connect(tmp_path / "pa13.db")
    db.init_db(conn)
    root = tmp_path / "long_doc"
    root.mkdir()
    doc_path = root / "长技术规范.md"
    # 同一分块（约 450 字）内包含两个相距较远的独立摘录点，及一处重复短语
    doc_path.write_text(
        "# 长技术规范\n"
        + "前段说明：设备标称工作温度为零下二十度，需完成耐寒测试。\n"
        + ("常规工艺要求与运输包装细则请遵循行业通用标准执行。\n" * 6)
        + "补充规定：最终交付清单还须附上出厂检验合格证。\n"
        + "第一处声明：关键条款不可跳过。\n"
        + "第二处声明：关键条款不可跳过。\n",
        encoding="utf-8",
    )
    sid = store.add_source(conn, root, label="规范库")["source_id"]
    scanner.scan_source(conn, sid)
    indexer.index_pending(conn, sid, ignore_budget=True)

    # 断言同 chunk 下相同重复短语禁止猜测首个位置
    chunk_row = conn.execute("SELECT text FROM chunks").fetchone()
    assert pa_evidence.locate_snippet(chunk_row["text"], "关键条款不可跳过") is None
    ambig_pos = pa_evidence.locate_snippet_detail(chunk_row["text"], "关键条款不可跳过")
    assert ambig_pos == (None, "ambiguous_match")

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    try:
        cands = client.post(
            "/api/personal-agent/candidates",
            json={
                "goal": "技术规范",
                "hard_constraints": ["耐寒测试", "合格证"],
                "source_id": sid,
            },
        ).json()
        # 同一 chunk_id 返回两个不同 snippet 且各有精确偏移
        same_chunk_items = [e for e in cands["evidence"] if "长技术规范" in e["name"]]
        assert len({(e["ref"]["chunk_id"], e["ref"]["start"], e["ref"]["end"]) for e in same_chunk_items}) >= 2
        ev_first = _select_ref(cands, "耐寒测试")
        ev_second = _select_ref(cands, "合格证")
        assert ev_first["ref"]["chunk_id"] == ev_second["ref"]["chunk_id"]
        assert ev_first["ref"]["start"] < ev_second["ref"]["start"]

        # 仅选中后者保存
        tid = client.post(
            "/api/personal-agent/tasks",
            json={
                "request_id": _uuid(),
                "goal": "技术规范",
                "source_id": sid,
                "hard_constraints": ["耐寒测试", "合格证"],
                "references": [ev_second["ref"]],
            },
        ).json()["task_id"]

        reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
        items = reopened["review"]["items"]
        assert len(items) == 1
        assert items[0]["state"] == "current"
        assert "合格证" in items[0]["snippet"]
        assert "耐寒测试" not in items[0]["snippet"]
        assert items[0]["ref"]["start"] == ev_second["ref"]["start"]
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


def test_pa14_pre_copy_review_detects_invalidation_after_open(ab_env):
    conn, client, _src_a, _src_b, _dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, ev_a2 = create_base_task()

    reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
    assert [it["state"] for it in reopened["review"]["items"]] == ["current", "current"]

    # 打开之后、复制之前，合同引用被取消入库
    conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (ev_a1["ref"]["location_id"],))
    conn.commit()

    review = client.post(
        "/api/personal-agent/review",
        json={
            "task_id": tid,
            "base_revision": 1,
            "references": [ev_a1["ref"], ev_a2["ref"]],
        },
    )
    assert review.status_code == 200
    body = review.json()
    assert body["stale_revision"] is False
    assert [it["state"] for it in body["items"]] == ["unavailable", "current"]
    assert body["items"][0]["snippet"] is None
    assert "交付清单" in body["items"][1]["snippet"]


def test_pa15_global_scope_task_verifies_each_ref_by_own_source(ab_env):
    conn, client, src_a, src_b, _dir_a, _dir_b, _hashes, _create = ab_env
    ev_a = _select_ref(
        client.post(
            "/api/personal-agent/candidates",
            json={"goal": "比较验收要求", "hard_constraints": ["72 小时"], "source_id": src_a},
        ).json(),
        "72 小时",
    )
    ev_b = _select_ref(
        client.post(
            "/api/personal-agent/candidates",
            json={"goal": "比较验收要求", "hard_constraints": ["120 小时"], "source_id": src_b},
        ).json(),
        "120 小时",
    )

    created = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": "跨库核对",
            "source_id": None,
            "hard_constraints": ["72 小时", "120 小时"],
            "references": [ev_a["ref"], ev_b["ref"]],
        },
    )
    assert created.status_code == 201
    tid = created.json()["task_id"]

    # 停用 A 库后，A 引用变为 unavailable，B 引用依然 current，且任务范围保持全部知识库 (source_id=None)
    conn.execute("UPDATE sources SET state = 'paused' WHERE source_id = ?", (src_a,))
    conn.commit()

    reopened = client.get(f"/api/personal-agent/tasks/{tid}").json()
    assert reopened["task"]["source_id"] is None
    assert reopened["review"]["scope_issue"] is None
    assert [it["state"] for it in reopened["review"]["items"]] == ["unavailable", "current"]
    assert "120 小时" in reopened["review"]["items"][1]["snippet"]


def test_pa16_distinguishes_no_match_and_budget_limits(ab_env):
    conn, client, src_a, _src_b, dir_a, _dir_b, _hashes, _create = ab_env

    # A 库不含海上试验
    c_no_match = client.post(
        "/api/personal-agent/candidates",
        json={"goal": "比较项目验收要求", "hard_constraints": ["海上试验"], "source_id": src_a},
    ).json()
    assert {"topic": "海上试验", "reason": "no_match"} in c_no_match["missing_evidence"]
    assert CANARY not in json.dumps(c_no_match, ensure_ascii=False)

    # 新增两篇长于 120 字符的正文，在 max_chars=200 下真实触发 budget 而非 no_match
    (dir_a / "详尽测试条款.md").write_text(
        "# 详尽测试条款\n" + ("验收测试细节包括温度、湿度与电磁兼容核查记录，务必保留原始数据。" * 4) + "\n关键预算项：耐压测试。",
        encoding="utf-8",
    )
    (dir_a / "设备保养手册.md").write_text(
        "# 设备保养手册\n" + ("周期巡检时需对照维护表单逐条登记，防止遗漏日常运维事项。" * 4) + "\n关键预算项：定期校准。",
        encoding="utf-8",
    )
    scanner.scan_source(conn, src_a)
    indexer.index_pending(conn, src_a, ignore_budget=True)

    c_budget = client.post(
        "/api/personal-agent/candidates",
        json={
            "goal": "详尽测试条款",
            "hard_constraints": ["耐压测试", "定期校准", "交付清单"],
            "source_id": src_a,
            "max_chars": 200,
        },
    ).json()
    assert any(m["reason"] == "budget" for m in c_budget["missing_evidence"])


def test_verify_references_uses_consistent_readonly_snapshot_under_concurrent_update(ab_env, monkeypatch):
    """Beta 2.1: 并发换版与清理旧块过程中，verify_references 在同一只读 REPEATABLE READ 快照内不会看到半新半旧的撕裂状态。"""
    conn1, client, src_a, _src_b, dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, _ev_a2 = create_base_task()

    conn2 = db.connect()
    try:
        before_versions_sel = threading.Event()
        after_concurrent_commit = threading.Event()
        orig_execute = conn1.execute

        def intercepted_execute(sql, params=None):
            res = orig_execute(sql, params)
            if isinstance(sql, str) and "FROM content_versions" in sql and not before_versions_sel.is_set():
                before_versions_sel.set()
                assert after_concurrent_commit.wait(timeout=5.0)
            return res

        with monkeypatch.context() as patch:
            patch.setattr(conn1, "execute", intercepted_execute)

            def concurrent_writer():
                assert before_versions_sel.wait(timeout=5.0)
                contract_path = dir_a / "设备采购合同.md"
                st = os.stat(contract_path)
                contract_path.write_text(_spec_file("contract")["v2"], encoding="utf-8")
                os.utime(contract_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
                scanner.scan_source(conn2, src_a)
                indexer.index_pending(conn2, src_a, ignore_budget=True)
                after_concurrent_commit.set()

            with ThreadPoolExecutor(max_workers=2) as pool:
                f_writer = pool.submit(concurrent_writer)
                f_reader = pool.submit(lambda: client.get(f"/api/personal-agent/tasks/{tid}").json())
                f_writer.result()
                reopened_during = f_reader.result()

        # 因为 REPEATABLE READ 在首个 SELECT (pa_tasks) 时就固定了快照，读者看到一致的提交前快照（current + 原 72h 摘录，而非撕裂的 chunk_missing）
        item_during = reopened_during["review"]["items"][0]
        assert item_during["state"] == "current"
        assert "72 小时" in (item_during["snippet"] or "")

        # 事务结束后的下一次核验看到完整更新后的 changed 状态
        resp_after = client.get(f"/api/personal-agent/tasks/{tid}")
        assert resp_after.status_code == 200, resp_after.text
        reopened_after = resp_after.json()
        item_after = reopened_after["review"]["items"][0]
        assert item_after["state"] == "changed"
        assert item_after["reason"] == "version_changed"
        assert item_after["snippet"] is None
    finally:
        conn2.close()


def test_readonly_snapshot_does_not_alter_session_isolation(ab_env):
    """Beta 2.1: 只读快照仅作用于单次短事务，不修改共享连接的默认隔离级别或只读会话属性。"""
    conn, client, _src_a, _src_b, _dir_a, _dir_b, _hashes, create_base_task = ab_env
    tid, ev_a1, _ev_a2 = create_base_task()

    def _session_flags():
        iso = conn.execute("SHOW transaction_isolation").fetchone()[0]
        ro = conn.execute("SHOW transaction_read_only").fetchone()[0]
        return iso, ro

    assert _session_flags() == ("read committed", "off")
    assert client.get(f"/api/personal-agent/tasks/{tid}").status_code == 200
    assert _session_flags() == ("read committed", "off")
    assert client.post(
        "/api/personal-agent/review",
        json={"task_id": tid, "base_revision": 1, "references": [ev_a1["ref"]]},
    ).status_code == 200
    assert _session_flags() == ("read committed", "off")
    pa_evidence.verify_references(conn, [ev_a1["ref"]], ev_a1["ref"]["source_id"])
    assert _session_flags() == ("read committed", "off")
