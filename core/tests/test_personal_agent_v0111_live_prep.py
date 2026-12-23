"""v0.11.1 实测准备：回退计数勘误、真实产品路径入口与零外发演练（仅本机假端点）。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

from benchmarks import personal_agent_v0111_eval as bench
from benchmarks import personal_agent_v0111_guard as guardlib


def _mini_dataset(case_ids: list[str]) -> dict:
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    by_id = {c["id"]: c for c in data["cases"]}
    return {
        "version": data.get("version"),
        "visible_library": data["visible_library"],
        "cases": [by_id[cid] for cid in case_ids],
        "controls": {},
    }


class _FakeOpenAI:
    """本机假 OpenAI 兼容端点，仅绑定 127.0.0.1 随机端口；记录收到的请求体。"""

    def __init__(self, mode: str = "ok"):
        self.mode = mode
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    payload = {}
                outer.requests.append(payload)
                if outer.mode == "error":
                    body = json.dumps({"error": "simulated upstream failure"}).encode("utf-8")
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if outer.mode == "non_json":
                    body = json.dumps({"choices": [{"message": {"content": "这不是 JSON"}}]}, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                messages = payload.get("messages") or []
                system = str((messages[0] or {}).get("content") or "") if messages else ""
                user = str((messages[-1] or {}).get("content") or "") if messages else ""
                if "短查询词" in system:
                    content = json.dumps({"queries": []}, ensure_ascii=False)
                else:
                    evs = re.findall(r"\[(E\d+)\][^\n]*\n([^\n]+)", user)
                    first = next((eid for eid, snip in evs if "第一轮" in snip), "")
                    action = f"第一轮作答时间不足30秒的样本排除[{first}]。" if first else "当前资料未提供相关依据。"
                    content = json.dumps({
                        "selected_ids": [first] if first else [],
                        "used_memory_ids": [],
                        "action": action,
                        "inference": "",
                        "basis": "",
                        "insufficient_evidence": not bool(first),
                        "gaps": [] if first else ["当前资料未提供相关依据"],
                    }, ensure_ascii=False)
                body = json.dumps({"choices": [{"message": {"content": content}}]}, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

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


def test_fallback_errata_old_json_read_only_breakdown():
    src = Path(bench.ROOT) / "docs" / "benchmarks" / "personal_agent_v0111_relevance_eval_product_path.json"
    assert src.exists()
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    errata = bench.recompute_fallback_errata(src, dataset_path=bench.DEFAULT_DATASET)
    after = hashlib.sha256(src.read_bytes()).hexdigest()
    assert before == after, "历史 JSON 必须保持只读"
    assert errata["rounds"] == 24
    assert errata["source_verification_downgrades"] == 0
    assert errata["corrected_verification_downgrades"] == 5
    assert errata["fallback_breakdown"]["question_mismatch"] == 4
    assert errata["fallback_breakdown"]["comparison_incomplete"] == 1
    assert errata["fallback_breakdown"]["unknown"] == 0
    assert {r["id"] for r in errata["affected_rows"]} == {"M-04", "K-06", "C-02", "R-03", "R-04"}
    by_id = {r["id"]: r for r in errata["affected_rows"]}
    assert by_id["C-02"]["fallback_category"] == "comparison_incomplete"
    assert by_id["K-06"]["fallback_category"] == "question_mismatch"
    assert by_id["K-06"]["original_outcome"] == "correct_gap_report"
    assert "回退本地" in "\n".join(by_id["K-06"]["gaps"])


def test_fallback_classification_and_execution_paths_structured():
    def fields(**kwargs):
        base = dict(
            answer_stage_requests=1, model_requests=2, mode="local",
            blocks=[], gaps=[], answer_text="", outcome="answered",
        )
        base.update(kwargs)
        return bench._execution_path_fields(**base)

    partial = fields(blocks=[{"kind": "notice", "label": "部分回答", "content": "缺少第一轮"}], outcome="partial_answer")
    assert partial["fallback_from_answer_request"] is True
    assert partial["fallback_category"] == "comparison_incomplete"
    mismatch = fields(blocks=[{"kind": "notice", "label": "未找到所问依据", "content": "预算金额未提供"}])
    assert mismatch["fallback_category"] == "question_mismatch"
    source = fields(gaps=["模型结论与引用原文不一致，已拦截并回退本地查证结果。"])
    assert source["fallback_category"] == "source_verification"
    memory = fields(gaps=["生成期间相关记忆已更新或删除，已自动放弃旧回答"])
    assert memory["fallback_category"] == "memory_changed"
    transport = fields(gaps=["模型响应超时，已降级为本地整理结果。"])
    assert transport["fallback_category"] == "transport_or_model_failure"
    unknown = fields(gaps=["某种未分类原因"], blocks=[])
    assert unknown["fallback_category"] == "unknown"
    delivered = fields(mode="assisted", answer_text="第一轮不足30秒")
    assert delivered["fallback_from_answer_request"] is False
    assert delivered["fallback_category"] is None
    assert delivered["execution_path"] == "answer_requested_then_delivered"
    planning_only = fields(answer_stage_requests=0, model_requests=1)
    assert planning_only["execution_path"] == "planning_only_then_local"
    assert planning_only["fallback_from_answer_request"] is False
    pure_local = fields(answer_stage_requests=0, model_requests=0, gaps=["未启用外部或本地推理模型"])
    assert pure_local["execution_path"] == "auth_or_model_blocked"
    plain_local = fields(answer_stage_requests=0, model_requests=0, gaps=["其他本地说明"])
    assert plain_local["execution_path"] == "pure_local"


def test_product_path_new_fallback_and_cost_manual_fields():
    mini = _mini_dataset(["K-06", "C-02"])
    summary = bench.run_product_path(mini, output=None, include_controls=False)
    assert summary["verification_downgrades"] == 2
    assert summary["answer_stage_requested_then_local"] == 2
    assert summary["fallback_breakdown"]["question_mismatch"] == 1
    assert summary["fallback_breakdown"]["comparison_incomplete"] == 1
    assert summary["execution_paths"]["answer_requested_then_local_fallback"] == 2
    rows = {r["id"]: r for r in summary["results"]}
    for row in rows.values():
        assert row["fallback_from_answer_request"] is True
        assert row["fallback_category"] in {"question_mismatch", "comparison_incomplete"}
        assert row["verification_downgraded"] is True
        assert row["candidate_evidence"] == sorted(row["citation_names"])
        assert isinstance(row["call_records"], list) and row["call_records"]
        for rec in row["call_records"]:
            assert rec["stage"] in {"planning", "answer"}
            assert isinstance(rec["latency_ms"], (int, float))
            assert rec["cost_available"] is False and rec["cost_amount"] is None
        assert row["cost_availability"]["available"] is False
        assert row["cost_availability"]["amount"] is None
        assert row["manual_judgment"]["answer_correct"] == "待人工判定"
        assert row["manual_judgment"]["decidable"] is None
        assert row["manual_judgment"]["extra_discovery_useful"] == "待人工判定"


def test_live_dry_run_zero_transport_and_plan(monkeypatch, capsys):
    monkeypatch.setenv("SHIYUAN_LIVE_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("SHIYUAN_LIVE_MODEL", "local-live-model")
    monkeypatch.setenv("SHIYUAN_LIVE_API_KEY", "sk-live-secret-never-print")
    with patch("requests.post") as spy:
        rc = bench.main([
            "--execute-live-product-path", "--dry-run", "--authorized-model", "local-live-model",
        ])
    assert rc == 0 and spy.call_count == 0
    out = capsys.readouterr().out
    plan = json.loads(out)
    assert plan["mode"] == "live_product_path_dry_run"
    assert plan["cases"] == 24
    assert plan["controls"]["total"] == 9
    assert plan["rounds"] == 33
    assert plan["request_cap"] == 66
    assert plan["endpoint_host"] == "127.0.0.1"
    assert plan["model"] == "local-live-model"
    assert plan["authorized_model_matched"] is True
    assert plan["zero_transport"] is True and plan["transport_attempts"] == 0
    assert "sk-live-secret-never-print" not in out
    assert "api_key" not in out


def test_live_invalid_config_blocks_zero_transport(monkeypatch, capsys):
    monkeypatch.setenv(
        "SHIYUAN_DATABASE_URL",
        os.environ.get("SHIYUAN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test"),
    )
    base_env = {
        "SHIYUAN_LIVE_BASE_URL": "http://127.0.0.1:9/v1",
        "SHIYUAN_LIVE_MODEL": "model-B",
        "SHIYUAN_LIVE_API_KEY": "sk-invalid-check",
    }
    for k, v in base_env.items():
        monkeypatch.setenv(k, v)
    with patch("requests.post") as spy:
        # 1) 授权名称与配置模型不一致
        rc = bench.main(["--execute-live-product-path", "--authorized-model", "model-A"])
        assert rc != 0 and spy.call_count == 0
        first = json.loads(capsys.readouterr().out)
        assert first["status"] == "blocked" and "不一致" in first["status_reason"]
        # 2) 未授权（缺少 --authorized-model）
        rc = bench.main(["--execute-live-product-path"])
        assert rc != 0 and spy.call_count == 0
        second = json.loads(capsys.readouterr().out)
        assert second["status"] == "blocked" and "授权" in second["status_reason"]
        # 3) 缺少隔离库
        monkeypatch.delenv("SHIYUAN_DATABASE_URL", raising=False)
        rc = bench.main(["--execute-live-product-path", "--authorized-model", "model-B"])
        assert rc != 0 and spy.call_count == 0
        third = json.loads(capsys.readouterr().out)
        assert third["status"] == "blocked" and "隔离测试库" in third["status_reason"]
        # 4) 额度不足
        monkeypatch.setenv(
        "SHIYUAN_DATABASE_URL",
        os.environ.get("SHIYUAN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test"),
    )
        monkeypatch.setenv("SHIYUAN_LIVE_REQUEST_BUDGET", "1")
        rc = bench.main(["--execute-live-product-path", "--authorized-model", "model-B"])
        assert rc != 0 and spy.call_count == 0
        fourth = json.loads(capsys.readouterr().out)
        assert fourth["status"] == "blocked" and "额度不足" in fourth["status_reason"]
    # 5) 实际入口同样校验；含凭据的端点 URL 拒绝
    blocked = bench.run_live_product_path(
        _mini_dataset(["C-01"]), authorized_model="model-A",
        base_url="http://user:pass@127.0.0.1:9/v1", model="model-B", api_key="dummy",
        include_controls=False,
    )
    assert blocked["status"] == "blocked" and blocked["transport_attempts"] == 0


def test_live_cli_dual_flags_and_dry_run_flag_guarded(monkeypatch, capsys):
    with patch("requests.post") as spy:
        for argv in (
            ["--execute-live-product-path", "--execute-product-path"],
            ["--execute-live-product-path", "--execute-real-model"],
            ["--execute-product-path", "--execute-real-model"],
            ["--dry-run"],
        ):
            with pytest.raises(SystemExit) as exc:
                bench.main(argv)
            assert exc.value.code != 0
        assert spy.call_count == 0
    err = capsys.readouterr().err
    assert "不能同时使用" in err
    with pytest.raises(SystemExit):
        bench.main(["--help"])
    help_out = capsys.readouterr().out
    assert "--execute-live-product-path" in help_out and "--dry-run" in help_out


def test_live_product_path_valid_via_local_fake_http_endpoint(monkeypatch, tmp_path):
    fake = _FakeOpenAI("ok")
    mini = _mini_dataset(["C-01"])
    secret = "sk-live-dummy-secret-value"
    try:
        out = tmp_path / "live_result.json"
        summary = bench.run_live_product_path(
            mini,
            authorized_model="local-live",
            base_url=fake.base_url,
            model="local-live",
            api_key=secret,
            output=out,
            include_controls=False,
            request_budget=2,
        )
        assert summary["mode"] == "live_product_path"
        assert summary["status"] == "completed"
        assert summary["authorized_model"] == "local-live"
        assert summary["model"] == "local-live"
        assert summary["endpoint_host"] == "127.0.0.1"
        assert summary["request_cap"] == 2 and summary["request_budget"] == 2
        assert summary["used_requests"] >= 1
        assert summary["real_model"]["status"].startswith("已执行")
        assert summary["output_file"] == str(out).replace("\\", "/")
        assert out.exists()
        row = summary["results"][0]
        assert row["id"] == "C-01"
        assert row["execution_path"] == "answer_requested_then_delivered"
        assert row["fallback_from_answer_request"] is False
        assert row["mode"] == "assisted"
        assert row["outcome"] == "answered"
        assert row["candidate_evidence"] and row["blocks"]
        assert row["cost_availability"]["available"] is False
        assert row["manual_judgment"]["answer_correct"] == "待人工判定"
        assert any(rec["stage"] == "answer" and rec["transport_ok"] for rec in row["call_records"])
        for rec in row["call_records"]:
            assert isinstance(rec["latency_ms"], (int, float))
            assert rec["cost_available"] is False and rec["cost_amount"] is None
        assert secret not in json.dumps(summary, ensure_ascii=False)
        saved_text = out.read_text(encoding="utf-8")
        assert secret not in saved_text
        # 请求来自生产封装，不携带评判字段或预拼全库内容
        assert fake.requests, "授权后应经生产链路发出模型请求"
        bodies = json.dumps(fake.requests, ensure_ascii=False)
        for forbidden in ("expected_evidence", "forbidden_conclusions", "judge_condition", "held_out", "内部评测提示"):
            assert forbidden not in bodies
        user_texts = "\n".join(
            str((r.get("messages") or [{}])[-1].get("content") or "") for r in fake.requests
        )
        assert "租赁" not in user_texts or "租约到期前30天" not in user_texts
        assert "工作站报价金额4万元" not in user_texts
        assert "办公用品清单" not in user_texts
        # 首次结果保存，重跑另列而不覆盖
        first_bytes = out.read_bytes()
        summary2 = bench.run_live_product_path(
            mini,
            authorized_model="local-live",
            base_url=fake.base_url,
            model="local-live",
            api_key=secret,
            output=out,
            include_controls=False,
            request_budget=2,
        )
        assert out.read_bytes() == first_bytes
        assert summary2["output_file"] != summary["output_file"]
        rerun_path = Path(summary2["output_file"])
        assert rerun_path.exists() and rerun_path != out
    finally:
        fake.close()


def test_live_config_group_strict_reading_and_partial_conflict(monkeypatch, capsys):
    for name in (
        "SHIYUAN_LIVE_BASE_URL", "SHIYUAN_LIVE_MODEL", "SHIYUAN_LIVE_API_KEY",
        "SHIYUAN_EVAL_BASE_URL", "SHIYUAN_EVAL_MODEL", "SHIYUAN_EVAL_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    # 整组 EVAL：允许兼容
    monkeypatch.setenv("SHIYUAN_EVAL_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("SHIYUAN_EVAL_MODEL", "model-eval")
    monkeypatch.setenv("SHIYUAN_EVAL_API_KEY", "key-eval")
    cfg = bench._resolve_live_env_config()
    assert cfg["config_group"] == "EVAL" and cfg["config_complete"] is True
    # 整组 LIVE 与 EVAL 同时存在：只选整组 LIVE，不混搭
    monkeypatch.setenv("SHIYUAN_LIVE_BASE_URL", "http://127.0.0.1:10/v1")
    monkeypatch.setenv("SHIYUAN_LIVE_MODEL", "model-live")
    monkeypatch.setenv("SHIYUAN_LIVE_API_KEY", "key-live")
    cfg = bench._resolve_live_env_config()
    assert cfg["config_group"] == "LIVE" and cfg["config_complete"] is True
    assert cfg["base_url"] == "http://127.0.0.1:10/v1" and cfg["api_key"] == "key-live"
    # 任一 LIVE 字段出现但不全：即使 EVAL 完整也阻断，不混用 EVAL 密钥
    monkeypatch.delenv("SHIYUAN_LIVE_API_KEY", raising=False)
    cfg = bench._resolve_live_env_config()
    assert cfg["config_group"] == "LIVE" and cfg["config_complete"] is False
    assert "SHIYUAN_LIVE_API_KEY" in str(cfg["config_error"])
    monkeypatch.setenv(
        "SHIYUAN_DATABASE_URL",
        os.environ.get("SHIYUAN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test"),
    )
    with patch("requests.post") as spy:
        rc = bench.main(["--execute-live-product-path", "--authorized-model", "model-live"])
        assert rc != 0 and spy.call_count == 0
    out = capsys.readouterr().out
    blocked = json.loads(out)
    assert blocked["status"] == "blocked" and "不完整" in blocked["status_reason"]
    assert "key-eval" not in out and "key-live" not in out


@pytest.mark.slow_eval
def test_live_endpoint_policy_strict_and_zero_send(monkeypatch, capsys):
    good = bench._live_endpoint_policy("https://ark.cn-beijing.volces.com/api/v3", "deepseek-v4-1-flash-261214")
    assert good["valid"] is True and good["approved_endpoint"] is True and good["approved_model"] is True
    assert good["is_local_test"] is False
    local = bench._live_endpoint_policy("http://127.0.0.1:8740/v1", "local-live-mock")
    assert local["valid"] is True and local["is_local_test"] is True
    for url, model in (
        ("http://ark.cn-beijing.volces.com/api/v3", "deepseek-v4-1-flash-261214"),
        ("https://ark.cn-beijing.volces.com/api/v3?x=1", "deepseek-v4-1-flash-261214"),
        ("https://ark.cn-beijing.volces.com/api/v3#frag", "deepseek-v4-1-flash-261214"),
        ("https://user:pass@ark.cn-beijing.volces.com/api/v3", "deepseek-v4-1-flash-261214"),
        ("https://other.example.com/api/v3", "deepseek-v4-1-flash-261214"),
        ("https://ark.cn-beijing.volces.com/api/v3", "other-model"),
    ):
        policy = bench._live_endpoint_policy(url, model)
        assert policy["valid"] is False, (url, model, policy)
    monkeypatch.setenv("SHIYUAN_LIVE_BASE_URL", "https://other.example.com/api/v3")
    monkeypatch.setenv("SHIYUAN_LIVE_MODEL", "deepseek-v4-1-flash-261214")
    monkeypatch.setenv("SHIYUAN_LIVE_API_KEY", "sk-policy-check")
    monkeypatch.setenv(
        "SHIYUAN_DATABASE_URL",
        os.environ.get("SHIYUAN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test"),
    )
    with patch("requests.post") as spy:
        rc = bench.main([
            "--execute-live-product-path", "--authorized-model", "deepseek-v4-1-flash-261214",
        ])
        assert rc != 0 and spy.call_count == 0
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["status"] == "blocked" and "端点" in blocked["status_reason"]


def test_reserve_dataset_validation_and_subset_selection(tmp_path, monkeypatch, capsys):
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    subset = bench.select_dataset_cases(data, ["C-01", "K-05"])
    assert [c["id"] for c in subset["cases"]] == ["C-01", "K-05"]
    assert len(data["cases"]) == 24
    with pytest.raises(SystemExit):
        bench.select_dataset_cases(data, ["NOT-THERE"])
    reserve = bench.load_reserve_dataset(bench.DEFAULT_RESERVE_DATASET)
    assert reserve["dataset_kind"] == "reserve" and len(reserve["cases"]) == 8
    # 保留集缺必要输入应列明并停止阶段 C，不补齐
    bad = {"version": "reserve", "visible_library": reserve["visible_library"], "reserve_cases": [{"id": "X-1", "question": "q"}]}
    bad_path = tmp_path / "bad_reserve.json"
    bad_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        bench.load_reserve_dataset(bad_path)
    msg = str(exc.value)
    assert "保留题数应为 8" in msg and "缺少字段" in msg


def test_live_phase_dry_run_plans_no_overlap_and_caps(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("SHIYUAN_LIVE_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
    monkeypatch.setenv("SHIYUAN_LIVE_MODEL", "deepseek-v4-1-flash-261214")
    monkeypatch.setenv("SHIYUAN_LIVE_API_KEY", "dummy-phase-check")
    expected = {
        "A": ("regression", 5, 0, 5, 10, False),
        "B": ("regression", 19, 9, 28, 56, False),
        "C": ("reserve", 8, 0, 8, 16, True),
    }
    plans = {}
    with patch("requests.post") as spy:
        for phase, exp in expected.items():
            rc = bench.main([
                "--execute-live-product-path", "--dry-run", "--live-phase", phase,
                "--authorized-model", "deepseek-v4-1-flash-261214",
            ])
            assert rc == 0
            plan = json.loads(capsys.readouterr().out)
            plans[phase] = plan
            assert (plan["dataset_kind"], plan["cases"], plan["controls"]["total"], plan["rounds"], plan["request_cap"], plan["reserve_cases_included"]) == exp
            assert plan["endpoint_allowed"] is True and plan["zero_transport"] is True
        assert spy.call_count == 0
    full = bench.load_dataset(bench.DEFAULT_DATASET)
    all_ids = [str(c["id"]) for c in full["cases"]]
    a_ids = list(bench.PHASE_A_CASE_IDS)
    b_ids = [cid for cid in all_ids if cid not in set(a_ids)]
    assert len(a_ids) == 5 and len(b_ids) == 19
    assert not (set(a_ids) & set(b_ids))
    assert set(a_ids) | set(b_ids) == set(all_ids)
    assert len(bench.load_reserve_dataset(bench.DEFAULT_RESERVE_DATASET)["cases"]) == 8


def test_live_batch_restart_control_baseline_and_budget(monkeypatch, tmp_path):
    fake = _FakeOpenAI("ok")
    try:
        data = _mini_dataset(["K-05"])
        data["controls"] = {
            "association_removal_controls": [
                {"case_id": "K-05", "remove_documents": ["方法笔记.md"]},
            ],
        }
        batch_file = tmp_path / "batch_state.json"
        secret = "sk-batch-dummy"
        # 第一次只跑基准题（不跑对照）
        s1 = bench.run_live_product_path(
            data, authorized_model="local-live", base_url=fake.base_url,
            model="local-live", api_key=secret, output=tmp_path / "run1.json",
            include_controls=False, request_budget=2,
            batch_file=batch_file, batch_total_budget=8,
        )
        assert s1["status"] == "completed"
        assert len(s1["results"]) == 1 and not s1["controls"]
        first_used = s1["batch"]["used_requests"]
        assert first_used == s1["results"][0]["attempted_requests"]
        assert first_used <= 2
        state1 = json.loads(batch_file.read_text(encoding="utf-8"))
        assert state1["tasks"]["regression:case:K-05"]["status"] == "completed"
        calls_after_baseline = len(fake.requests)
        # 第二次：基准题已完成应跳过，只执行对照；对照从批次清单读取基准结果
        s2 = bench.run_live_product_path(
            data, authorized_model="local-live", base_url=fake.base_url,
            model="local-live", api_key=secret, output=tmp_path / "run2.json",
            include_controls=True, request_budget=4,
            batch_file=batch_file, batch_total_budget=8,
        )
        assert s2["status"] == "completed"
        assert s2["results"] == []
        assert len(s2["controls"]) == 1
        ctrl = s2["controls"][0]
        assert ctrl["case_id"] == "K-05" and ctrl["control"] == "without_related_material"
        assert ctrl["baseline_citation_names"]
        assert ctrl["control_call_records"]
        assert len(fake.requests) > calls_after_baseline
        state2 = json.loads(batch_file.read_text(encoding="utf-8"))
        assert "regression:control:without_related_material:K-05" in state2["tasks"]
        assert state2["used_requests"] == first_used + s2["control_summary"]["call_attempts"]
        skipped_keys = {x["key"] for x in s2["batch"]["skipped_tasks"]}
        assert "regression:case:K-05" in skipped_keys
        calls_after_control = len(fake.requests)
        # 第三次重跑：基准与对照均已有记录，零新请求，总占用不清零
        s3 = bench.run_live_product_path(
            data, authorized_model="local-live", base_url=fake.base_url,
            model="local-live", api_key=secret, output=tmp_path / "run3.json",
            include_controls=True, request_budget=4,
            batch_file=batch_file, batch_total_budget=8,
        )
        assert len(fake.requests) == calls_after_control
        assert s3["results"] == [] and s3["controls"] == []
        assert s3["batch"]["used_requests"] == state2["used_requests"]
        assert len(s3["batch"]["skipped_tasks"]) >= 2
        assert Path(s3["output_file"]).exists()
    finally:
        fake.close()


def test_live_batch_unknown_inprogress_counts_occupied_and_budget_block(monkeypatch, tmp_path):
    fake = _FakeOpenAI("ok")
    try:
        # 模拟上次运行中断：任务处于 in_progress，已预留 2 次，按已占用计且不自动重发
        batch_file = tmp_path / "inprogress_batch.json"
        batch_file.write_text(json.dumps({
            "batch_file": str(batch_file),
            "authorized_model": "local-live",
            "model": "local-live",
            "endpoint_host": "127.0.0.1",
            "total_request_budget": 4,
            "settled_requests": 0,
            "reserved_requests": 2,
            "used_requests": 2,
            "tasks": {
                "regression:case:C-01": {
                    "kind": "case", "ident": "C-01", "dataset_kind": "regression",
                    "status": "in_progress", "reserved_calls": 2, "calls_used": 0,
                    "first_failure": None, "row": None, "result": None,
                },
            },
            "first_failures": [],
            "run_files": [],
            "dataset_kinds": ["regression"],
            "guard_version": guardlib.GUARD_VERSION,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        mini = _mini_dataset(["C-01"])
        summary = bench.run_live_product_path(
            mini, authorized_model="local-live", base_url=fake.base_url,
            model="local-live", api_key="sk-unknown-check", output=tmp_path / "resume.json",
            include_controls=False, request_budget=2,
            batch_file=batch_file, batch_total_budget=4,
        )
        # 新守卫下 in_progress 预留按未知占用保守停止：零发送、不释放、不自动重发
        assert summary["status"] == "stopped_guard"
        assert summary["guard_stop_reason"] == "unknown_in_progress_reservation"
        assert summary["results"] == [] and not fake.requests
        assert summary["batch"]["used_requests"] == 2
        assert summary["batch"]["reserved_requests"] == 2
        assert summary["batch"]["skipped_tasks"] == []
        state = json.loads(batch_file.read_text(encoding="utf-8"))
        assert state["tasks"]["regression:case:C-01"]["status"] == "unknown"
        assert state["used_requests"] == 2 and state["reserved_requests"] == 2
        # 批次总额度不足：2 题最多需 4 次，总额度 2 时整次阻止、零发送
        budget_file = tmp_path / "budget_batch.json"
        two = _mini_dataset(["C-01", "R-01"])
        with patch("requests.post") as spy:
            blocked = bench.run_live_product_path(
                two, authorized_model="local-live", base_url=fake.base_url,
                model="local-live", api_key="sk-budget-check", output=tmp_path / "blocked.json",
                include_controls=False, request_budget=4,
                batch_file=budget_file, batch_total_budget=2,
            )
        assert blocked["status"] == "blocked" and "总额度不足" in blocked["status_reason"]
        assert blocked["transport_attempts"] == 0 and spy.call_count == 0
        assert not fake.requests
    finally:
        fake.close()


def test_live_parseable_stats_not_replaced_by_transport_success_and_unsent(monkeypatch, tmp_path):
    fake = _FakeOpenAI("non_json")
    try:
        mini = _mini_dataset(["C-01"])
        summary = bench.run_live_product_path(
            mini, authorized_model="local-live", base_url=fake.base_url,
            model="local-live", api_key="sk-nonjson-check", output=tmp_path / "nonjson.json",
            include_controls=False, request_budget=2,
        )
        # 连续两次内容不可解析会触发守卫停止，但统计口径仍不得被传输成功替代
        assert summary["status"] == "stopped_guard" and summary["partial_results"] is True
        assert summary["guard_stop_reason"] == "consecutive_transport_or_protocol_failures"
        assert summary["call_attempts"] == 2
        assert summary["transport_success"] == summary["call_attempts"]
        assert summary["parseable_outputs"] == 0
        assert summary["parseable_outputs"] != summary["transport_success"]
        row = summary["results"][0]
        assert row["mode"] == "local"
        assert row["parseable_outputs"] == 0
        assert row["call_records"] and all(rec["parseable"] is False for rec in row["call_records"] if rec["transport_ok"])
        assert row["fallback_category"] == "transport_or_model_failure"
        assert "模型" in json.dumps(row, ensure_ascii=False)
    finally:
        fake.close()


def test_live_batch_preserves_first_failure_and_does_not_auto_retry(tmp_path):
    mini = _mini_dataset(["C-01"])
    batch_file = tmp_path / "failed_batch.json"
    err_fake = _FakeOpenAI("error")
    try:
        s1 = bench.run_live_product_path(
            mini, authorized_model="local-live", base_url=err_fake.base_url,
            model="local-live", api_key="sk-fail-check", output=tmp_path / "fail_run1.json",
            include_controls=False, request_budget=2,
            batch_file=batch_file, batch_total_budget=4,
        )
        row = s1["results"][0]
        assert row["first_failure"]
        state1 = json.loads(batch_file.read_text(encoding="utf-8"))
        assert state1["first_failures"] == [row["first_failure"]]
        used1 = state1["used_requests"]
    finally:
        err_fake.close()
    ok_fake = _FakeOpenAI("ok")
    try:
        s2 = bench.run_live_product_path(
            mini, authorized_model="local-live", base_url=ok_fake.base_url,
            model="local-live", api_key="sk-fail-check", output=tmp_path / "fail_run2.json",
            include_controls=False, request_budget=2,
            batch_file=batch_file, batch_total_budget=4,
        )
        assert s2["results"] == [] and not ok_fake.requests
        assert s2["batch"]["used_requests"] == used1
        assert s2["batch"]["first_failures"] == [row["first_failure"]]
        # 首轮连续两次失败后批次已持久化停止；再次启动零请求、不自动重试、不清零记录
        assert s2["status"] == "stopped_guard" and s2["guard_stopped"] is True
        assert s2["guard_stop_reason"] == "consecutive_transport_or_protocol_failures"
        assert (tmp_path / "failed_batch.json.stop.json").exists()
        state2 = json.loads(batch_file.read_text(encoding="utf-8"))
        assert "regression:case:C-01" in state2["tasks"]
        assert state2["used_requests"] == used1
    finally:
        ok_fake.close()


def test_live_cli_wiring_and_error_degrades_without_crash(monkeypatch, tmp_path, capsys):
    mini = _mini_dataset(["C-01"])
    monkeypatch.setattr(bench, "load_dataset", lambda path: mini)
    monkeypatch.setenv(
        "SHIYUAN_DATABASE_URL",
        os.environ.get("SHIYUAN_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test"),
    )
    monkeypatch.setenv("SHIYUAN_LIVE_MODEL", "local-live")
    monkeypatch.setenv("SHIYUAN_LIVE_API_KEY", "sk-cli-dummy")
    ok_fake = _FakeOpenAI("ok")
    try:
        monkeypatch.setenv("SHIYUAN_LIVE_BASE_URL", ok_fake.base_url)
        out = tmp_path / "cli_live.json"
        rc = bench.main([
            "--execute-live-product-path", "--authorized-model", "local-live",
            "--output", str(out),
        ])
        assert rc == 0, capsys.readouterr()
        assert out.exists()
        printed = json.loads(capsys.readouterr().out)
        assert printed["mode"] == "live_product_path" and printed["status"] == "completed"
        assert printed["endpoint_host"] == "127.0.0.1"
        assert "sk-cli-dummy" not in json.dumps(printed, ensure_ascii=False)
    finally:
        ok_fake.close()

    err_fake = _FakeOpenAI("error")
    try:
        summary = bench.run_live_product_path(
            mini,
            authorized_model="local-live",
            base_url=err_fake.base_url,
            model="local-live",
            api_key="sk-cli-dummy",
            output=tmp_path / "live_error.json",
            include_controls=False,
            request_budget=2,
        )
        assert summary["status"] == "stopped_guard" and summary["partial_results"] is True
        assert summary["guard_stop_reason"] == "consecutive_transport_or_protocol_failures"
        row = summary["results"][0]
        assert row["mode"] == "local"
        row_text = json.dumps(row, ensure_ascii=False)
        assert any(k in row_text for k in ("模型", "降级", "超时", "不可用"))
        assert row["call_records"] and any(rec["transport_ok"] is False for rec in row["call_records"])
        assert row["fallback_from_answer_request"] is True
        assert row["fallback_category"] == "transport_or_model_failure"
    finally:
        err_fake.close()
