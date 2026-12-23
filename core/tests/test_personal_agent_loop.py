"""M1：双模型槽位、费用透明与受控 tools-in-a-loop 离线验收。"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shiyuan import (
    api,
    db,
    indexer,
    intelligence,
    knowledge,
    model_settings,
    privacy_gate,
    projects,
    retrieval,
    scanner,
    store,
    usage_ledger,
)
from shiyuan.personal_agent import agent_loop, conversation_models, evidence, grounding, memories, models, resume_model, verification


def _uid() -> str:
    return uuid.uuid4().hex[:12]


def _sse(resp) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in resp.text.replace("\r\n", "\n").split("\n\n"):
        lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    return events


def _configure_models(conn, *, fast: bool = False) -> None:
    payload = {
        "provider": "openai",
        "base_url": "https://mock-loop.invalid/v1",
        "model": "stub-main-model",
        "api_key": "sk-main-loop-secret",
        "allow_cloud": True,
    }
    if fast:
        payload.update({
            "fast_enabled": True,
            "fast_provider": "openai",
            "fast_base_url": "https://mock-fast.invalid/v1",
            "fast_model": "stub-fast-model",
            "fast_api_key": "sk-fast-loop-secret",
        })
    model_settings.update_settings(conn, payload)


def _seed_docs(conn, tmp_path, files: dict[str, str]):
    root = tmp_path / "资料"
    root.mkdir(exist_ok=True)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    src = store.add_source(conn, root, label="远帆库")["source_id"]
    scanner.scan_source(conn, src)
    indexer.index_pending(conn, src, ignore_budget=True)
    return src


def _pool_item(conn, *, goal: str, source_id: str, name: str | None = None) -> dict[str, Any]:
    packet = evidence.collect_candidates(
        conn, models.CandidatesRequest(goal=goal, source_id=source_id, hard_constraints=[]))
    for cand in packet["evidence"]:
        if not isinstance(cand.get("ref"), dict):
            continue
        if name and cand.get("name") != name:
            continue
        return {
            "origin": "found",
            "name": cand.get("name"),
            "ext": cand.get("ext") or "",
            "source_id": source_id,
            "page": cand.get("page"),
            "sheet": cand.get("sheet"),
            "snippet": str(cand.get("excerpt") or cand.get("snippet") or ""),
            "ref": conversation_models.clean_ref_dict(cand["ref"]),
            "also_in": [],
        }
    raise AssertionError(f"未找到候选 {goal} / {name}")


@pytest.fixture()
def loop_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    conn = db.connect(tmp_path / "loop.db")
    db.init_db(conn)
    draft_text = "远帆采购第一批讨论稿：拟先付款，再验收，尚未批准，预算上限 12 万元。"
    formal_text = (
        "远帆采购第一批正式通知：现行规定为先验收，再付款；验收周期为 15 个工作日，"
        "需由项目负责人签字确认，且验收前不得支付任何预付款项。"
    )
    src = _seed_docs(conn, tmp_path, {
        "远帆采购第一批讨论稿.md": draft_text,
        "远帆采购第一批正式通知.md": formal_text,
    })
    yield {"conn": conn, "tmp_path": tmp_path, "source_id": src}
    api.app.dependency_overrides.pop(api.get_conn, None)
    conn.close()


@pytest.mark.unit
def test_pinned_constraints_local_url_and_cost_helpers():
    pinned = agent_loop.extract_pinned_constraints(
        "只查第一批的现行规定，按表格输出，不要历史", scope_label="远帆库")
    joined = "\n".join(pinned)
    assert "只查第一批" in joined
    assert "按表格输出" in joined
    assert "仅限知识库：远帆库" in joined

    assert model_settings.is_local_url("http://192.168.1.8:11434") is False
    assert model_settings.is_local_url("http://192.168.1.8:11434", allow_lan=True) is True
    assert model_settings.is_local_url("http://10.2.3.4:8000", allow_lan=True) is True
    assert model_settings.is_local_url("http://172.16.2.9:8000", allow_lan=True) is True
    assert model_settings.is_local_url("http://8.8.8.8:8000", allow_lan=True) is False
    assert usage_ledger.estimate_cost("deepseek-chat", 1000, 500) > 0
    assert usage_ledger.estimate_cost("unknown-local-model", 1000, 500) == 0.0


@pytest.mark.pg
def test_multihop_tool_loop_expands_chunk_and_keeps_pinned_constraints(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    draft = _pool_item(conn, goal="远帆采购第一批讨论稿", source_id=src,
                       name="远帆采购第一批讨论稿.md")
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    formal_chunk_id = formal["ref"]["chunk_id"]
    assert formal_chunk_id and formal_chunk_id != draft["ref"]["chunk_id"]

    prompts: list[str] = []
    calls = {"n": 0}

    def _fake(_settings, messages, _timeout, **_kwargs):
        calls["n"] += 1
        prompts.append(messages[-1]["content"])
        if calls["n"] == 1:
            return json.dumps({
                "action_type": "tool", "tool": "search_kb",
                "args": {"query": "远帆采购第一批正式通知"},
            }, ensure_ascii=False)
        if calls["n"] == 2:
            return json.dumps({
                "action_type": "tool", "tool": "read_chunk_window",
                "args": {"chunk_id": formal_chunk_id, "before_chars": 400, "after_chars": 400},
            }, ensure_ascii=False)
        return json.dumps({
            "action_type": "final",
            "selected_ids": ["E2"],
            "used_memory_ids": [],
            "action": "远帆采购第一批正式通知规定先验收再付款，验收周期 15 个工作日，验收前不得支付预付款项。",
            "inference": "",
            "basis": "依据 E2",
            "insufficient_evidence": False,
            "gaps": [],
            "claims": [{
                "claim_text": "远帆采购第一批正式通知规定先验收再付款，验收周期 15 个工作日，验收前不得支付预付款项。",
                "kind": "fact", "source_ids": ["E2"], "memory_ids": [],
                "supporting_quote": "验收前不得支付任何预付款项",
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[draft["ref"]["asset_id"]])
    assert auth["allowed"] is True
    budget = agent_loop.make_budget()
    res = agent_loop.run(
        conn,
        auth=auth,
        budget=budget,
        message="只查第一批的现行规定，按表格输出，不要历史：付款顺序和验收要求是什么？",
        scope_label="远帆库",
        turn_source_id=src,
        task_id=None,
        evidence_pool=[draft],
    )
    assert res["ok"] is True, res
    tools = [s["tool"] for s in res["steps"] if s["kind"] == "tool"]
    assert tools[:2] == ["search_kb", "read_chunk_window"]
    assert any("读取 E2 原文窗口" in s["summary"] for s in res["steps"])
    # 原始 snippet 只有 280 字截断；扩窗后核验能读取到后文约束
    lens = [len(str(it.get("window_text") or "")) for it in res["evidence_pool"] if it["id"] == "E2"]
    assert lens and lens[0] > 60
    # 每一轮模型上下文仍包含固定约束，不被工具输出挤掉
    assert all("只查第一批" in p or "固定约束" in p for p in prompts)
    assert any("只查第一批" in p for p in prompts)
    # 工具搜索后 E2 被纳入最终证据池且核验通过
    assert any(it["id"] == "E2" and it["name"] == "远帆采购第一批正式通知.md"
               for it in res["evidence_pool"])
    assert res["verification"]["passed"] >= 1


@pytest.mark.pg
def test_unauthorized_chunk_read_is_denied(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    calls = {"n": 0}

    def _fake(_settings, _messages, _timeout, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps({
                "action_type": "tool", "tool": "read_chunk_window",
                "args": {"chunk_id": "chunk_forbidden_xyz"},
            }, ensure_ascii=False)
        return json.dumps({
            "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
            "action": "正式通知规定先验收再付款。", "inference": "", "basis": "依据 E1",
            "insufficient_evidence": False, "gaps": [],
            "claims": [{"claim_text": "正式通知规定先验收再付款。", "kind": "fact",
                        "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "先验收，再付款"}],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[formal["ref"]["asset_id"]])
    res = agent_loop.run(
        conn, auth=auth, budget=agent_loop.make_budget(),
        message="付款顺序是什么？", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[formal],
    )
    assert res["ok"] is True
    blocked = [s for s in res["steps"] if s["tool"] == "read_chunk_window"]
    assert blocked and blocked[0]["status"] == "blocked"
    assert "拒绝" in blocked[0]["summary"]


@pytest.mark.pg
def test_self_repair_once_and_second_failure_fail_closed(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    draft = _pool_item(conn, goal="远帆采购第一批讨论稿", source_id=src,
                       name="远帆采购第一批讨论稿.md")
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    bad_final = {
        "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
        "action": "现行规定为先付款，再验收。", "inference": "", "basis": "依据 E1",
        "insufficient_evidence": False, "gaps": [],
        "claims": [{"claim_text": "现行规定为先付款，再验收。", "kind": "fact",
                    "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "先付款，再验收"}],
    }
    good_final = {
        "action_type": "final", "selected_ids": ["E2"], "used_memory_ids": [],
        "action": "远帆采购第一批正式通知的现行规定为先验收，再付款。", "inference": "", "basis": "依据 E2",
        "insufficient_evidence": False, "gaps": [],
        "claims": [{"claim_text": "远帆采购第一批正式通知的现行规定为先验收，再付款。", "kind": "fact",
                    "source_ids": ["E2"], "memory_ids": [], "supporting_quote": "先验收，再付款"}],
    }

    prompts: list[str] = []

    def _fake_repair(_settings, messages, _timeout, **_kwargs):
        prompts.append(messages[-1]["content"])
        return json.dumps(bad_final if len(prompts) == 1 else good_final, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake_repair)
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[draft["ref"]["asset_id"]])
    res = agent_loop.run(
        conn, auth=auth, budget=agent_loop.make_budget(),
        message="第一批现行规定是什么？", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[draft, formal],
    )
    assert res["ok"] is True, res
    assert res["verification"]["repair_attempted"] is True
    assert len(prompts) == 2
    assert "verification_failed" in prompts[1] or "status_upgrade" in prompts[1]
    assert res["final"]["selected_ids"] == ["E2"]

    def _fake_always_bad(_settings, _messages, _timeout, **_kwargs):
        return json.dumps(bad_final, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake_always_bad)
    budget2 = agent_loop.make_budget()
    res2 = agent_loop.run(
        conn, auth=auth, budget=budget2,
        message="第一批现行规定是什么？", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[draft, formal],
    )
    assert res2["ok"] is False
    assert res2["reason"] == "verification_failed"
    assert budget2.model_calls == 2


@pytest.mark.pg
def test_local_only_blocks_cloud_and_uses_local_fallback_slot(loop_env):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    proj = projects.create_project(conn, "涉密采购项目", privacy_policy="local_only")
    projects.add_source_path(conn, proj["project_id"], env["tmp_path"] / "资料")
    asset_id = conn.execute(
        "SELECT asset_id FROM asset_locations WHERE source_id = ? LIMIT 1", (src,)
    ).fetchone()["asset_id"]
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[asset_id])
    assert auth["allowed"] is False
    assert auth["code"] == "privacy_blocked"

    model_settings.update_settings(conn, {
        "local_fallback_enabled": True,
        "local_fallback_base_url": "http://192.168.1.50:11434",
        "local_fallback_model": "lab-local-qwen",
        "allow_lan_local": False,
    })
    denied = model_settings.local_fallback_settings(model_settings.load_settings(conn))
    assert denied is None
    auth_denied = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[asset_id])
    assert auth_denied["allowed"] is False

    model_settings.update_settings(conn, {"allow_lan_local": True})
    auth_lan = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[asset_id])
    assert auth_lan["allowed"] is True
    assert auth_lan["provider"] == "local"
    assert auth_lan["reason"] == "project_local_only_fallback_slot"
    assert auth_lan["settings"]["model"] == "lab-local-qwen"
    # 主配置的云端请求仍然被阻断（未回退为 external）
    assert model_settings.load_slot_settings(conn, "main")["provider"] == "openai"


@pytest.mark.pg
def test_plan_first_preview_confirm_usage_summary_and_cancel(loop_env, monkeypatch):
    env = loop_env
    conn, src, tmp_path = env["conn"], env["source_id"], env["tmp_path"]
    _configure_models(conn, fast=True)
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    monkeypatch.setenv("SHIYUAN_PA_AGENT_LOOP", "on")

    calls = {"n": 0}

    def _fake(_settings, messages, _timeout, **_kwargs):
        calls["n"] += 1
        content = messages[-1]["content"]
        if "提出最多 2 个" in content:
            return json.dumps({"queries": []}, ensure_ascii=False)
        if "可用只读工具" in content:
            return json.dumps({
                "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
                "action": "远帆采购第一批正式通知的现行规定为先验收，再付款。", "inference": "", "basis": "依据 E1",
                "insufficient_evidence": False, "gaps": [],
                "claims": [{"claim_text": "远帆采购第一批正式通知的现行规定为先验收，再付款。", "kind": "fact",
                            "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "先验收，再付款"}],
            }, ensure_ascii=False)
        return json.dumps({"queries": []}, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    cid = client.post("/api/personal-agent/conversations", json={}).json()["conversation_id"]

    req1 = _uid()
    resp = client.post(f"/api/personal-agent/conversations/{cid}/turns", json={
        "request_id": req1, "text": "远帆采购第一批付款顺序是什么？", "execution_mode": "plan_first",
    })
    assert resp.status_code == 200, resp.text[:400]
    ev1 = _sse(resp)
    assert any(e["event"] == "plan_preview" for e in ev1)
    preview = next(e for e in ev1 if e["event"] == "plan_preview")["plan"]
    assert preview["plan_id"] == f"plan_{req1}"
    assert preview["uses_cloud"] is True
    assert preview["expected_model_calls"] >= 1
    assert not any(e["event"] == "done" for e in ev1)

    confirm = client.post(
        f"/api/personal-agent/conversations/{cid}/turns/{req1}/confirm",
        json={"confirmed": True},
    )
    assert confirm.status_code == 200, confirm.text[:400]
    ev2 = _sse(confirm)
    done = next(e for e in ev2 if e["event"] == "done")
    msg = done["message"]
    assert msg["status"] == "completed"
    assert msg["blocks"]
    usage = done["usage_summary"]
    assert usage["calls"] >= 2
    assert usage["input_tokens"] > 0 and usage["output_tokens"] > 0
    assert "stub-main-model" in usage["models_used"]
    assert "stub-fast-model" in usage["models_used"]
    assert {item["tier"] for item in usage["by_model"]} >= {"fast", "main"}
    assert msg["usage_summary"]["calls"] == usage["calls"]

    # 取消计划
    req2 = _uid()
    resp2 = client.post(f"/api/personal-agent/conversations/{cid}/turns", json={
        "request_id": req2, "text": "再查一次付款顺序", "execution_mode": "plan_first",
    })
    assert any(e["event"] == "plan_preview" for e in _sse(resp2))
    cancel = client.post(
        f"/api/personal-agent/conversations/{cid}/turns/{req2}/confirm",
        json={"confirmed": False, "override_mode": "cancel"},
    )
    ev3 = _sse(cancel)
    assert any(e["event"] == "cancelled" for e in ev3)
    done3 = next(e for e in ev3 if e["event"] == "done")
    assert done3["message"]["status"] == "cancelled"
    assert formal["ref"]["asset_id"]


@pytest.mark.pg
def test_search_kb_and_recall_memory_filter_local_only_for_external_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    conn = db.connect(tmp_path / "p01.db")
    db.init_db(conn)
    try:
        regular_root = tmp_path / "常规资料"
        regular_root.mkdir()
        (regular_root / "公开通知.md").write_text(
            "公开项目排期通知：周三发布公开版本，负责人公开评审。", encoding="utf-8")
        secret_root = tmp_path / "涉密资料"
        secret_root.mkdir()
        (secret_root / "涉密付款通知.md").write_text(
            "星河绝密付款条款：内部代号紫藤计划，先付款后保密验收。", encoding="utf-8")
        reg_src = store.add_source(conn, regular_root, label="公开库")["source_id"]
        sec_src = store.add_source(conn, secret_root, label="涉密库")["source_id"]
        scanner.scan_source(conn, reg_src)
        scanner.scan_source(conn, sec_src)
        indexer.index_pending(conn, reg_src, ignore_budget=True)
        indexer.index_pending(conn, sec_src, ignore_budget=True)
        reg_proj = projects.create_project(conn, "公开项目")
        projects.add_source_path(conn, reg_proj["project_id"], regular_root)
        sec_proj = projects.create_project(conn, "涉密项目", privacy_policy="local_only")
        projects.add_source_path(conn, sec_proj["project_id"], secret_root)
        _configure_models(conn)

        secret_item = _pool_item(conn, goal="涉密付款通知", source_id=sec_src, name="涉密付款通知.md")
        regular_item = _pool_item(conn, goal="公开项目排期通知", source_id=reg_src, name="公开通知.md")
        secret_asset_id = secret_item["ref"]["asset_id"]
        secret_marker = "内部代号紫藤计划"

        def _fake_retrieve(_conn, *, queries, **_kwargs):
            q = queries[0] if queries else ""
            if "紫藤" in q or "涉密" in q:
                return [secret_item], list(queries), []
            return [regular_item], list(queries), []

        monkeypatch.setattr(agent_loop.retrieval, "_retrieve_cross_library", _fake_retrieve)

        # 模拟已授权的全局会话（montage：外层 auth 已判定 EXTERNAL，循环内补搜必须继续守 local_only）
        auth = {
            "allowed": True,
            "provider": intelligence.EXTERNAL,
            "settings": model_settings.load_slot_settings(conn, "main"),
        }
        assert auth["provider"] == intelligence.EXTERNAL

        calls = {"n": 0}
        prompts: list[str] = []

        def _fake_model(_settings, messages, _timeout, **_kwargs):
            calls["n"] += 1
            prompts.append(messages[-1]["content"])
            if calls["n"] == 1:
                return json.dumps({
                    "action_type": "tool", "tool": "search_kb",
                    "args": {"query": "紫藤计划 保密验收"},
                }, ensure_ascii=False)
            if calls["n"] == 2:
                return json.dumps({
                    "action_type": "tool", "tool": "search_kb",
                    "args": {"query": "公开项目排期 周三发布"},
                }, ensure_ascii=False)
            return json.dumps({
                "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
                "action": "公开项目排期通知写明周三发布公开版本。", "inference": "", "basis": "依据 E1",
                "insufficient_evidence": False, "gaps": [],
                "claims": [{
                    "claim_text": "公开项目排期通知写明周三发布公开版本。", "kind": "fact",
                    "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "周三发布公开版本",
                }],
            }, ensure_ascii=False)

        monkeypatch.setattr(knowledge, "_request", _fake_model)
        res = agent_loop.run(
            conn, auth=auth, budget=agent_loop.make_budget(),
            message="请查看紫藤计划相关内容", scope_label="全部知识库",
            turn_source_id=None, task_id=None, evidence_pool=[],
        )
        assert res["ok"] is True, res
        assert any(
            item.get("reason") == "local_only_blocked" and item.get("state") == "blocked"
            for item in res["excluded_sources"]
        )
        assert all(str(it.get("name")) != "涉密付款通知.md" for it in res["evidence_pool"])
        assert all(
            str(it.get("ref", {}).get("asset_id")) != secret_asset_id for it in res["evidence_pool"]
        )
        assert all(secret_marker not in p and secret_asset_id not in p for p in prompts[1:])
        search_steps = [
            st for st in res["steps"] if st.get("tool") == "search_kb"
        ]
        assert search_steps and search_steps[0]["hits"] == 0

        # recall_memory 同样在 EXTERNAL 模式下过滤关联 local_only 资产的记忆
        mem = memories.create_memory(conn, {
            "category": "preference", "memory_layer": "user",
            "title": "内部付款习惯", "content": "内部付款顺序先付款后验收（紫藤计划）",
            "scope_type": "topic", "scope_topic": "付款",
        })
        now = store.now_iso_us()
        with conn:
            conn.execute(
                "INSERT INTO pa_memory_sources (memory_source_id, memory_id, revision, source_kind,"
                " asset_id, source_id, doc_name, excerpt, local_only, state, created_at)"
                " VALUES (?, ?, 1, 'document_ref', ?, ?, ?, ?, FALSE, 'current', ?)",
                (store.new_id("pamsrc"), mem["memory_id"], secret_asset_id, sec_src,
                 "涉密付款通知.md", "内部代号紫藤计划", now),
            )
        state = agent_loop.LoopState(
            conn=conn, message="付款顺序是什么？", scope_label="全部知识库",
            turn_source_id=None, task_id=None, auth=auth,
            budget=agent_loop.make_budget(), evidence_pool=[],
        )
        payload, hits, _summary = agent_loop._tool_recall_memory(state, {"query": "付款顺序"})  # noqa: SLF001
        assert hits == 0
        assert payload["items"] == []
        assert state.recalled_memories == []
        assert any(
            item.get("reason") == "local_only_blocked" for item in state.excluded_sources
        )
    finally:
        conn.close()


@pytest.mark.pg
def test_remote_public_ollama_is_not_local_under_local_only(loop_env):
    env = loop_env
    conn, tmp_path = env["conn"], env["tmp_path"]
    model_settings.update_settings(conn, {
        "provider": "ollama",
        "base_url": "https://remote-ollama.example.com",
        "model": "qwen",
        "api_key": "",
        "allow_cloud": True,
        "allow_lan_local": False,
        "local_fallback_enabled": False,
    })
    assert model_settings.is_local_ollama(model_settings.load_settings(conn)) is False
    proj = projects.create_project(conn, "涉密远程模型项目", privacy_policy="local_only")
    projects.add_source_path(conn, proj["project_id"], tmp_path / "资料")

    resolved = intelligence.resolve(conn, "agentic_rag", project_id=proj["project_id"])
    assert resolved["allowed"] is False
    assert resolved["provider"] == intelligence.NONE
    assert resolved["reason"] == "project_local_only"
    assert intelligence.mode(conn, proj["project_id"]) == intelligence.NONE
    auth = privacy_gate.authorize_model(conn, "agentic_rag", project_id=proj["project_id"])
    assert auth["allowed"] is False
    assert auth["provider"] == intelligence.NONE
    assert auth["reason"] == "project_local_only"

    model_settings.update_settings(conn, {
        "local_fallback_enabled": True,
        "local_fallback_base_url": "http://127.0.0.1:11434",
        "local_fallback_model": "qwen-local",
    })
    fallback_auth = privacy_gate.authorize_model(conn, "agentic_rag", project_id=proj["project_id"])
    assert fallback_auth["allowed"] is True
    assert fallback_auth["provider"] == intelligence.LOCAL
    assert fallback_auth["reason"] == "project_local_only_fallback_slot"
    assert fallback_auth["settings"]["model"] == "qwen-local"
    assert intelligence.resolve(conn, "agentic_rag", project_id=proj["project_id"])["provider"] == intelligence.LOCAL


@pytest.mark.pg
def test_fast_slot_base_url_inheritance_and_key_non_leak(loop_env):
    env = loop_env
    conn = env["conn"]
    model_settings.update_settings(conn, {
        "provider": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "sk-main",
        "model": "deepseek-chat",
        "allow_cloud": True,
        "fast_enabled": True,
        "fast_provider": "openai",
        "fast_model": "deepseek-chat",
        "fast_base_url": "",
        "clear_fast_key": True,
    })
    fast = model_settings.load_slot_settings(conn, "fast")
    assert fast["base_url"] == "https://api.deepseek.com/v1"
    assert fast["api_key"] == "sk-main"

    model_settings.update_settings(conn, {
        "fast_enabled": True,
        "fast_provider": "openai",
        "fast_model": "kimi-k3.2-flash",
        "fast_base_url": "https://api.moonshot.cn/v1",
        "clear_fast_key": True,
    })
    fast2 = model_settings.load_slot_settings(conn, "fast")
    assert fast2["base_url"] == "https://api.moonshot.cn/v1"
    assert fast2["api_key"] == ""

    model_settings.update_settings(conn, {
        "fast_enabled": True,
        "fast_provider": "ollama",
        "fast_model": "qwen-fast",
        "fast_base_url": "",
        "clear_fast_key": True,
    })
    fast3 = model_settings.load_slot_settings(conn, "fast")
    assert fast3["provider"] == "ollama"
    assert fast3["base_url"] == ""
    assert fast3["api_key"] == ""


@pytest.mark.pg
def test_initial_empty_pool_can_search_then_final_and_fails_closed_without_evidence(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[])
    assert auth["allowed"] is True

    calls = {"n": 0}
    prompts: list[str] = []

    def _fake_search(_settings, messages, _timeout, **_kwargs):
        calls["n"] += 1
        prompts.append(messages[-1]["content"])
        if calls["n"] == 1:
            return json.dumps({
                "action_type": "tool", "tool": "search_kb",
                "args": {"query": "远帆采购第一批正式通知"},
            }, ensure_ascii=False)
        return json.dumps({
            "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
            "action": "远帆采购第一批正式通知规定先验收再付款。", "inference": "", "basis": "依据 E1",
            "insufficient_evidence": False, "gaps": [],
            "claims": [{
                "claim_text": "远帆采购第一批正式通知规定先验收再付款。", "kind": "fact",
                "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "先验收，再付款",
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake_search)
    res = agent_loop.run(
        conn, auth=auth, budget=agent_loop.make_budget(),
        message="付款顺序是什么？", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[],
    )
    assert res["ok"] is True, res
    assert '"initial_evidence_empty": true' in prompts[0]
    assert res["final"]["selected_ids"] == ["E1"]
    assert res["evidence_pool"] and res["verification"]["passed"] >= 1

    def _fake_no_evidence(_settings, _messages, _timeout, **_kwargs):
        return json.dumps({
            "action_type": "final", "selected_ids": [], "used_memory_ids": [],
            "action": "这是一段没有原文依据的断言。", "inference": "", "basis": "",
            "insufficient_evidence": False, "gaps": [], "claims": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake_no_evidence)
    failed = agent_loop.run(
        conn, auth=auth, budget=agent_loop.make_budget(),
        message="付款顺序是什么？", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[],
    )
    assert failed["ok"] is False


@pytest.mark.pg
def test_table_mode_enabled_when_evidence_contains_csv(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[])
    pool_item = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                           name="远帆采购第一批正式通知.md")
    pool_item = {**pool_item, "ext": "csv", "id": "E1", "n": 1}

    def _fake(_settings, _messages, _timeout, **_kwargs):
        return json.dumps({
            "action_type": "tool", "tool": "inspect_table",
            "args": {"asset_id": "ast_missing"},
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    res = agent_loop.run(
        conn, auth=auth, budget=agent_loop.make_budget(),
        message="请帮我查看这个文件内容", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[pool_item],
    )
    first_step = res["steps"][0]
    assert first_step["tool"] == "inspect_table"
    assert "白名单" not in first_step["summary"]


@pytest.mark.pg
def test_invoke_json_model_max_tokens_default_and_loop_override(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[formal["ref"]["asset_id"]])
    assert auth["allowed"] is True
    captured: list[int | None] = []

    def _fake(_settings, _messages, _timeout, **kwargs):
        captured.append(kwargs.get("max_tokens"))
        return json.dumps({
            "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
            "action": "远帆采购第一批正式通知的现行规定为先验收再付款。", "inference": "", "basis": "依据 E1",
            "insufficient_evidence": False, "gaps": [],
            "claims": [{
                "claim_text": "远帆采购第一批正式通知的现行规定为先验收再付款。", "kind": "fact",
                "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "先验收，再付款",
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    parsed, err_code, _ = resume_model._invoke_json_model(
        conn, auth=auth, budget=agent_loop.make_budget(),
        system_prompt="sys", untrusted_blocks=[("ctx", "hello")],
    )
    assert parsed is not None and err_code is None
    assert captured and captured[0] is not None and captured[0] >= 1600

    captured.clear()
    budget = agent_loop.make_budget()
    assert budget.max_model_calls == agent_loop.MAX_TURNS + 2
    assert budget.total_s >= 60.0
    res = agent_loop.run(
        conn, auth=auth, budget=budget,
        message="第一批现行规定是什么？", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[formal],
    )
    assert res["ok"] is True, res
    assert captured and all(value is not None and value >= 2400 for value in captured)


@pytest.mark.pg
def test_table_tool_transcript_keeps_aggregate_args(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[formal["ref"]["asset_id"]])
    prompts: list[str] = []

    def _fake(_settings, messages, _timeout, **_kwargs):
        prompts.append(messages[-1]["content"])
        if len(prompts) == 1:
            return json.dumps({
                "action_type": "tool", "tool": "aggregate_table",
                "args": {
                    "asset_id": "ast_table_x", "sheet": "Sheet1", "op": "sum",
                    "column": "金额", "group_by": "批次",
                    "filters": [{"column": "批次", "op": "eq", "value": "第一批"}],
                    "limit_rows": 20,
                },
            }, ensure_ascii=False)
        return json.dumps({
            "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
            "action": "远帆采购第一批正式通知的现行规定为先验收再付款。", "inference": "", "basis": "依据 E1",
            "insufficient_evidence": False, "gaps": [],
            "claims": [{
                "claim_text": "远帆采购第一批正式通知的现行规定为先验收再付款。", "kind": "fact",
                "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "先验收，再付款",
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    res = agent_loop.run(
        conn, auth=auth, budget=agent_loop.make_budget(),
        message="按表格查看现行规定是什么？", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[formal],
    )
    assert res["ok"] is True, res
    assert len(prompts) >= 2
    for token in ('"asset_id": "ast_table_x"', '"sheet": "Sheet1"', '"op": "sum"',
                  '"column": "金额"', '"group_by": "批次"', '"filters"', '"limit_rows": 20'):
        assert token in prompts[1], token


@pytest.mark.pg
def test_repairable_validation_failures_emit_fix_instruction_and_repair_once(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[formal["ref"]["asset_id"]])
    good = {
        "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
        "action": "远帆采购第一批正式通知的现行规定为先验收再付款。", "inference": "", "basis": "依据 E1",
        "insufficient_evidence": False, "gaps": [],
        "claims": [{
            "claim_text": "远帆采购第一批正式通知的现行规定为先验收再付款。", "kind": "fact",
            "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "先验收，再付款",
        }],
    }
    action_too_short = {
        "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
        "action": "短", "inference": "", "basis": "", "insufficient_evidence": False,
        "gaps": [], "claims": good["claims"],
    }
    missing_claims = {
        "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
        "action": "远帆采购第一批正式通知的现行规定为先验收再付款。", "inference": "", "basis": "",
        "insufficient_evidence": False, "gaps": [],
    }

    for first_bad, expected_reason in ((action_too_short, "action_length"),
                                       (missing_claims, "missing_claims")):
        prompts: list[str] = []

        def _fake(_settings, messages, _timeout, **_kwargs):
            prompts.append(messages[-1]["content"])
            return json.dumps(first_bad if len(prompts) == 1 else good, ensure_ascii=False)

        monkeypatch.setattr(knowledge, "_request", _fake)
        res = agent_loop.run(
            conn, auth=auth, budget=agent_loop.make_budget(),
            message="第一批现行规定是什么？", scope_label="远帆库",
            turn_source_id=src, task_id=None, evidence_pool=[formal],
        )
        assert res["ok"] is True, res
        assert res["verification"]["repair_attempted"] is True
        assert len(prompts) == 2
        assert expected_reason in prompts[1]
        assert "fix_instruction" in prompts[1]
        assert "supporting_quote" in prompts[1]


@pytest.mark.pg
def test_failed_turn_trace_preserves_real_verification_issues(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    draft = _pool_item(conn, goal="远帆采购第一批讨论稿", source_id=src,
                       name="远帆采购第一批讨论稿.md")
    bad_final = {
        "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
        "action": "正式通知规定先付款再验收。", "inference": "", "basis": "依据 E1",
        "insufficient_evidence": False, "gaps": [],
        "claims": [{
            "claim_text": "正式通知规定先付款再验收。", "kind": "fact",
            "source_ids": ["E1"], "memory_ids": [],
            "supporting_quote": "完全不存在的原文片段",
        }],
    }
    prompts: list[str] = []
    monkeypatch.setenv("SHIYUAN_PA_AGENT_LOOP", "on")

    def _fake(_settings, messages, _timeout, **_kwargs):
        system_text = messages[0]["content"] if messages else ""
        if "提出最多" in system_text or "子问题" in system_text:
            return json.dumps({"queries": []}, ensure_ascii=False)
        prompts.append(messages[-1]["content"])
        return json.dumps(bad_final, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    cid = client.post("/api/personal-agent/conversations", json={"title": "失败轨迹"}).json()["conversation_id"]
    resp = client.post(f"/api/personal-agent/conversations/{cid}/turns",
                       json={"request_id": "req_" + _uid(),
                             "text": "只看远帆库：远帆采购第一批正式通知的现行规定是什么？"})
    assert resp.status_code == 200
    events = _sse(resp)
    done = [e for e in events if e.get("event") == "done"][-1]
    msg = done["message"]
    assert msg["mode"] == "local"
    assert len(prompts) == 2
    assert "'E1'" in prompts[1] or "E1" in prompts[1]
    assert "fix_instruction" in prompts[1]
    trace_resp = client.get(f"/api/personal-agent/conversations/{cid}/messages/{msg['message_id']}/trace")
    assert trace_resp.status_code == 200
    verification = trace_resp.json()["verification"]
    assert verification["issues"]
    assert any(item.get("kind") != "fallback" for item in verification["issues"])
    assert verification["repair_attempted"] is True


@pytest.mark.pg
def test_cross_document_two_claims_pass_verification(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    draft = _pool_item(conn, goal="远帆采购第一批讨论稿", source_id=src,
                       name="远帆采购第一批讨论稿.md")
    formal_snippet = "远帆采购第一批正式规定：先验收再付款，账期 30 天，质保金 5%。"
    draft_snippet = "远帆采购第一批讨论稿（尚未批准）：有人建议先付款再验收，账期 15 天，仅供讨论。"
    formal = {**formal, "snippet": formal_snippet}
    draft = {**draft, "snippet": draft_snippet}
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[formal["ref"]["asset_id"]])
    assert auth["allowed"] is True

    def _fake(_settings, _messages, _timeout, **_kwargs):
        return json.dumps({
            "action_type": "final", "selected_ids": ["E1", "E2"], "used_memory_ids": [],
            "action": "远帆采购第一批现行规定为先验收再付款，不是先付款，账期 30 天 [E1]；讨论稿建议先付款、账期 15 天但尚未批准，不能作为现行规定 [E2]。",
            "inference": "", "basis": "依据 E1、E2", "insufficient_evidence": False, "gaps": [],
            "claims": [
                {
                    "claim_text": "远帆采购第一批现行规定为先验收再付款，账期 30 天。", "kind": "fact",
                    "source_ids": ["E1"], "memory_ids": [],
                    "supporting_quote": "先验收再付款，账期 30 天",
                },
                {
                    "claim_text": "讨论稿建议账期 15 天但尚未批准，不能作为现行规定。", "kind": "fact",
                    "source_ids": ["E2"], "memory_ids": [],
                    "supporting_quote": "账期 15 天，仅供讨论",
                },
            ],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    res = agent_loop.run(
        conn, auth=auth, budget=agent_loop.make_budget(),
        message="第一批执行先验收还是先付款？讨论稿的 15 天算现行规定吗？",
        scope_label="远帆库", turn_source_id=src, task_id=None,
        evidence_pool=[formal, draft],
    )
    assert res["ok"] is True, res
    assert res["verification"]["passed"] >= 2
    assert res["verification"]["blocked"] == 0


@pytest.mark.pg
def test_grounding_failure_preserves_real_issues_in_verification(loop_env, monkeypatch):
    env = loop_env
    conn, src = env["conn"], env["source_id"]
    _configure_models(conn)
    formal = _pool_item(conn, goal="远帆采购第一批正式通知", source_id=src,
                        name="远帆采购第一批正式通知.md")
    auth = resume_model.authorize_resume_model(conn, source_id=src, asset_ids=[formal["ref"]["asset_id"]])

    prompts: list[str] = []

    def _fake(_settings, messages, _timeout, **_kwargs):
        prompts.append(messages[-1]["content"])
        return json.dumps({
            "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
            "action": "远帆采购第一批正式通知的现行规定为先验收再付款，预算上限 12 亿元。",
            "inference": "", "basis": "依据 E1", "insufficient_evidence": False, "gaps": [],
            "claims": [{
                "claim_text": "远帆采购第一批正式通知的现行规定为先验收再付款。", "kind": "fact",
                "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "先验收，再付款",
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _fake)
    res = agent_loop.run(
        conn, auth=auth, budget=agent_loop.make_budget(),
        message="第一批现行规定是什么？", scope_label="远帆库",
        turn_source_id=src, task_id=None, evidence_pool=[formal],
    )
    assert res["ok"] is False
    assert res["verification"]["repair_attempted"] is True
    assert res["verification"]["issues"]
    assert any(item.get("kind") != "fallback" for item in res["verification"]["issues"])
    assert len(prompts) == 2
    reprompt = prompts[1]
    assert "fix_instruction" in reprompt
    assert "number_or_unit" in reprompt
    assert '"field": "action"' in reprompt
    assert '"kind": "number_or_unit"' in reprompt
    assert '"detail"' in reprompt


def _grounding_result(action: str, evidence: str, *, message: str = "") -> dict:
    return grounding.verify_claims(
        action=action, inference="", basis="依据 E1", gaps=[], selected_ids=["E1"],
        used_memory_ids=[], evidence_pool=[{"id": "E1", "snippet": evidence}],
        recalled_memories=[], message=message, task_summary="",
        insufficient_evidence=False,
    )


@pytest.mark.unit
def test_grounding_l1_single_subject_parallel_clauses_keep_full_sentence():
    evidence = (
        "远帆采购第一批正式付款规定：先验收再付款，账期 30 天，质保金 5%，批准日期 2026-11-15。"
    )
    first = _grounding_result(
        "远帆采购第一批货验收后账期为 30 天，质保金为 5%[E1]。",
        evidence, message="第一批货收完以后多久结账？有没有质保金？",
    )
    assert first.get("fallback_reason") is None, first
    second = _grounding_result(
        "第一批收货验收后 30 天结账，质保金为 5%[E1]。",
        evidence, message="第一批货收完以后多久结账？有没有质保金？",
    )
    assert second.get("fallback_reason") is None, second


@pytest.mark.unit
def test_grounding_l3_csv_format_word_and_calc_window_pass():
    evidence = (
        "批次,类目,金额\n第一批,设备,120000\n第一批,耗材,35000\n第一批,服务,45000\n第二批,设备,80000\n"
        '[已核验表格计算] sum(金额) FILTER {"批次": "第一批"} = 200000（行 2-5，hash=abc）\n'
        '[已核验表格计算] avg(金额) FILTER {"批次": "第一批"} = 66666.66666666666666666666667'
        '（约 66666.67）（行 2-5，hash=def）'
    )
    res = _grounding_result(
        "按采购明细 CSV，第一批金额合计为 200000，平均每项约 66666.67[E1]。",
        evidence, message="按采购明细 CSV，第一批金额合计和平均每项金额分别是多少？",
    )
    assert res.get("fallback_reason") is None, res


@pytest.mark.unit
def test_grounding_competing_subjects_comma_clauses_still_block_cross_pairing():
    evidence = "A设备报价 100 元，B设备报价 200 元"
    res = _grounding_result("A设备报价 200 元[E1]。", evidence, message="A设备的报价是多少？")
    assert res.get("fallback_reason") is not None
