"""Tests for core/benchmarks/smart_search_eval.py metrics and isolated PG evaluation."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

CORE_DIR = Path(__file__).resolve().parents[1]
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from benchmarks import smart_search_eval as ev


def test_eval_metric_helpers_zero_den_and_condition_diff():
    zero = ev._ratio(0, 0)
    assert zero == {"num": 0, "den": 0, "value": None, "display": "N/A (0/0)"}

    half = ev._ratio(3, 4)
    assert half == {"num": 3, "den": 4, "value": 0.75, "display": "3/4 (75.0%)"}

    ok, diffs = ev._match_conditions(
        [{"kind": "term", "terms": ["预算"]}, {"kind": "exclude", "terms": ["草稿"]}],
        [{"kind": "exclude", "terms": ["草稿"]}, {"kind": "term", "terms": ["预算"]}],
    )
    assert ok and diffs == []

    bad, diffs = ev._match_conditions(
        [{"kind": "term", "terms": ["预算"]}],
        [{"kind": "term", "terms": ["预算"]}, {"kind": "exclude", "terms": ["草稿"]}],
    )
    assert not bad and any("missing=" in d for d in diffs)

    assert ev._diagnose_turn_failure(
        {"expected_full_ids": ["a.md"]}, False, "模型返回的条件未通过校验，已用本地解析",
        [], [], 10, False, 0, 1, 0, 0, "mock",
    ) == "validation_fallback"
    assert ev._diagnose_turn_failure(
        {"expected_full_ids": ["a.md"]}, True, "本地解析",
        [], [], 160, True, 0, 1, 0, 0, "rules",
    ) == "candidate_pool"
    assert ev._check_evidence_item(
        {
            "level": "full",
            "missing": [],
            "evidence": [{"index": 0, "snippet": "本合同签署页签字完成", "match": "签字", "page": 2, "hint": False}],
        },
        [{"kind": "term", "terms": ["签字"]}],
        {"kind": "term", "terms": ["签字"], "page": 2, "quote": "签字"},
    )
    # 1) 同段错条件：第 0 项命中 snippet 但实际映射到索引 1 才对
    assert not ev._check_evidence_item(
        {
            "level": "full",
            "missing": [],
            "evidence": [{"index": 0, "snippet": "地级市数据与稳健性检验", "match": "地级市数据", "page": 3, "hint": False}],
        },
        [{"kind": "prefer", "terms": ["地级市数据"]}, {"kind": "prefer", "terms": ["稳健性检验"]}],
        {"kind": "prefer", "terms": ["稳健性检验"], "page": 3, "quote": "地级市数据"},
    )
    # 2) 同词错页
    assert not ev._check_evidence_item(
        {
            "level": "full",
            "missing": [],
            "evidence": [{"index": 0, "snippet": "双重差分法", "match": "双重差分法", "page": 1, "hint": False}],
        },
        [{"kind": "method", "terms": ["双重差分法"]}],
        {"kind": "method", "terms": ["双重差分法"], "page": 3, "quote": "双重差分法"},
    )
    # 3) 仅方法提及（index 在 missing 中不得算证实）
    assert not ev._check_evidence_item(
        {
            "level": "partial",
            "missing": [0],
            "evidence": [{"index": 0, "snippet": "未使用固定效应模型", "match": "固定效应模型", "page": 2, "hint": False}],
        },
        [{"kind": "method", "terms": ["固定效应模型"]}],
        {"kind": "method", "terms": ["固定效应模型"], "page": 2, "quote": "固定效应"},
    )
    # 4) 模型扩展词 (hint=True) 不得算证实
    assert not ev._check_evidence_item(
        {
            "level": "related",
            "missing": [0],
            "evidence": [{"index": 0, "snippet": "扩展词命中", "match": "budget", "page": 1, "hint": True}],
        },
        [{"kind": "term", "terms": ["预算"]}],
        {"kind": "term", "terms": ["预算"], "page": 1, "quote": "budget"},
    )
    # 5) 部分匹配中其他未缺失条件的正文证据合法算命中（供 returned_item 定位口径使用）
    assert ev._check_evidence_item(
        {
            "level": "partial",
            "missing": [1],
            "evidence": [{"index": 0, "snippet": "本文研究数字经济", "match": "数字经济", "page": 1, "hint": False}],
        },
        [{"kind": "term", "terms": ["数字经济"]}, {"kind": "method", "terms": ["双重差分法"]}],
        {"kind": "term", "terms": ["数字经济"], "page": 1, "quote": "数字经济"},
    )
    # 6) 合法同义词映射 (DID <-> 双重差分法)
    assert ev._check_evidence_item(
        {
            "level": "full",
            "missing": [],
            "evidence": [{"index": 0, "snippet": "使用 DID 识别", "match": "DID", "page": 3, "hint": False}],
        },
        [{"kind": "method", "terms": ["DID"]}],
        {"kind": "method", "terms": ["双重差分法"], "page": 3, "quote": "DID"},
    )
    # 7) forbidden_ids 进入 full 必须触发失败
    assert ev._diagnose_turn_failure(
        {"expected_full_ids": []}, True, "本地解析",
        ["bad.md"], [{"rel_id": "bad.md", "level": "full"}], 1, False, 0, 0, 0, 0, "rules",
        forbidden_full_hits=["bad.md"],
    ) == "content_verify"
    # 7.5) 状态冲突证据 (conflict=True) 不得算作已证实
    assert not ev._check_evidence_item(
        {
            "level": "partial",
            "missing": [0],
            "evidence": [{"index": 0, "snippet": "正式采购合同（草稿）", "match": "草稿", "page": 1, "hint": False, "conflict": True}],
        },
        [{"kind": "term", "terms": ["正式采购合同"]}],
        {"kind": "term", "terms": ["正式采购合同"], "quote": "草稿"},
    )
    # 8) n=12 分位数：p50 为中位数，p95 使用 nearest_rank_ceil 取最大值而非旧版第二大值
    lat12 = ev._percentile_stats([100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 7132.6, 7932.0])
    assert lat12["n"] == 12
    assert lat12["p50_ms"] == 650.0
    assert lat12["p95_ms"] == 7932.0
    assert lat12["p95_method"] == "nearest_rank_ceil"
    assert lat12["min_ms"] == 100.0 and lat12["max_ms"] == 7932.0


def _eval_schemas() -> set[str]:
    dsn = os.environ["SHIYUAN_DATABASE_URL"]
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'eval_ss_%'"
        ).fetchall()
    return {r[0] for r in rows}


def test_eval_rules_and_mock_isolated_schema_and_probes(tmp_path):
    before = _eval_schemas()

    rules_out = tmp_path / "rules_sub"
    rules_summary = ev.evaluate(SimpleNamespace(
        mode="rules",
        split="dev",
        dataset=str(ev.DEFAULT_DATASET),
        out=str(rules_out),
        limit=2,
        base_url=ev.DEFAULT_BASE_URL,
        model=ev.DEFAULT_MODEL,
        api_key_env="SHIYUAN_EVAL_API_KEY",
    ))
    assert (tmp_path / "rules_sub.jsonl").exists()
    assert (tmp_path / "rules_sub.summary.json").exists()
    assert rules_summary["cases_count"] == 2
    assert rules_summary["overall"]["llm_calls"] == 0
    assert rules_summary["overall"]["call_rate"]["num"] == 0
    assert rules_summary["overall"]["no_ans_fp_rate"]["display"] == "N/A (0/0)"
    assert rules_summary["overall"]["condition_turn_acc"]["num"] == rules_summary["overall"]["condition_turn_acc"]["den"]
    assert rules_summary["overall"]["evidence_e2e_acc"]["num"] == rules_summary["overall"]["evidence_e2e_acc"]["den"]
    assert rules_summary["overall"]["evidence_loc_returned_acc"]["num"] == rules_summary["overall"]["evidence_loc_returned_acc"]["den"]
    assert rules_summary["overall"]["forbidden_full_rate"]["num"] == 0
    assert rules_summary["overall"]["e2e_latency"]["p95_method"] == "nearest_rank_ceil"
    assert rules_summary["overall"]["first_result_latency"]["n"] == 2

    mock_out = tmp_path / "mock_sub"
    mock_summary = ev.evaluate(SimpleNamespace(
        mode="mock",
        split="dev",
        dataset=str(ev.DEFAULT_DATASET),
        out=str(mock_out),
        limit=2,
        base_url=ev.DEFAULT_BASE_URL,
        model=ev.DEFAULT_MODEL,
        api_key_env="SHIYUAN_EVAL_API_KEY",
    ))
    assert (tmp_path / "mock_sub.jsonl").exists()
    assert (tmp_path / "mock_sub.summary.json").exists()
    probes = mock_summary["mock_probes"]
    assert probes and len(probes) == 5
    assert all(p["ok"] for p in probes), probes
    assert {p["probe"] for p in probes} == {
        "invalid_json", "missing_index", "fabricated_keyword", "timeout_error", "budget_exhausted"
    }
    assert mock_summary["overall"]["pref_hard_filter_errors"] == 0

    after = _eval_schemas()
    assert after == before
