"""M2：过程与核验轨迹（pa_turn_traces / trace_step / trace_summary / 敏感信息扫描）离线验收。"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, knowledge, model_settings, scanner, store
from shiyuan.personal_agent import evidence, models, conversation_models


def _sse(resp) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in resp.text.replace("\r\n", "\n").split("\n\n"):
        lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    return events


def _seed_env(tmp_path):
    conn = db.connect(tmp_path / "trace.db")
    db.init_db(conn)
    root = tmp_path / "资料"
    root.mkdir(exist_ok=True)
    (root / "远帆采购第一批正式通知.md").write_text(
        "远帆采购第一批正式通知：现行规定为先验收，再付款；验收周期为 15 个工作日，"
        "且验收前不得支付任何预付款项。", encoding="utf-8")
    src = store.add_source(conn, root, label="远帆库")["source_id"]
    scanner.scan_source(conn, src)
    indexer.index_pending(conn, src, ignore_budget=True)
    model_settings.update_settings(conn, {
        "provider": "openai", "base_url": "https://mock-loop.invalid/v1",
        "model": "stub-main-model", "api_key": "sk-trace-secret-123456", "allow_cloud": True,
        "fast_enabled": True, "fast_provider": "openai",
        "fast_base_url": "https://mock-fast.invalid/v1", "fast_model": "stub-fast-model",
        "fast_api_key": "sk-fast-secret-654321",
    })
    return conn, src


@pytest.fixture()
def trace_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    conn, src = _seed_env(tmp_path)
    yield {"conn": conn, "src": src, "tmp_path": tmp_path}
    api.app.dependency_overrides.pop(api.get_conn, None)
    conn.close()


def _fake_loop_factory():
    def _fake(_settings, messages, _timeout, **_kwargs):
        content = messages[-1]["content"]
        sys_text = messages[0]["content"] if messages else ""
        if "提出最多" in content or "提出最多" in sys_text:
            return json.dumps({"queries": []}, ensure_ascii=False)
        if "可用只读工具" in sys_text:
            return json.dumps({
                "action_type": "final", "selected_ids": ["E1"], "used_memory_ids": [],
                "action": "远帆采购第一批正式通知规定先验收再付款，验收周期 15 个工作日，验收前不得支付预付款项。",
                "inference": "", "basis": "依据 E1", "insufficient_evidence": False, "gaps": [],
                "claims": [{
                    "claim_text": "远帆采购第一批正式通知规定先验收再付款，验收周期 15 个工作日，验收前不得支付预付款项。",
                    "kind": "fact", "source_ids": ["E1"], "memory_ids": [],
                    "supporting_quote": "验收前不得支付任何预付款项",
                }],
            }, ensure_ascii=False)
        return json.dumps({
            "selected_ids": ["E1"], "used_memory_ids": [],
            "action": "远帆采购第一批正式通知规定先验收再付款，验收周期 15 个工作日，验收前不得支付预付款项。",
            "inference": "", "basis": "依据 E1", "insufficient_evidence": False, "gaps": [],
            "claims": [{
                "claim_text": "远帆采购第一批正式通知规定先验收再付款，验收周期 15 个工作日，验收前不得支付预付款项。",
                "kind": "fact", "source_ids": ["E1"], "memory_ids": [],
                "supporting_quote": "验收前不得支付任何预付款项",
            }],
        }, ensure_ascii=False)
    return _fake


def _scan_no_leak(blob: str) -> None:
    assert not re.search(r"(?i)[a-z]:\\", blob), f"泄漏 Windows 绝对路径：{blob[:200]}"
    assert not re.search(r"(?i)/(?:users|home)/", blob), f"泄漏 Unix 绝对路径：{blob[:200]}"
    assert not re.search(r"(?i)\b(?:select\s+.+?\s+from|insert\s+into|delete\s+from)\b", blob), blob[:200]
    assert "Traceback (most recent call last)" not in blob
    assert "sk-trace-secret" not in blob and "sk-fast-secret" not in blob


@pytest.mark.pg
def test_trace_sse_persist_summary_detail_and_sensitive_scan(trace_env, monkeypatch):
    env = trace_env
    conn = env["conn"]
    monkeypatch.setenv("SHIYUAN_PA_AGENT_LOOP", "on")
    monkeypatch.setattr(knowledge, "_request", _fake_loop_factory())
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)

    cid = client.post("/api/personal-agent/conversations", json={}).json()["conversation_id"]
    req_id = uuid.uuid4().hex[:12]
    resp = client.post(f"/api/personal-agent/conversations/{cid}/turns", json={
        "request_id": req_id, "text": "远帆采购第一批的付款顺序和验收要求是什么？",
        "execution_mode": "direct",
    })
    assert resp.status_code == 200, resp.text[:400]
    events = _sse(resp)
    trace_events = [e for e in events if e["event"] == "trace_step"]
    assert trace_events, [e["event"] for e in events]
    assert any(e["step"].get("kind") == "verification" for e in trace_events)
    done = next(e for e in events if e["event"] == "done")
    msg = done["message"]
    summary = msg.get("trace_summary")
    assert summary and summary["steps_count"] >= 1
    assert summary["verified_passed"] >= 1

    row = conn.execute(
        "SELECT COUNT(*) AS c FROM pa_turn_traces WHERE conversation_id = ? AND request_id = ?",
        (cid, req_id),
    ).fetchone()
    assert int(row["c"]) == 1

    listed = client.get(f"/api/personal-agent/conversations/{cid}/messages").json()
    assistant = next(it for it in listed["items"] if it["role"] == "assistant")
    assert assistant["trace_summary"]["trace_id"] == summary["trace_id"]

    detail_resp = client.get(
        f"/api/personal-agent/conversations/{cid}/messages/{msg['message_id']}/trace"
    )
    assert detail_resp.status_code == 200, detail_resp.text[:300]
    detail = detail_resp.json()
    assert detail["steps"] and detail["verification"]["passed"] >= 1
    assert detail["usage"]["calls"] >= 1
    _scan_no_leak(json.dumps(detail, ensure_ascii=False))

    # 同 request_id 重放：返回 replayed，不重复插行
    replay = client.post(f"/api/personal-agent/conversations/{cid}/turns", json={
        "request_id": req_id, "text": "远帆采购第一批的付款顺序和验收要求是什么？",
        "execution_mode": "direct",
    })
    replay_events = _sse(replay)
    assert any(e["event"] == "done" and e.get("replayed") for e in replay_events)
    count2 = conn.execute(
        "SELECT COUNT(*) AS c FROM pa_turn_traces WHERE conversation_id = ? AND request_id = ?",
        (cid, req_id),
    ).fetchone()
    assert int(count2["c"]) == 1


@pytest.mark.pg
def test_old_path_trace_and_trace_not_found(trace_env, monkeypatch):
    env = trace_env
    conn = env["conn"]
    monkeypatch.setenv("SHIYUAN_PA_AGENT_LOOP", "off")
    monkeypatch.setattr(knowledge, "_request", _fake_loop_factory())
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)

    cid = client.post("/api/personal-agent/conversations", json={}).json()["conversation_id"]
    req_id = uuid.uuid4().hex[:12]
    resp = client.post(f"/api/personal-agent/conversations/{cid}/turns", json={
        "request_id": req_id, "text": "远帆采购第一批的付款顺序是什么？",
    })
    events = _sse(resp)
    done = next(e for e in events if e["event"] == "done")
    msg = done["message"]
    assert msg.get("trace_summary")
    assert any(e["event"] == "trace_step" for e in events)
    detail = client.get(
        f"/api/personal-agent/conversations/{cid}/messages/{msg['message_id']}/trace"
    ).json()
    kinds = [s["kind"] for s in detail["steps"]]
    assert "retrieval" in kinds and "verification" in kinds
    _scan_no_leak(json.dumps(detail, ensure_ascii=False))

    missing = client.get(
        f"/api/personal-agent/conversations/{cid}/messages/not_exist/trace"
    )
    assert missing.status_code == 404
