"""Personal Agent（Beta 3.2）细粒度指标语义、统计口径与可比性验收测试。"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, scanner, store
from shiyuan.personal_agent import compare as pa_compare


def _uuid() -> str:
    return uuid.uuid4().hex


def _mock_item(text: str, side: str) -> dict:
    return {
        "ref": {
            "source_id": "src_b32",
            "location_id": f"loc_{side}",
            "asset_id": f"ast_{side}",
            "version_id": f"ver_{side}",
            "chunk_id": f"chk_{side}",
            "start": 0,
            "end": max(1, len(text)),
            "normalization": "ws-v1",
            "quote_hash": "c" * 64,
        },
        "source_id": "src_b32",
        "name": f"{side}.md",
        "current_name": f"{side}.md",
        "ext": "md",
        "path": None,
        "state": "current",
        "reason": None,
        "saved_version_id": f"ver_{side}",
        "current_version_id": f"ver_{side}",
        "page": 1,
        "sheet": None,
        "snippet": text,
    }


def _assert_spans_exact(payload: dict) -> None:
    for skey in ("left", "right"):
        side = payload[skey]
        snip = side["snippet"]
        for fkey in ("entity", "metric", "time_scope", "sample_scope", "version_relation", "selected_span"):
            field = side.get(fkey)
            if field is not None:
                s, e = field["start"], field["end"]
                assert 0 <= s < e <= len(snip), f"{skey}.{fkey} 越界: {field}"
                assert snip[s:e] == field["quote"], f"{skey}.{fkey} 切片不匹配"
        for qkey, qfield in (side.get("qualifiers") or {}).items():
            s, e = qfield["start"], qfield["end"]
            assert snip[s:e] == qfield["quote"], f"{skey}.qualifiers.{qkey} 切片不匹配"
        for cand in side.get("candidates") or []:
            s, e = cand["start"], cand["end"]
            assert 0 <= s < e <= len(snip), f"{skey}.cand 越界: {cand}"
            assert snip[s:e] == cand["quote"], f"{skey}.cand 切片不匹配"


def _seed_api_task(tmp_path: Path, *, focus_terms: list[str], left_doc: str, right_doc: str):
    conn = db.connect(tmp_path / "beta32.db")
    db.init_db(conn)
    lib_dir = tmp_path / "docs"
    lib_dir.mkdir(parents=True, exist_ok=True)
    (lib_dir / "左文件.md").write_text(left_doc, encoding="utf-8")
    (lib_dir / "右文件.md").write_text(right_doc, encoding="utf-8")

    sid = store.add_source(conn, lib_dir, label="Beta32测试库")["source_id"]
    scanner.scan_source(conn, sid)
    indexer.index_pending(conn, sid, ignore_budget=True)

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)

    cands = client.post(
        "/api/personal-agent/candidates",
        json={"goal": "核对细粒度指标", "hard_constraints": focus_terms, "source_id": sid},
    ).json()
    l_ev = next(e for e in cands["evidence"] if e["name"] == "左文件.md" and e["ref"])
    r_ev = next(e for e in cands["evidence"] if e["name"] == "右文件.md" and e["ref"])
    saved = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": "核对细粒度指标",
            "source_id": sid,
            "hard_constraints": focus_terms,
            "progress": "已入库两份原文",
            "next_step": "验证细粒度可比性",
            "references": [l_ev["ref"], r_ev["ref"]],
        },
    ).json()
    return conn, client, saved["task_id"], l_ev["ref"], r_ev["ref"]


def test_q01_to_q20_decision_readiness_matrix_forward_and_swapped():
    """Q01–Q20 正反顺序均通过，区分细粒度口径并保留同义指标与跨单位换算。"""
    cases = [
        ("Q01", "误报率", "2025 年系统 A 误报率不得高于 2%。", "2025 年系统 A 漏报率不得低于 5%。", {"scope_different"}),
        ("Q02", "准确率", "2025 年系统 A 准确率为 95%。", "2025 年系统 A 精确率为 95%。", {"scope_different"}),
        ("Q03", "增长率", "2025 年产品 A 同比增长率为 8%。", "2025 年产品 A 环比增长率为 8%。", {"scope_different"}),
        ("Q04", "利润", "2025 年产品 A 净利润为 300 万元。", "2025 年产品 A 毛利润为 300 万元。", {"scope_different"}),
        ("Q05", "存储容量", "2025 年设备 A 剩余存储容量为 1 TB。", "2025 年设备 A 存储容量为 1 TB。", {"insufficient_data"}),
        ("Q06", "容量", "2025 年设备 A 内存容量为 128 GB。", "2025 年设备 A 磁盘容量为 128 GB。", {"scope_different"}),
        ("Q07", "温度", "2025 年设备 A 工作温度不得低于 25 ℃。", "2025 年设备 A 存储温度不得超过 10 ℃。", {"scope_different"}),
        ("Q08", "预算", "2025 年项目 A 采购预算为 80 万元。", "2025 年项目 A 报价为 80 万元。", {"scope_different"}),
        ("Q09", "交付周期", "2025 年设备 A 交货周期最多 7 工作日。", "2025 年设备 A 联调周期至少 10 工作日。", {"scope_different"}),
        ("Q10", "连续运行", "2025 年设备 A 出厂验收阶段连续运行至少 96 小时。", "2025 年设备 A 现场验收阶段连续运行最多 72 小时。", {"scope_different"}),
        ("Q11", "误报率", "2025 年系统 A 误报率不得高于 2%。", "2025 年系统 A 误报率不得低于 5%。", {"possible_conflict"}),
        ("Q12", "精确率", "2025 年系统 A 精确率为 95%。", "2025 年系统 A 精确率为 95%。", {"numeric_consistent"}),
        ("Q13", "增长率", "2025 年产品 A 同比增长率为 8%。", "2025 年产品 A 同比增长率为 8%。", {"numeric_consistent"}),
        ("Q14", "净利润", "2025 年产品 A 净利润为 300 万元。", "2025 年产品 A 净利润为 3000000 元。", {"numeric_consistent"}),
        ("Q15", "内存容量", "2025 年设备 A 内存容量为 1024 MiB。", "2025 年设备 A 内存容量为 1 GiB。", {"numeric_consistent"}),
        ("Q16", "工作温度", "2025 年设备 A 工作温度不得低于 25 ℃。", "2025 年设备 A 工作温度不得超过 10 ℃。", {"possible_conflict"}),
        ("Q17", "采购预算", "2025 年项目 A 采购预算为 80 万元。", "2025 年项目 A 采购预算为 800000 元。", {"numeric_consistent"}),
        ("Q18", "交货周期", "2025 年设备 A 交货周期最多 7 工作日。", "2025 年设备 A 交货周期至少 10 工作日。", {"possible_conflict"}),
        ("Q19", "连续运行", "2025 年设备 A 连续运行至少 72 小时。", "2025 年设备 A 连续运行至少 96 小时。", {"numeric_different"}),
        ("Q20", "连续运行时间", "2025 年设备 A 连续运行 72 小时。", "2025 年设备 A 连续运行时间为 4320 分钟。", {"numeric_consistent"}),
    ]
    for qid, focus, left, right, expected in cases:
        fwd = pa_compare.analyze_excerpts(_mock_item(left, "l"), _mock_item(right, "r"), focus=focus)
        rev = pa_compare.analyze_excerpts(_mock_item(right, "l"), _mock_item(left, "r"), focus=focus)
        _assert_spans_exact(fwd)
        _assert_spans_exact(rev)
        assert fwd["assessment"]["status"] in expected, f"{qid} 正向失败: {fwd['assessment']}"
        assert rev["assessment"]["status"] == fwd["assessment"]["status"], f"{qid} 左右交换状态不一致"

    q05 = pa_compare.analyze_excerpts(
        _mock_item("2025 年设备 A 剩余存储容量为 1 TB。", "l"),
        _mock_item("2025 年设备 A 存储容量为 1 TB。", "r"),
        focus="存储容量",
    )
    assert q05["assessment"]["reason_code"] == "missing_metric_qualifier"
    assert "剩余" in q05["assessment"]["summary"] and "右侧" in q05["assessment"]["summary"]


def test_real_pg_api_e2e_for_q01_q03_q07_and_q08(tmp_path: Path):
    """Q01 / Q03 / Q07 / Q08 经真实文档入库、保存任务、复核及 /api/personal-agent/compare 端到端验证。"""
    api_cases = [
        (
            "Q01",
            ["误报率", "漏报率"],
            "误报率",
            "# 甲方指标\n2025 年系统 A 误报率不得高于 2%。",
            "# 乙方指标\n2025 年系统 A 漏报率不得低于 5%。",
            "scope_different",
            "metric_mismatch",
            ("误报率", "漏报率"),
        ),
        (
            "Q03",
            ["同比增长率", "环比增长率"],
            "增长率",
            "# 年报\n2025 年产品 A 同比增长率为 8%。",
            "# 月报\n2025 年产品 A 环比增长率为 8%。",
            "scope_different",
            "metric_mismatch",
            ("同比增长率", "环比增长率"),
        ),
        (
            "Q07",
            ["工作温度", "存储温度"],
            "温度",
            "# 运行规范\n2025 年设备 A 工作温度不得低于 25 ℃。",
            "# 仓储规范\n2025 年设备 A 存储温度不得超过 10 ℃。",
            "scope_different",
            "metric_mismatch",
            ("工作温度", "存储温度"),
        ),
        (
            "Q08",
            ["采购预算", "报价"],
            "预算",
            "# 立项审批\n2025 年项目 A 采购预算为 80 万元。",
            "# 供应商报价\n2025 年项目 A 报价为 80 万元。",
            "scope_different",
            "budget_vs_quote_mismatch",
            ("采购预算", "报价"),
        ),
    ]

    for idx, (qid, terms, focus, ldoc, rdoc, exp_status, exp_reason, markers) in enumerate(api_cases):
        conn, client, tid, lref, rref = _seed_api_task(
            tmp_path / f"case_{idx}_{qid}",
            focus_terms=terms,
            left_doc=ldoc,
            right_doc=rdoc,
        )
        try:
            before = conn.execute("SELECT updated_at, revision FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
            rev_resp = client.post(
                "/api/personal-agent/review",
                json={"task_id": tid, "base_revision": 1, "references": [lref, rref]},
            )
            assert rev_resp.status_code == 200
            assert all(it["state"] == "current" for it in rev_resp.json()["items"])

            fwd = client.post(
                "/api/personal-agent/compare",
                json={"task_id": tid, "base_revision": 1, "left_ref": lref, "right_ref": rref, "focus": focus},
            )
            rev = client.post(
                "/api/personal-agent/compare",
                json={"task_id": tid, "base_revision": 1, "left_ref": rref, "right_ref": lref, "focus": focus},
            )
            assert fwd.status_code == 200, fwd.text
            assert rev.status_code == 200, rev.text
            f_body, r_body = fwd.json(), rev.json()
            _assert_spans_exact(f_body)
            _assert_spans_exact(r_body)
            assert f_body["assessment"]["status"] == exp_status
            assert f_body["assessment"]["reason_code"] == exp_reason
            assert r_body["assessment"]["status"] == exp_status
            assert r_body["assessment"]["reason_code"] == exp_reason
            for m in markers:
                assert m in f_body["assessment"]["summary"]

            after = conn.execute("SELECT updated_at, revision FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
            assert (after["updated_at"], after["revision"]) == (before["updated_at"], before["revision"])
        finally:
            api.app.dependency_overrides.pop(api.get_conn, None)
            conn.close()


def test_three_unseen_synonym_vs_incomparable_natural_groups():
    """三组未出现在 Q 集中的自然表达合成样本：每组一对真同义、一对近义但不可比（先定预期后统一运行）。"""
    unseen_pairs = [
        # 1. 目标值 vs 实测值
        (
            "目标vs实测-不可比",
            "交付周期",
            "2025 年项目 A 目标交付周期为 10 个工作日。",
            "2025 年项目 A 实测交付周期为 10 个工作日。",
            "scope_different",
        ),
        (
            "目标vs实测-真同义",
            "连续运行",
            "2025 年设备 A 实测连续运行时间为 72 小时。",
            "2025 年设备 A 实际连续运行时长为 4320 分钟。",
            "numeric_consistent",
        ),
        # 2. 税前 vs 税后
        (
            "税前vs税后-不可比",
            "净利润",
            "2025 年产品 A 税前净利润为 200 万元。",
            "2025 年产品 A 税后净利润为 200 万元。",
            "scope_different",
        ),
        (
            "税前vs税后-真同义",
            "净利润",
            "2025 年产品 A 税前净利润为 200 万元。",
            "2025 年产品 A 税前净利为 2000000 元。",
            "numeric_consistent",
        ),
        # 3. 月均 vs 月末
        (
            "月均vs月末-不可比",
            "内存容量",
            "2025 年节点 A 月均内存容量占用为 64 GiB。",
            "2025 年节点 A 月末内存容量占用为 64 GiB。",
            "scope_different",
        ),
        (
            "月均vs月末-真同义",
            "内存容量",
            "2025 年节点 A 月均内存容量为 1024 GiB。",
            "2025 年节点 A 每月平均运行内存为 1 TiB。",
            "numeric_consistent",
        ),
    ]
    for label, focus, left, right, expected in unseen_pairs:
        fwd = pa_compare.analyze_excerpts(_mock_item(left, "l"), _mock_item(right, "r"), focus=focus)
        rev = pa_compare.analyze_excerpts(_mock_item(right, "l"), _mock_item(left, "r"), focus=focus)
        _assert_spans_exact(fwd)
        _assert_spans_exact(rev)
        assert fwd["assessment"]["status"] == expected, f"{label} 正向预期 {expected}，实际 {fwd['assessment']}"
        assert rev["assessment"]["status"] == expected, f"{label} 反向预期 {expected}，实际 {rev['assessment']}"
