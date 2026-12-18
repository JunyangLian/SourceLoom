"""Beta 5.4A 主动发现语义召回评测：在 40 条标注样例上对比原流程与新流程。

替身模型（oracle）按标注选择正确候选或拒绝全部；它只验证“召回—复核—交付”链路，
不代表真实大模型准确率。每个用例独立 schema，避免主题之间互相污染。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest

from shiyuan import db, indexer, knowledge, model_settings, scanner, store
from shiyuan.personal_agent import followups
from shiyuan.personal_agent.followups import CreateFollowupRequest
from followup_eval_cases import EVAL_CASES

_CAND_LINE_RE = re.compile(r"^\s*\[(C\d+)\][^\n]*$", re.MULTILINE)


def _oracle_stub(case: dict[str, Any], calls: list[list[str]], seen: list[bool]):
    def stub(settings, messages, timeout, *args, **kwargs):
        text = messages[-1]["content"] if messages else ""
        lines = [m.group(0) for m in _CAND_LINE_RE.finditer(text)]
        cids = [re.match(r"\s*\[(C\d+)\]", ln).group(1) for ln in lines]
        calls.append(cids)
        chosen: list[str] = []
        if case["label"] in ("complete", "provisional"):
            snippet = case["expect_snippet"]
            for ln in lines:
                if snippet and snippet in ln:
                    seen.append(True)
                    chosen.append(re.match(r"\s*\[(C\d+)\]", ln).group(1))
                    break
        return json.dumps({"selected_ids": chosen, "reason": "oracle"})

    return stub


def _run_case(case: dict[str, Any], *, semantic_recall: bool) -> dict[str, Any]:
    schema = f"ev_{uuid.uuid4().hex[:12]}"
    tmpdir = Path(tempfile.mkdtemp(prefix="pa-eval-"))
    lib = tmpdir / "lib"
    lib.mkdir()
    os.environ["SHIYUAN_DATABASE_SCHEMA"] = schema
    conn = None
    calls: list[list[str]] = []
    seen: list[bool] = []
    original_request = knowledge._request
    try:
        conn = db.connect()
        db.init_db(conn)
        sid = store.add_source(conn, lib, label="评测库")["source_id"]
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)
        conn.commit()
        req = CreateFollowupRequest(
            gap_text=case["gap_text"],
            question_text=case["gap_text"],
            subject=case["subject"],
            qualifiers=case["qualifiers"],
        )
        detail = followups.create_followup(conn, req, use_model=False, semantic_recall=semantic_recall)
        fid = detail["followup_id"]
        for name, body in case["docs"]:
            (lib / name).write_text(body + "\n", encoding="utf-8")
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)
        conn.commit()
        model_settings.update_settings(
            conn,
            {
                "provider": "openai",
                "base_url": "https://eval-54a.invalid/v1",
                "model": "stub-eval",
                "api_key": "sk-eval-0001",
                "allow_cloud": True,
            },
        )
        knowledge._request = _oracle_stub(case, calls, seen)
        followups.run_once(conn, use_model=True, semantic_recall=semantic_recall)
        findings = followups.list_findings(conn, followup_id=fid, include_candidates=True)["items"]
        detail2 = followups.get_followup(conn, fid)
        ready = [f for f in findings if f["state"] == "ready"]
        snippet = case["expect_snippet"]
        matched = [
            f for f in ready
            if snippet and snippet in f["summary"]
            and any(snippet in (e.get("snippet") or "") for e in f["evidence"])
        ]
        return {
            "id": case["id"],
            "group": case["group"],
            "held_out": bool(case["held_out"]),
            "label": case["label"],
            "coverage": bool(seen),
            "delivered": bool(matched),
            "blockers": matched[0]["blockers"] if matched else [],
            "status": detail2["status"],
            "stopped_reason": detail2["stopped_reason"],
            "ready_count": len(ready),
            "model_calls": len(calls),
            "candidates_seen": [c for batch in calls for c in batch],
        }
    finally:
        knowledge._request = original_request
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            with psycopg.connect(os.environ["SHIYUAN_DATABASE_URL"], autocommit=True) as raw:
                raw.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(tmpdir, ignore_errors=True)
        os.environ.pop("SHIYUAN_DATABASE_SCHEMA", None)


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    positives = [r for r in rows if r["label"] in ("complete", "provisional")]
    complete = [r for r in rows if r["label"] == "complete"]
    provisional = [r for r in rows if r["label"] == "provisional"]
    rejects = [r for r in rows if r["label"] == "reject"]
    delivered_complete = [r for r in complete if r["delivered"]]
    delivered_provisional = [r for r in provisional if r["delivered"]]
    valid_findings = len(delivered_complete) + len(delivered_provisional)
    total_calls = sum(r["model_calls"] for r in rows)
    premature = sum(1 for r in provisional if r["status"] in ("resolved", "expired")) + sum(
        1 for r in rejects if r["status"] in ("resolved", "expired")
    )
    return {
        "cases": len(rows),
        "positives": len(positives),
        "coverage": sum(1 for r in positives if r["coverage"]),
        "coverage_rate": round(sum(1 for r in positives if r["coverage"]) / max(1, len(positives)), 3),
        "complete_expected": len(complete),
        "complete_delivered": len(delivered_complete),
        "provisional_expected": len(provisional),
        "provisional_delivered_active": sum(
            1 for r in delivered_provisional if r["status"] == "active" and bool(r["blockers"])
        ),
        "complete_ended": sum(1 for r in delivered_complete if r["status"] == "resolved"),
        "false_alarms": sum(1 for r in rejects if r["ready_count"] > 0),
        "premature_endings": premature,
        "model_calls": total_calls,
        "valid_findings": valid_findings,
        "calls_per_valid_finding": round(total_calls / max(1, valid_findings), 2),
        "held_out_cases": sum(1 for r in rows if r["held_out"]),
    }


def _run_pipeline(semantic_recall: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = [_run_case(case, semantic_recall=semantic_recall) for case in EVAL_CASES]
    return rows, _metrics(rows)


def test_followup_semantic_eval_old_vs_new(monkeypatch, capsys):
    assert 30 <= len(EVAL_CASES) <= 50, "评测集应为 30–50 条"
    groups = {c["group"] for c in EVAL_CASES}
    assert {"星桥", "租房", "采购"} <= groups
    held_out = [c for c in EVAL_CASES if c["held_out"]]
    assert held_out and {c["group"] for c in held_out} - {"星桥", "租房", "采购"}, "需保留未参与开发的新专题"
    ids = [c["id"] for c in EVAL_CASES]
    assert len(ids) == len(set(ids))

    old_rows, old = _run_pipeline(False)
    new_rows, new = _run_pipeline(True)

    with capsys.disabled():
        print("\n=== 语义召回评测（40 条，替身仅验证链路） ===")
        for name, m in (("旧流程(无近似召回)", old), ("新流程(近似候选+模型复核)", new)):
            print(f"{name}: {json.dumps(m, ensure_ascii=False)}")
        held_cases = {c["id"] for c in EVAL_CASES if c["held_out"]}
        new_held = _metrics([r for r in new_rows if r["id"] in held_cases])
        old_held = _metrics([r for r in old_rows if r["id"] in held_cases])
        print(f"新流程-heldout: {json.dumps(new_held, ensure_ascii=False)}")
        print(f"旧流程-helout: {json.dumps(old_held, ensure_ascii=False)}")
        misses = [(r["id"], r["label"]) for r in new_rows if not r["delivered"] and r["label"] in ("complete", "provisional")]
        if misses:
            print("新流程未交付的正例:", misses)

    # 新流程：正例全部到达复核并正确交付，负例零误提醒，无提前结束
    assert new["coverage"] == new["positives"]
    assert new["complete_delivered"] == new["complete_expected"]
    assert new["complete_ended"] == new["complete_expected"]
    assert new["provisional_delivered_active"] == new["provisional_expected"]
    assert new["false_alarms"] == 0
    assert new["premature_endings"] == 0
    # 旧流程：近似句式到不了模型；新流程应显著覆盖更多正例
    assert old["coverage"] < new["coverage"]
    assert old["complete_delivered"] < new["complete_delivered"]
    # 新专题（未参与开发）同样成立
    held_cases = {c["id"] for c in EVAL_CASES if c["held_out"]}
    new_held = _metrics([r for r in new_rows if r["id"] in held_cases])
    assert new_held["coverage"] == new_held["positives"]
    assert new_held["false_alarms"] == 0 and new_held["premature_endings"] == 0
    assert new_held["complete_delivered"] == new_held["complete_expected"]
