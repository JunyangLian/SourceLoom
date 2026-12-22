"""v0.11.1 真实评测恢复前复审回归：仅合成数据/回环环境，禁止真实外发。"""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from unittest.mock import patch

import pytest

from benchmarks import personal_agent_v0111_eval as bench
from benchmarks import personal_agent_v0111_guard as guard


def _mini(case_ids: list[str]) -> dict:
    return {"cases": [{"id": cid} for cid in case_ids]}


def _offline_socket():
    return (
        patch.object(socket.socket, "connect", side_effect=AssertionError("offline")),
        patch.object(socket, "getaddrinfo", side_effect=AssertionError("offline")),
    )


def _gate(tmp_path: Path, **options):
    """在进入执行层前验证入口检查；替换 run_product_path，零网络。"""
    data = _mini(["S-01"])
    with (
        patch.dict(os.environ, {"SHIYUAN_DATABASE_URL": "offline-invalid"}),
        _offline_socket()[0],
        _offline_socket()[1],
        patch.object(bench, "run_product_path", return_value={
            "mode": "live_product_path", "status": "completed", "call_attempts": 0,
        }) as runner,
    ):
        result = bench.run_live_product_path(
            data,
            authorized_model=bench.LIVE_APPROVED_MODEL,
            base_url=bench.LIVE_APPROVED_BASE_URL,
            model=bench.LIVE_APPROVED_MODEL,
            api_key="synthetic",
            include_controls=False,
            request_budget=2,
            **options,
        )
        return result, runner.call_count


def _new_manifest(path: Path, total: int = 2):
    state, error = bench._load_batch_state(
        path,
        authorized_model=bench.LIVE_APPROVED_MODEL,
        model=bench.LIVE_APPROVED_MODEL,
        endpoint_host="ark.cn-beijing.volces.com",
        total_request_budget=total,
    )
    assert error is None and state is not None
    return state


def test_gate_missing_batch_blocks_formal_endpoint_but_allows_loopback(tmp_path):
    result, calls = _gate(tmp_path, batch_total_budget=2)
    assert calls == 0
    assert result["status"] in {"blocked", "stopped_guard"}
    assert "批次清单" in str(result.get("status_reason") or "")

    # 回环假端点保留无清单测试能力
    with (
        patch.dict(os.environ, {"SHIYUAN_DATABASE_URL": "offline-invalid"}),
        _offline_socket()[0],
        _offline_socket()[1],
        patch.object(bench, "run_product_path", return_value={
            "mode": "live_product_path", "status": "completed", "call_attempts": 0,
        }) as runner,
    ):
        local = bench.run_live_product_path(
            _mini(["S-01"]),
            authorized_model="local-gate",
            base_url="http://127.0.0.1:9/v1",
            model="local-gate",
            api_key="synthetic",
            include_controls=False,
            request_budget=2,
        )
    assert runner.call_count == 1
    assert local["status"] == "completed"


def test_gate_restart_inherits_budget_and_rejects_conflict_or_new_default(tmp_path):
    p = tmp_path / "batch.json"
    _new_manifest(p, total=2)
    result, calls = _gate(tmp_path, batch_file=p)
    assert calls == 1 and result["status"] == "completed"
    assert json.loads(p.read_text(encoding="utf-8"))["total_request_budget"] == 2

    # 显式冲突不得改写既有上限
    conflict, calls2 = _gate(tmp_path, batch_file=p, batch_total_budget=9)
    assert calls2 == 0 and conflict["status"] == "blocked"
    assert "冲突" in str(conflict.get("status_reason") or "")
    assert json.loads(p.read_text(encoding="utf-8"))["total_request_budget"] == 2

    # 新建正式批次必须显式给上限，且先验证再写盘
    fresh = tmp_path / "fresh.json"
    blocked, calls3 = _gate(tmp_path, batch_file=fresh)
    assert calls3 == 0 and blocked["status"] == "blocked"
    assert not fresh.exists()

    allowed, calls4 = _gate(tmp_path, batch_file=fresh, batch_total_budget=2)
    assert calls4 == 1 and allowed["status"] == "completed"
    assert json.loads(fresh.read_text(encoding="utf-8"))["total_request_budget"] == 2


def _prepare_reserved(tmp_path: Path):
    p = tmp_path / "batch.json"
    state = _new_manifest(p, total=2)
    guard_obj = bench.BatchGuard(p, state)
    assert guard_obj.initialize() is True
    bench._batch_reserve(
        p, state, "regression:case:S-01",
        kind="case", ident="S-01", dataset_kind="regression",
    )
    assert guard_obj.before_send("regression:case:S-01", "planning")["allowed"] is True
    return p, state, guard_obj


@pytest.mark.parametrize("body", [None, "[]", "{}", "not-json"])
def test_gate_damaged_manifest_after_reservation_blocks_without_repair(tmp_path, body):
    p, _, guard_obj = _prepare_reserved(tmp_path)
    if body is None:
        p.rename(tmp_path / "saved.json")
    else:
        p.write_text(body, encoding="utf-8")
    assert guard_obj.before_network_send() is False
    assert guard_obj.integrity_failed is True
    assert guard_obj.policy.stop_reason == "guard_conflict"
    stop = json.loads((tmp_path / "batch.json.stop.json").read_text(encoding="utf-8"))
    assert stop["stopped"] is True and stop["stop_reason"] == "guard_conflict"
    assert stop["last_known_occupancy"]["used_requests"] == 2
    assert stop["last_known_occupancy"]["reserved_requests"] == 2
    if body is None:
        assert not p.exists()
    else:
        assert p.read_text(encoding="utf-8") == body


def test_gate_manifest_identity_counts_and_active_reservation_integrity(tmp_path):
    # 身份不一致
    p1, state1, g1 = _prepare_reserved(tmp_path / "a")
    state1["authorized_model"] = "other-model"
    p1.write_text(json.dumps(state1, ensure_ascii=False), encoding="utf-8")
    assert g1.before_network_send() is False
    assert any(c.get("kind") == "manifest_invalid" for c in g1.snapshot()["conflicts"])

    # 计数不自洽
    p2, state2, g2 = _prepare_reserved(tmp_path / "b")
    state2["used_requests"] = 99
    p2.write_text(json.dumps(state2, ensure_ascii=False), encoding="utf-8")
    assert g2.before_network_send() is False
    assert any(c.get("kind") == "manifest_invalid" for c in g2.snapshot()["conflicts"])

    # 本题预留丢失（清单本身计数自洽但缺少当前任务预留）
    p3, state3, g3 = _prepare_reserved(tmp_path / "c")
    clean = {
        **state3,
        "tasks": {},
        "reserved_requests": 0,
        "settled_requests": 0,
        "used_requests": 0,
    }
    p3.write_text(json.dumps(clean, ensure_ascii=False), encoding="utf-8")
    assert g3.before_network_send() is False
    assert any(c.get("kind") == "active_task_reservation_missing" for c in g3.snapshot()["conflicts"])


def test_gate_restart_after_damage_zero_resend_and_cli_nonzero(monkeypatch, tmp_path, capsys):
    mini = {"version": "synthetic", "visible_library": [], "cases": [{"id": "S-01"}], "controls": {}}
    monkeypatch.setattr(bench, "load_dataset", lambda path: mini)
    monkeypatch.setenv("SHIYUAN_DATABASE_URL", "offline-invalid")
    monkeypatch.setenv("SHIYUAN_LIVE_BASE_URL", bench.LIVE_APPROVED_BASE_URL)
    monkeypatch.setenv("SHIYUAN_LIVE_MODEL", bench.LIVE_APPROVED_MODEL)
    monkeypatch.setenv("SHIYUAN_LIVE_API_KEY", "sk-synthetic-gate")
    for name in ("SHIYUAN_EVAL_BASE_URL", "SHIYUAN_EVAL_MODEL", "SHIYUAN_EVAL_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    # 损坏清单：CLI 非零、执行层零调用
    p = tmp_path / "corrupt.json"
    p.write_text("[]", encoding="utf-8")
    with (
        _offline_socket()[0],
        _offline_socket()[1],
        patch.object(bench, "run_product_path") as runner,
    ):
        rc = bench.main([
            "--execute-live-product-path", "--authorized-model", bench.LIVE_APPROVED_MODEL,
            "--request-budget", "2", "--batch-total-budget", "2",
            "--batch-file", str(p),
        ])
        assert rc != 0 and runner.call_count == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] in {"blocked", "stopped_guard"}
    assert p.read_text(encoding="utf-8") == "[]"

    # 清单缺失但独立停止记录仍在：重启零发送，不自动重建空白清单
    p2 = tmp_path / "missing.json"
    (tmp_path / "missing.json.stop.json").write_text(json.dumps({
        "stopped": True, "stop_reason": "guard_conflict", "stop_seq": 1,
    }, ensure_ascii=False), encoding="utf-8")
    with (
        _offline_socket()[0],
        _offline_socket()[1],
        patch.object(bench, "run_product_path") as runner2,
    ):
        rc2 = bench.main([
            "--execute-live-product-path", "--authorized-model", bench.LIVE_APPROVED_MODEL,
            "--request-budget", "2", "--batch-total-budget", "2",
            "--batch-file", str(p2),
        ])
        assert rc2 != 0 and runner2.call_count == 0
    assert not p2.exists()
    capsys.readouterr()


def test_gate_result_export_failure_is_not_completed(monkeypatch, tmp_path):
    out = tmp_path / "out.json"
    batch = tmp_path / "batch.json"
    real_atomic = bench._atomic_write_json

    def failing_atomic(path, payload):
        if Path(path) == out:
            raise OSError("simulated export disk full")
        return real_atomic(path, payload)

    monkeypatch.setenv("SHIYUAN_DATABASE_URL", "offline-invalid")
    monkeypatch.setattr(bench, "_atomic_write_json", failing_atomic)
    monkeypatch.setattr(bench, "run_product_path", lambda *a, **k: {
        "mode": "live_product_path", "status": "completed", "call_attempts": 0,
    })
    with _offline_socket()[0], _offline_socket()[1]:
        summary = bench.run_live_product_path(
            _mini(["S-01"]),
            authorized_model="local-gate",
            base_url="http://127.0.0.1:9/v1",
            model="local-gate",
            api_key="synthetic",
            output=out,
            include_controls=False,
            request_budget=2,
            batch_file=batch,
            batch_total_budget=2,
        )
    assert summary["status"] == "export_failed"
    assert summary["status"] != "completed"
    assert summary["export"]["ok"] is False and summary["export"]["error"] == "result_export_failed"
    assert summary["export_failed"] is True
    assert summary["batch_booked"] is True and summary["offline_recoverable"] is True
    assert not out.exists() and batch.exists()


def test_model_metrics_and_product_metrics_have_separate_denominators(monkeypatch):
    rows = [
        {
            "id": "S-01", "mode": "assisted", "outcome": "answered", "task_group": "evidence_lookup",
            "guard_blocked": False, "model_score_eligible": True,
            "answer_stage_requests": 1, "answer_protocol_success_calls": 1,
            "protocol_success_calls": 2, "fallback_from_answer_request": False,
            "execution_path": "answer_requested_then_delivered", "attempted_requests": 2,
        },
        {
            "id": "S-02", "mode": "local", "outcome": "answered", "task_group": "evidence_lookup",
            "guard_blocked": False, "model_score_eligible": False,
            "answer_stage_requests": 1, "answer_protocol_success_calls": 0,
            "protocol_success_calls": 1, "fallback_from_answer_request": True,
            "fallback_category": "question_mismatch",
            "execution_path": "answer_requested_then_local_fallback", "attempted_requests": 2,
        },
        {
            "id": "S-03", "mode": "local", "outcome": "unanswered_main_question",
            "task_group": "gap_or_refusal", "guard_blocked": False, "model_score_eligible": False,
            "answer_stage_requests": 0, "answer_protocol_success_calls": 0,
            "protocol_success_calls": 1, "fallback_from_answer_request": False,
            "execution_path": "planning_only_then_local", "attempted_requests": 1,
        },
        {
            "id": "S-04", "mode": "local", "outcome": "answered", "task_group": "evidence_lookup",
            "guard_blocked": True, "model_score_eligible": False,
            "answer_stage_requests": 0, "answer_protocol_success_calls": 0,
            "protocol_success_calls": 0, "fallback_from_answer_request": False,
            "execution_path": "planning_only_then_local", "attempted_requests": 0,
        },
    ]
    monkeypatch.setenv("SHIYUAN_DATABASE_URL", "offline-invalid")
    with patch.object(bench, "_run_product_case", side_effect=rows):
        summary = bench.run_product_path(
            _mini(["S-01", "S-02", "S-03", "S-04"]),
            include_controls=False,
            live_config={"model": "synthetic"},
        )
    assert summary["model_score_eligible_rounds"] == 1
    model = summary["model_metrics"]
    assert model["valid_model_samples"] == 1 and model["excluded_model_samples"] == 3
    assert model["excluded_reasons"]["local_or_fallback_delivery"] == 1
    assert model["excluded_reasons"]["planning_only_or_no_answer_attempt"] == 1
    assert model["excluded_reasons"]["guard_blocked"] == 1
    assert model["evidence_lookup"]["answered"] == {"numerator": 1, "denominator": 1}
    assert model["evidence_lookup"]["denominator"] == 1
    assert model["status"] == "可评估"
    product = summary["metrics"]
    assert product["evidence_lookup"]["denominator"] == 2
    assert product["evidence_lookup"]["answered"]["numerator"] == 2
    assert summary["product_metrics"]["evidence_lookup"]["denominator"] == 2
    assert summary["splits"]["development"]["model_metrics"]["valid_model_samples"] == 1
    assert summary["splits"]["held_out"]["model_metrics"]["status"].startswith("不可判定")


def test_control_model_comparability_requires_both_valid_model_deliveries(monkeypatch):
    data = {
        "cases": [{"id": "M-01"}],
        "controls": {"with_memory_vs_without_memory": ["M-01"]},
    }
    base = {
        "id": "M-01", "mode": "assisted", "outcome": "answered", "task_group": "gap_or_refusal",
        "guard_blocked": False, "model_score_eligible": True,
        "answer_stage_requests": 1, "answer_protocol_success_calls": 1,
        "protocol_success_calls": 2, "fallback_from_answer_request": False,
        "execution_path": "answer_requested_then_delivered", "attempted_requests": 2,
    }
    ctrl = {
        "id": "M-01", "mode": "local", "outcome": "answered", "task_group": "gap_or_refusal",
        "guard_blocked": False, "model_score_eligible": False,
        "answer_stage_requests": 1, "answer_protocol_success_calls": 0,
        "protocol_success_calls": 1, "fallback_from_answer_request": True,
        "fallback_category": "transport_or_model_failure",
        "execution_path": "answer_requested_then_local_fallback", "attempted_requests": 2,
    }
    monkeypatch.setenv("SHIYUAN_DATABASE_URL", "offline-invalid")
    with patch.object(bench, "_run_product_case", side_effect=[base, ctrl]):
        summary = bench.run_product_path(
            data, include_controls=True, live_config={"model": "synthetic"},
        )
    comparison = summary["controls"][0]
    assert comparison["baseline_model_valid"] is True
    assert comparison["control_model_valid"] is False
    assert comparison["model_comparable"] is False
    assert "control_not_valid_model_delivery" in comparison["model_comparison_exclusion_reasons"]
    assert summary["control_summary"]["model_comparable_pairs"] == 0
    assert summary["control_summary"]["model_comparison_status"].startswith("不可判定")
    assert summary["control_summary"]["model_metrics"]["valid_model_samples"] == 0
    assert summary["control_summary"]["model_metrics"]["status"].startswith("不可判定")


def test_memory_usage_separates_recall_send_declaration_and_local_adoption():
    card_no_send = guard.summarize_memory_usage({
        "memory_cards": [{"id": "M1", "content": "偏好"}],
        "memory_sent_to_model": False,
        "memory_send_attempted": False,
        "memory_written_to_pending": False,
        "mode": "local", "transport_success": 0, "used_memory_ids": [],
    })
    assert card_no_send["memory_recalled"] is True
    assert card_no_send["memory_cards_present"] == ["M1"]
    assert card_no_send["memory_injected"] is False
    assert card_no_send["memory_delivered_to_model"] is False

    blocked = guard.summarize_memory_usage({
        "memory_cards": [{"id": "M1", "content": ""}],
        "memory_sent_to_model": True,
        "memory_send_attempted": False,
        "memory_written_to_pending": True,
        "guard_blocked": True,
        "mode": "assisted", "transport_success": 1,
        "used_memory_ids": ["pamem_local"],
        "model_declared_memory_ids": [],
        "product_adopted_memory_ids": ["pamem_local"],
    })
    assert blocked["memory_injected"] is False
    assert blocked["memory_send_attempted"] is False
    assert blocked["model_declared_used"] == []
    assert blocked["local_adopted"] == ["pamem_local"]

    # 模型声明为空但产品本地补入关联：只能计本地采用
    local = guard.summarize_memory_usage({
        "memory_cards": [{"id": "M1", "content": "偏好"}],
        "memory_sent_to_model": True,
        "memory_send_attempted": True,
        "memory_written_to_pending": True,
        "mode": "assisted", "transport_success": 1,
        "answer_protocol_success_calls": 1,
        "used_memory_ids": ["pamem_local"],
        "model_declared_memory_ids": [],
        "model_declared_memory_stage": "answer",
        "product_adopted_memory_ids": ["pamem_local"],
    })
    assert local["memory_injected"] is True
    assert local["model_declared_used"] == []
    assert local["local_adopted"] == ["pamem_local"]
    assert local["product_final_adopted"] == ["pamem_local"]

    # 模型明确声明并被核验保留：计模型声明，不再计本地采用
    explicit = guard.summarize_memory_usage({
        "memory_cards": [{"id": "M1", "content": "历史决定"}],
        "memory_sent_to_model": True,
        "memory_send_attempted": True,
        "memory_written_to_pending": True,
        "mode": "assisted", "transport_success": 2,
        "answer_protocol_success_calls": 1,
        "used_memory_ids": ["pamem_1"],
        "model_declared_memory_ids": ["pamem_1"],
        "model_declared_memory_stage": "answer",
        "product_adopted_memory_ids": ["pamem_1"],
    })
    assert explicit["model_declared_used"] == ["pamem_1"]
    assert explicit["local_adopted"] == []
    assert explicit["memory_injected"] is True

    # 只提取合法编号，不保存回复原文/正文提及
    assert guard.extract_legal_memory_codes(json.dumps({
        "used_memory_ids": ["M1", "bad", "M2", "M1"], "action": "采用 M3",
    }, ensure_ascii=False)) == ["M1", "M2"]
    assert guard.extract_legal_memory_codes(json.dumps({
        "used_memory_ids": [], "action": "采用 M1 记录",
    }, ensure_ascii=False)) == []
