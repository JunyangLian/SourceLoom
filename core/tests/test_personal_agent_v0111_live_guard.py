"""v0.11.1 真实评测中断守卫与离线质量复核回归（仅回环假端点，无真实模型外发）。"""
from __future__ import annotations

import json
import socket
import ssl
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

from benchmarks import personal_agent_v0111_eval as bench
from benchmarks import personal_agent_v0111_guard as guard


PLAN_OK = json.dumps({"queries": []}, ensure_ascii=False)


def answer_ok(action: str = "第一轮作答时间不足30秒的样本排除。", selected: list[str] | None = None) -> str:
    return json.dumps({
        "selected_ids": selected if selected is not None else ["E1"],
        "used_memory_ids": [],
        "action": action,
        "inference": "",
        "basis": "",
        "insufficient_evidence": False,
        "gaps": [],
    }, ensure_ascii=False)


class _ScriptedServer:
    """仅绑定 127.0.0.1 的假 OpenAI 端点，按脚本返回响应；不访问外网。"""

    def __init__(self, responses: list[dict]):
        self.script = list(responses)
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self):  # noqa: ANN001
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    payload = {}
                outer.requests.append({"path": self.path, "payload": payload})
                spec = outer.script.pop(0) if outer.script else {"status": 500, "text": json.dumps({"error": "script_exhausted"})}
                status = int(spec.get("status", 200))
                headers = dict(spec.get("headers") or {})
                if spec.get("redirect"):
                    headers["Location"] = spec["redirect"]
                if "json_body" in spec:
                    content = spec["json_body"]
                elif "content" in spec:
                    content = json.dumps({"choices": [{"message": {"content": spec["content"]}}]}, ensure_ascii=False)
                else:
                    content = spec.get("text", json.dumps({"error": "simulated"}))
                body = content.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            do_POST = _handle  # noqa: N815
            do_GET = _handle  # noqa: N815

            def log_message(self, fmt, *args):  # noqa: A003
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _mini(case_ids: list[str]) -> dict:
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    by_id = {c["id"]: c for c in data["cases"]}
    return {
        "version": data.get("version"),
        "visible_library": data["visible_library"],
        "cases": [by_id[cid] for cid in case_ids],
        "controls": {},
    }


def _run(mini: dict, server: _ScriptedServer, tmp_path: Path, **kwargs):
    include_controls = kwargs.pop("include_controls", False)
    return bench.run_live_product_path(
        mini,
        authorized_model="local-guard",
        base_url=server.base_url,
        model="local-guard",
        api_key="sk-guard-dummy-never-print",
        output=tmp_path / f"run_{len(list(tmp_path.glob('run_*.json')))}.json",
        include_controls=include_controls,
        batch_total_budget=82,
        **kwargs,
    )


def test_replay_66_sequence_stops_at_23():
    events = ([{"success": True}] * 21) + ([{"success": False}] * 2) + ([{"success": True}] * 43)
    out = guard.replay_sequence(events)
    assert out["attempted"] == 23
    assert out["successes"] == 21
    assert out["failures"] == 2
    assert out["skipped_not_executed"] == 43
    assert out["blocked_attempted"] == 0
    assert out["stop_seq"] == 23
    assert out["stop_reason"] == "consecutive_transport_or_protocol_failures"


def test_guard_stops_before_next_task_and_same_task_answer(tmp_path):
    server = _ScriptedServer([
        {"content": PLAN_OK},
        {"status": 500, "text": json.dumps({"error": "upstream"})},
        {"content": json.dumps({"queries": "not-a-list"})},  # 第二题规划协议失败 -> 连续2次
        {"content": answer_ok()},
    ])
    try:
        batch = tmp_path / "batch.json"
        summary = _run(_mini(["C-01", "R-01"]), server, tmp_path, request_budget=4, batch_file=batch)
        assert len(server.requests) == 3, "第二次失败后同题回答必须挡在发送前"
        assert summary["status"] == "stopped_guard" and summary["guard_stopped"] is True
        assert summary["guard_stop_reason"] == "consecutive_transport_or_protocol_failures"
        row2 = summary["results"][1]
        assert row2["id"] == "R-01"
        assert row2["attempted_requests"] == 1
        assert any(rec["stage"] == "answer" and rec["attempted"] is False and rec["error"] == "guard_stopped" for rec in row2["call_records"])
        assert row2["model_score_eligible"] is False
        assert row2["guard_blocked"] is True
        assert summary["guard_blocked_rounds"] == 1
        assert summary["guard_blocked_excluded_from_model_score"] == 1
        assert summary["metrics"]["excluded_guard_blocked_rounds"] == 1
        state = json.loads(batch.read_text(encoding="utf-8"))
        assert state["guard_stopped"] is True and state["guard_consecutive_failures"] == 2
        assert len([e for e in state["guard_events"] if e.get("attempted")]) == 3
        assert (tmp_path / "batch.json.stop.json").exists()
    finally:
        server.close()


def test_same_task_two_failures_stops():
    server = _ScriptedServer([
        {"status": 500, "text": "{}"},
        {"status": 500, "text": "{}"},
        {"content": answer_ok()},
    ])
    try:
        with tempfile_dir() as tmp:
            batch = Path(tmp) / "batch.json"
            summary = _run(_mini(["C-01"]), server, Path(tmp), request_budget=2, batch_file=batch)
            assert len(server.requests) == 2
            assert summary["status"] == "stopped_guard"
            assert summary["guard_consecutive_failures"] == 2
            assert summary["guard_stop_reason"] == "consecutive_transport_or_protocol_failures"
    finally:
        server.close()


class tempfile_dir:
    def __init__(self):
        import tempfile
        self._ctx = tempfile.TemporaryDirectory(prefix="sl-guard-test-")

    def __enter__(self):
        return self._ctx.__enter__()

    def __exit__(self, *args):
        return self._ctx.__exit__(*args)


def test_cross_stage_restart_consecutive_and_stopped_batch(tmp_path):
    batch = tmp_path / "batch.json"
    s1 = _ScriptedServer([
        {"content": PLAN_OK},
        {"status": 500, "text": "{}"},
    ])
    try:
        r1 = _run(_mini(["C-01"]), s1, tmp_path, request_budget=2, batch_file=batch)
        assert len(s1.requests) == 2
        assert r1["status"] == "completed" and r1["guard_consecutive_failures"] == 1
        state1 = json.loads(batch.read_text(encoding="utf-8"))
        assert state1["guard_consecutive_failures"] == 1 and not state1["guard_stopped"]
    finally:
        s1.close()
    s2 = _ScriptedServer([
        {"content": json.dumps({"queries": "bad"})},
        {"content": answer_ok()},
    ])
    try:
        r2 = _run(_mini(["R-01"]), s2, tmp_path, request_budget=2, batch_file=batch)
        assert len(s2.requests) == 1
        assert r2["status"] == "stopped_guard"
        assert r2["guard_consecutive_failures"] == 2
        state2 = json.loads(batch.read_text(encoding="utf-8"))
        assert state2["guard_stopped"] is True
        used_after_stop = state2["used_requests"]
    finally:
        s2.close()
    s3 = _ScriptedServer([{"content": PLAN_OK}, {"content": answer_ok()}])
    try:
        r3 = _run(_mini(["K-05"]), s3, tmp_path, request_budget=2, batch_file=batch)
        assert len(s3.requests) == 0
        assert r3["status"] == "stopped_guard" and r3["guard_stopped"] is True
        state3 = json.loads(batch.read_text(encoding="utf-8"))
        assert state3["used_requests"] == used_after_stop
        assert "regression:case:K-05" not in state3["tasks"]
    finally:
        s3.close()
    # 切阶段/换输出均不能清零
    s4 = _ScriptedServer([{"content": PLAN_OK}, {"content": answer_ok()}])
    try:
        r4 = _run(_mini(["K-05"]), s4, tmp_path, request_budget=2, batch_file=batch, dataset_kind="reserve")
        assert len(s4.requests) == 0 and r4["status"] == "stopped_guard"
    finally:
        s4.close()


def test_auth_immediate_stop_and_sanitized_error_fields(tmp_path):
    marker = "SENSITIVE_PROMPT_OR_BODY_MARKER_12345"
    server = _ScriptedServer([
        {"status": 401, "text": json.dumps({"error": marker, "detail": "Bearer sk-should-not-leak"})},
        {"content": PLAN_OK},
        {"content": answer_ok()},
    ])
    try:
        batch = tmp_path / "batch.json"
        summary = _run(_mini(["C-01"]), server, tmp_path, request_budget=2, batch_file=batch)
        assert len(server.requests) == 1, "401 鉴权失败应第一次立即停止"
        assert summary["status"] == "stopped_guard"
        assert summary["guard_stop_reason"] == "auth_failed"
        ev = summary["guard_events"][0]
        assert ev["error_category"] == "auth_failed" and ev["http_status"] == 401
        assert ev["consecutive_failures"] == 1 and ev["stop_triggered"] is True
        serialized = (tmp_path / "run_0.json").read_text(encoding="utf-8")
        blob = serialized + (tmp_path / "batch.json.stop.json").read_text(encoding="utf-8") + batch.read_text(encoding="utf-8")
        for forbidden in (marker, "sk-should-not-leak", "Bearer", "sk-guard-dummy-never-print"):
            assert forbidden not in blob
    finally:
        server.close()


def test_rate_limit_retry_after_and_5xx_non_json_missing_timeout_categories(tmp_path):
    server = _ScriptedServer([
        {"status": 429, "headers": {"Retry-After": "7"}, "text": json.dumps({"error": "rate"})},
        {"status": 429, "headers": {"Retry-After": "7"}, "text": json.dumps({"error": "rate"})},
        {"content": answer_ok()},
    ])
    try:
        batch = tmp_path / "batch.json"
        summary = _run(_mini(["C-01"]), server, tmp_path, request_budget=2, batch_file=batch)
        assert len(server.requests) == 2
        assert summary["status"] == "stopped_guard"
        events = summary["guard_events"]
        assert [e["error_category"] for e in events] == ["rate_limited", "rate_limited"]
        assert [e["retry_after_s"] for e in events] == [7, 7]
        assert [e["http_status"] for e in events] == [429, 429]
    finally:
        server.close()
    # 内容非 JSON / 缺协议字段 / 耗时分类
    assert guard.validate_reply_contract("planning", "not json")["error_category"] == "content_unparseable"
    assert guard.validate_reply_contract("planning", json.dumps({"queries": "x"}))["error_category"] == "missing_protocol_field"
    assert guard.validate_reply_contract("answer", json.dumps({"selected_ids": []}))["error_category"] == "missing_protocol_field"
    assert guard.validate_reply_contract("answer", answer_ok())["protocol_ok"] is True
    assert guard.classify_exception(urllib.error.HTTPError("u", 403, "no", {}, None))["error_category"] == "auth_failed"
    assert guard.classify_exception(urllib.error.HTTPError("u", 404, "no", {}, None))["error_category"] == "model_unavailable"
    assert guard.classify_exception(urllib.error.HTTPError("u", 500, "no", {}, None))["error_category"] == "server_error"
    assert guard.classify_exception(TimeoutError("x"))["error_category"] == "timeout"
    assert guard.classify_exception(urllib.error.URLError(socket.gaierror("x")))["error_category"] == "dns_error"
    assert guard.classify_exception(urllib.error.URLError(ssl.SSLError("x")))["error_category"] == "tls_error"
    assert guard.classify_exception(urllib.error.URLError(ConnectionRefusedError("x")))["error_category"] == "connection_failed"
    # 纯状态机阈值
    immediate = guard.GuardPolicy()
    assert immediate.record_attempt(success=False, error_category="auth_failed", seq=1) is False
    for cat in ("model_unavailable", "scope_leak", "budget_exhausted", "duplicate_billing_risk", "redirect_blocked"):
        p = guard.GuardPolicy()
        assert p.record_attempt(success=False, error_category=cat, seq=1) is False
    p2 = guard.GuardPolicy()
    assert p2.record_attempt(success=False, error_category="rate_limited", seq=1) is True
    assert p2.record_attempt(success=False, error_category="server_error", seq=2) is False
    p3 = guard.GuardPolicy()
    assert p3.record_attempt(success=False, error_category="server_error", seq=1) is True
    assert p3.record_attempt(success=True, seq=2) is True
    assert p3.consecutive == 0
    assert p3.record_attempt(success=False, error_category="timeout", seq=3) is True
    assert p3.stopped is False
    # 正确拒答/空查询属于合法协议成功，不累加技术失败
    assert guard.validate_reply_contract("planning", json.dumps({"queries": []}))["protocol_ok"] is True


def test_redirect_blocked_and_no_implicit_retry(tmp_path):
    server = _ScriptedServer([
        {"status": 302, "headers": {"Location": "/redirected"}, "text": "redirecting"},
        {"content": answer_ok()},
    ])
    try:
        batch = tmp_path / "batch.json"
        summary = _run(_mini(["C-01"]), server, tmp_path, request_budget=2, batch_file=batch)
        assert len(server.requests) == 1
        assert server.requests[0]["path"].endswith("/chat/completions")
        assert all("/redirected" not in r["path"] for r in server.requests)
        assert summary["status"] == "stopped_guard"
        assert summary["guard_stop_reason"] == "redirect_blocked"
        assert summary["guard_events"][0]["http_status"] == 302
    finally:
        server.close()
    server2 = _ScriptedServer([{"status": 500, "text": "{}"}, {"status": 200, "content": answer_ok()}])
    try:
        with pytest.raises(urllib.error.HTTPError):
            bench._eval_guarded_post_json(f"{server2.base_url}/chat/completions", {"x": 1}, {}, 5.0)
        assert len(server2.requests) == 1, "单次发送不得隐式重试"
    finally:
        server2.close()


def test_guard_write_failure_blocks_before_send(monkeypatch, tmp_path):
    batch = tmp_path / "batch.json"
    # 先建立合法清单
    state, err = bench._load_batch_state(
        batch, authorized_model="local-guard", model="local-guard",
        endpoint_host="127.0.0.1", total_request_budget=82,
    )
    assert state is not None and err is None
    server = _ScriptedServer([{"content": PLAN_OK}, {"content": answer_ok()}])
    try:
        def fail_write(path, payload):
            raise OSError("simulated disk full")
        monkeypatch.setattr(bench, "_atomic_write_json", fail_write)
        summary = _run(_mini(["C-01"]), server, tmp_path, request_budget=2, batch_file=batch)
        assert len(server.requests) == 0, "守卫写盘失败必须禁止发送"
        assert summary["status"] == "stopped_guard"
        assert summary["guard_stop_reason"] == "guard_write_failure"
    finally:
        server.close()


def test_unknown_reservation_and_legacy_manifest_no_send(tmp_path):
    # 新清单 in_progress 预留
    batch = tmp_path / "inprog.json"
    batch.write_text(json.dumps({
        "batch_file": str(batch), "authorized_model": "local-guard", "model": "local-guard",
        "endpoint_host": "127.0.0.1", "total_request_budget": 82,
        "settled_requests": 0, "reserved_requests": 2, "used_requests": 2,
        "tasks": {"regression:case:C-01": {
            "kind": "case", "ident": "C-01", "dataset_kind": "regression",
            "status": "in_progress", "reserved_calls": 2, "calls_used": 0,
            "first_failure": None, "row": None, "result": None,
        }},
        "first_failures": [], "run_files": [], "dataset_kinds": ["regression"],
        "guard_version": guard.GUARD_VERSION,
    }, ensure_ascii=False), encoding="utf-8")
    server = _ScriptedServer([{"content": PLAN_OK}, {"content": answer_ok()}])
    try:
        summary = _run(_mini(["R-01"]), server, tmp_path, request_budget=2, batch_file=batch)
        assert len(server.requests) == 0
        assert summary["status"] == "stopped_guard"
        state = json.loads(batch.read_text(encoding="utf-8"))
        assert state["tasks"]["regression:case:C-01"]["status"] == "unknown"
        assert state["used_requests"] == 2 and state["reserved_requests"] == 2
        assert state["settled_requests"] == 0
    finally:
        server.close()
    # 旧清单（缺少守卫字段）兼容保守停止，不释放历史预留
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({
        "batch_file": str(legacy), "authorized_model": "local-guard", "model": "local-guard",
        "endpoint_host": "127.0.0.1", "total_request_budget": 82,
        "settled_requests": 66, "reserved_requests": 2, "used_requests": 68,
        "tasks": {"reserve:case:RV-01": {
            "kind": "case", "ident": "RV-01", "dataset_kind": "reserve",
            "status": "in_progress", "reserved_calls": 2, "calls_used": 0,
            "first_failure": None, "row": None, "result": None,
        }},
        "first_failures": [], "run_files": [], "dataset_kinds": ["regression", "reserve"],
    }, ensure_ascii=False), encoding="utf-8")
    server2 = _ScriptedServer([{"content": PLAN_OK}, {"content": answer_ok()}])
    try:
        summary2 = _run(_mini(["R-01"]), server2, tmp_path, request_budget=2, batch_file=legacy)
        assert len(server2.requests) == 0
        assert summary2["status"] == "stopped_guard"
        assert summary2["guard_stop_reason"] == "legacy_manifest_requires_new_batch"
        state2 = json.loads(legacy.read_text(encoding="utf-8"))
        assert state2["used_requests"] == 68 and state2["reserved_requests"] == 2
        assert "reserve:case:RV-01" in state2["tasks"]
    finally:
        server2.close()


def test_double_launch_lock_and_conflict_stop_record(tmp_path):
    batch = tmp_path / "batch.json"
    state, _ = bench._load_batch_state(
        batch, authorized_model="local-guard", model="local-guard",
        endpoint_host="127.0.0.1", total_request_budget=82,
    )
    assert state is not None
    lock = bench.BatchRunLock(batch)
    assert lock.acquire() is True
    server = _ScriptedServer([{"content": PLAN_OK}, {"content": answer_ok()}])
    try:
        r1 = _run(_mini(["C-01"]), server, tmp_path, request_budget=2, batch_file=batch)
        assert len(server.requests) == 0
        assert r1.get("guard_stop_reason") == "guard_lock_busy"
    finally:
        lock.release()
    # 独立停止记录存在但清单未标记 -> 冲突保守停止
    batch2 = tmp_path / "batch2.json"
    bench._load_batch_state(
        batch2, authorized_model="local-guard", model="local-guard",
        endpoint_host="127.0.0.1", total_request_budget=82,
    )
    (tmp_path / "batch2.json.stop.json").write_text(json.dumps({
        "stopped": True, "stop_reason": "consecutive_transport_or_protocol_failures", "stop_seq": 23,
    }, ensure_ascii=False), encoding="utf-8")
    server2 = _ScriptedServer([{"content": PLAN_OK}, {"content": answer_ok()}])
    try:
        r2 = _run(_mini(["C-01"]), server2, tmp_path, request_budget=2, batch_file=batch2)
        assert len(server2.requests) == 0
        assert r2["status"] == "stopped_guard"
        state2 = json.loads(batch2.read_text(encoding="utf-8"))
        assert state2["guard_stopped"] is True
        assert any(c.get("kind") == "stop_record_without_manifest_stop" for c in state2.get("guard_conflicts") or [])
    finally:
        server2.close()


def test_baseline_to_control_consecutive_failure_blocks_control_answer(tmp_path):
    mini = _mini(["M-01"])
    mini["controls"] = {"with_memory_vs_without_memory": ["M-01"]}
    server = _ScriptedServer([
        {"content": PLAN_OK},                      # 基准规划成功
        {"status": 500, "text": "{}"},             # 基准回答失败 -> 连续 1
        {"status": 500, "text": "{}"},             # 对照规划失败 -> 连续 2 停止
        {"content": answer_ok()},                  # 对照回答必须被挡在发送前
    ])
    try:
        batch = tmp_path / "batch.json"
        summary = _run(
            mini, server, tmp_path, request_budget=4, batch_file=batch,
            include_controls=True,
        )
        assert len(server.requests) == 3, "基准与对照间连续第 2 次失败后不得发送对照回答"
        assert summary["status"] == "stopped_guard"
        assert summary["guard_consecutive_failures"] == 2
        assert summary["guard_stop_reason"] == "consecutive_transport_or_protocol_failures"
        assert summary["guard_stop_seq"] == 3
        ctrl = summary["controls"][0]
        ctrl_records = ctrl.get("control_call_records") or []
        assert any(rec.get("stage") == "answer" and rec.get("attempted") is False for rec in ctrl_records)
        state = json.loads(batch.read_text(encoding="utf-8"))
        assert state["guard_stopped"] is True and state["guard_stop_seq"] == 3
        assert len([e for e in state["guard_events"] if e.get("attempted")]) == 3
    finally:
        server.close()


def test_failure_success_failure_and_quality_events_do_not_trip_guard(tmp_path):
    # 失败 -> 成功 -> 失败：连续计数清零，不误触停止
    server = _ScriptedServer([
        {"status": 500, "text": "{}"}, {"content": answer_ok()},
        {"status": 500, "text": "{}"}, {"content": answer_ok()},
    ])
    try:
        summary = _run(_mini(["C-01", "R-01"]), server, tmp_path, request_budget=4)
        assert len(server.requests) == 4
        assert summary["status"] == "completed"
        assert summary["guard_stopped"] is False and summary["guard_consecutive_failures"] == 0
    finally:
        server.close()
    # 模型回答被引用核验移除：属于质量事件，不累加技术失败
    server_v = _ScriptedServer([
        {"content": PLAN_OK},
        {"content": answer_ok("第一轮作答时间不足45秒的样本排除。", selected=["E1"])},
    ])
    try:
        summary_v = _run(_mini(["C-01"]), server_v, tmp_path, request_budget=2)
        assert len(server_v.requests) == 2
        assert summary_v["status"] == "completed"
        assert summary_v["guard_consecutive_failures"] == 0
        row = summary_v["results"][0]
        assert any(rec.get("protocol_ok") is True for rec in row["call_records"])
    finally:
        server_v.close()
    # 正确拒答/合法空检索：协议成功，不清零也不累加失败
    refusal = json.dumps({
        "selected_ids": [], "used_memory_ids": [],
        "action": "现有材料未提供第一轮样本排除规则的依据。",
        "inference": "", "basis": "", "insufficient_evidence": True,
        "gaps": ["缺少第一轮样本排除规则依据"],
    }, ensure_ascii=False)
    server_r = _ScriptedServer([{"content": PLAN_OK}, {"content": refusal}])
    try:
        summary_r = _run(_mini(["C-01"]), server_r, tmp_path, request_budget=2)
        assert len(server_r.requests) == 2
        assert summary_r["status"] == "completed"
        assert summary_r["guard_consecutive_failures"] == 0
    finally:
        server_r.close()


def test_quality_classifier_c02_and_cross_domain_controls():
    # C-02 类通用场景：主问覆盖 + 附加边界说明 -> answered，不是 wrong_refusal
    q = "第一轮和第二轮的样本排除标准分别是什么？"
    ev = "第一轮作答时间不足30秒的样本排除；第二轮作答时间不足45秒的样本排除。"
    c02 = guard.classify_answer_quality(
        q,
        "第一轮不足30秒，第二轮不足45秒。目前没有提供其他排除条件，所以只能确认两项差异。",
        evidence_text=ev,
    )
    assert c02["outcome"] == "answered"
    assert c02["main_question_coverage"] == "full"
    assert c02["attached_limitations"]
    # 跨领域 1：双方案成本均给出但未提供运输费 -> 主问覆盖，附加限制
    c1 = guard.classify_answer_quality(
        "方案甲和方案乙的成本分别是多少？",
        "方案甲成本12万元，方案乙成本8万元；目前未提供运输费信息。",
        evidence_text="方案甲成本12万元；方案乙成本8万元。",
    )
    assert c1["outcome"] == "answered" and c1["attached_limitations"]
    # 跨领域 2：只给一方 -> 部分回答
    c2 = guard.classify_answer_quality(
        "方案甲和方案乙的成本分别是多少？", "方案甲成本12万元。",
        evidence_text="方案甲成本12万元；方案乙成本8万元。",
    )
    assert c2["outcome"] == "partial_answer"
    # 跨领域 3：目标条件真的缺失 -> 正确缺口；证据存在仍拒答 -> 错误拒答
    c3 = guard.classify_answer_quality(
        "方案甲和方案乙的保修期分别是多少？", "现有材料未提供两方案的保修期依据。",
        evidence_text="方案甲成本12万元；方案乙成本8万元。",
    )
    assert c3["outcome"] == "correct_gap_report"
    c3b = guard.classify_answer_quality(
        "方案甲和方案乙的保修期分别是多少？", "现有材料未提供两方案保修期依据。",
        evidence_text="方案甲保修期2年；方案乙保修期3年。", task_kind="evidence_lookup",
    )
    assert c3b["outcome"] == "wrong_refusal"
    # 跨领域 4：只复述问题
    c4 = guard.classify_answer_quality(
        "第一轮和第二轮的样本排除标准分别是什么？",
        "第一轮和第二轮的样本排除标准分别是什么？", evidence_text=ev,
    )
    assert c4["outcome"] == "unanswered_main_question"
    # 跨领域 5：轮次与数字互换 -> 实质错误，不被部分回答遮盖
    c5 = guard.classify_answer_quality(
        "第一轮和第二轮的样本排除标准分别是什么？", "第一轮45秒，第二轮30秒。",
        evidence_text=ev,
    )
    assert c5["outcome"] == "incorrect_answer" and c5["binding_mismatch"]
    # 有实质错误且只给一方 -> 仍 incorrect_answer
    c5b = guard.classify_answer_quality(
        "第一轮和第二轮的样本排除标准分别是什么？", "第一轮45秒。",
        evidence_text=ev,
    )
    assert c5b["outcome"] == "incorrect_answer"
    # 自动无法确定 -> 待复核
    c6 = guard.classify_answer_quality("请分析一下这个方案。", "方案整体不错。", evidence_text="")
    assert c6["outcome"] == "needs_review" and c6["needs_review"] is True


def test_verification_summary_and_memory_breakdown():
    action = guard.summarize_verification_result({
        "removed_any": True, "fallback_reason": None, "action": "保留正文",
        "issues": [{"field": "action", "kind": "unsupported_claim", "detail": "不应保存"},
                   {"field": "inference", "kind": "number_or_unit", "detail": "也不应保存"}],
    })
    action_blob = json.dumps(action, ensure_ascii=False)
    assert action["categories"][0] == "action_removed"
    assert "detail" not in action and "不应保存" not in action_blob and "也不应保存" not in action_blob
    basis = guard.summarize_verification_result({
        "removed_any": True, "feedback": "", "fallback_reason": None, "action": "正文",
        "issues": [{"field": "inference", "kind": "unsupported_claim"}],
    })
    assert basis["categories"] == ["basis_only_removed"]
    suggestion = guard.summarize_verification_result({
        "removed_any": True, "fallback_reason": None, "action": "正文",
        "issues": [{"field": "suggestion", "kind": "unsupported_claim"}],
    })
    assert "suggestion_removed" in suggestion["categories"]
    fallback = guard.summarize_verification_result({
        "removed_any": True, "fallback_reason": "模型结论与引用原文不一致",
        "action": "", "issues": [{"field": "action", "kind": "unsupported_claim"}],
    })
    assert fallback["categories"] == ["full_fallback"] and fallback["fully_fallback"] is True
    assert guard.summarize_verification_result(None)["verification_detail_status"] == "unknown"
    # 记忆分列
    m1 = guard.summarize_memory_usage({
        "mode": "assisted", "transport_success": 2, "memory_cards": [{"id": "M1", "used": False}],
        "memory_sent_to_model": True, "used_memory_ids": [], "memory_fixture_present": ["偏好"],
    })
    assert m1["memory_injected"] is True and m1["model_declared_any"] is False and m1["local_adopted_any"] is False
    m5 = guard.summarize_memory_usage({
        "mode": "assisted", "transport_success": 2, "memory_cards": [{"id": "M1", "used": True}],
        "memory_sent_to_model": True, "used_memory_ids": ["pamem_1"], "memory_fixture_present": ["决定"],
    })
    assert m5["model_declared_used"] == ["pamem_1"] and m5["local_adopted"] == []
    k02 = guard.summarize_memory_usage({
        "mode": "local", "transport_success": 0, "memory_cards": [{"id": "M1", "used": True}],
        "memory_sent_to_model": True, "used_memory_ids": ["pamem_1", "pamem_2"],
    })
    assert k02["model_declared_used"] == [] and k02["local_adopted"] == ["pamem_1", "pamem_2"]


@pytest.mark.slow_eval
def test_cli_guard_stop_exit_code_and_partial_output(monkeypatch, tmp_path, capsys):
    mini = _mini(["C-01", "R-01"])
    monkeypatch.setattr(bench, "load_dataset", lambda path: mini)
    monkeypatch.setenv("SHIYUAN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test")
    monkeypatch.setenv("SHIYUAN_LIVE_API_KEY", "sk-cli-guard-dummy")
    server = _ScriptedServer([
        {"content": PLAN_OK}, {"status": 500, "text": "{}"},
        {"content": json.dumps({"queries": "bad"})}, {"content": answer_ok()},
    ])
    try:
        monkeypatch.setenv("SHIYUAN_LIVE_BASE_URL", server.base_url)
        monkeypatch.setenv("SHIYUAN_LIVE_MODEL", "local-guard")
        out = tmp_path / "cli_guard.json"
        batch = tmp_path / "cli_batch.json"
        rc = bench.main([
            "--execute-live-product-path", "--authorized-model", "local-guard",
            "--request-budget", "4", "--batch-total-budget", "82",
            "--batch-file", str(batch), "--output", str(out),
        ])
        assert rc == bench.GUARD_STOP_EXIT_CODE
        printed = json.loads(capsys.readouterr().out)
        assert printed["status"] == "stopped_guard" and printed["guard_stopped"] is True
        assert out.exists()
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert payload["status"] == "stopped_guard" and len(payload["results"]) == 2
        assert "sk-cli-guard-dummy" not in out.read_text(encoding="utf-8")
        assert (tmp_path / "cli_batch.json.stop.json").exists()
    finally:
        server.close()
    # 已停止批次再次启动 CLI 直接非零退出，零请求
    server2 = _ScriptedServer([{"content": PLAN_OK}, {"content": answer_ok()}])
    try:
        monkeypatch.setenv("SHIYUAN_LIVE_BASE_URL", server2.base_url)
        rc2 = bench.main([
            "--execute-live-product-path", "--authorized-model", "local-guard",
            "--request-budget", "4", "--batch-total-budget", "82",
            "--batch-file", str(batch), "--output", str(tmp_path / "cli_guard2.json"),
        ])
        assert rc2 == bench.GUARD_STOP_EXIT_CODE
        assert len(server2.requests) == 0
    finally:
        server2.close()
