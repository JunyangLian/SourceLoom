"""Personal Agent（Beta 3.1）可比性、上下文绑定、符号单位及独立盲测验收测试。"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, scanner, store
from shiyuan.personal_agent import compare as pa_compare
from shiyuan.personal_agent import models as pa_models


def _uuid() -> str:
    return uuid.uuid4().hex


def _mock_item(text: str, side: str) -> dict:
    return {
        "ref": {
            "source_id": "src_eval",
            "location_id": f"loc_{side}",
            "asset_id": f"ast_{side}",
            "version_id": f"ver_{side}",
            "chunk_id": f"chk_{side}",
            "start": 0,
            "end": max(1, len(text)),
            "normalization": "ws-v1",
            "quote_hash": "b" * 64,
        },
        "source_id": "src_eval",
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
                assert 0 <= s < e <= len(snip), f"{skey}.{fkey} 越界"
                assert snip[s:e] == field["quote"], f"{skey}.{fkey} 切片不匹配"
        for qkey, qfield in (side.get("qualifiers") or {}).items():
            s, e = qfield["start"], qfield["end"]
            assert snip[s:e] == qfield["quote"], f"{skey}.qualifiers.{qkey} 切片不匹配"
        for cand in side.get("candidates") or []:
            s, e = cand["start"], cand["end"]
            assert 0 <= s < e <= len(snip), f"{skey}.cand 越界"
            assert snip[s:e] == cand["quote"], f"{skey}.cand 切片不匹配"


def _seed_api_task(tmp_path, *, focus_terms, left_doc: str, right_doc: str):
    conn = db.connect(tmp_path / "beta31.db")
    db.init_db(conn)
    lib_dir = tmp_path / "docs"
    lib_dir.mkdir(parents=True, exist_ok=True)
    (lib_dir / "左文件.md").write_text(left_doc, encoding="utf-8")
    (lib_dir / "右文件.md").write_text(right_doc, encoding="utf-8")

    sid = store.add_source(conn, lib_dir, label="Beta31测试库")["source_id"]
    scanner.scan_source(conn, sid)
    indexer.index_pending(conn, sid, ignore_budget=True)

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)

    cands = client.post(
        "/api/personal-agent/candidates",
        json={"goal": "核对材料指标", "hard_constraints": focus_terms, "source_id": sid},
    ).json()
    l_ev = next(e for e in cands["evidence"] if e["name"] == "左文件.md" and e["ref"])
    r_ev = next(e for e in cands["evidence"] if e["name"] == "右文件.md" and e["ref"])
    saved = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": "核对材料指标",
            "source_id": sid,
            "hard_constraints": focus_terms,
            "progress": "已入库两份原文",
            "next_step": "验证接口对照",
            "references": [l_ev["ref"], r_ev["ref"]],
        },
    ).json()
    return conn, client, saved["task_id"], l_ev["ref"], r_ev["ref"]


def test_real_pg_api_e2e_for_d01_d04_d07_and_d19(tmp_path):
    """D01 / D04 / D07 / D19 通过真实文档入库、检查点保存与 POST /api/personal-agent/compare 端到端验证。"""
    # 1. D01 + D07 同库多文档（连续运行 vs 响应时间 -> scope_different；不取代旧版 -> 不触发 version_evolution）
    conn, client, tid, lref, rref = _seed_api_task(
        tmp_path / "t1",
        focus_terms=["连续运行", "响应时间"],
        left_doc="# 甲方规范\n2025 年设备 A 连续运行至少 96 小时。",
        right_doc="# 乙方响应\n本说明不取代旧版。2025 年设备 A 响应时间最多 2 小时。",
    )
    try:
        before = conn.execute("SELECT updated_at, revision FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        resp = client.post(
            "/api/personal-agent/compare",
            json={"task_id": tid, "base_revision": 1, "left_ref": lref, "right_ref": rref, "focus": "连续运行时间"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        _assert_spans_exact(body)
        assert body["assessment"]["status"] == "scope_different"
        assert body["assessment"]["status"] != "possible_conflict"
        after = conn.execute("SELECT updated_at, revision FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        assert (after["updated_at"], after["revision"]) == (before["updated_at"], before["revision"])
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()

    # 2. D04 负数入库后端到端对比
    conn2, client2, tid2, lref2, rref2 = _seed_api_task(
        tmp_path / "t2",
        focus_terms=["增长率"],
        left_doc="# 上半年报告\n2025 年产品 A 增长率为 -5%。",
        right_doc="# 修正预测\n2025 年产品 A 增长率为 5%。",
    )
    try:
        resp2 = client2.post(
            "/api/personal-agent/compare",
            json={"task_id": tid2, "base_revision": 1, "left_ref": lref2, "right_ref": rref2, "focus": "增长率"},
        )
        assert resp2.status_code == 200, resp2.text
        body2 = resp2.json()
        _assert_spans_exact(body2)
        assert body2["assessment"]["status"] == "numeric_different"
        assert body2["left"]["value"] == "-5"
        assert "-" in body2["left"]["selected_span"]["quote"]
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn2.close()

    # 3. D07 + 72 vs 96 入库端到端（不取代旧版不误触发版本演进）
    conn3, client3, tid3, lref3, rref3 = _seed_api_task(
        tmp_path / "t3",
        focus_terms=["连续运行"],
        left_doc="# 招标书\n2025 年设备 A 连续运行至少 72 小时。",
        right_doc="# 澄清函\n本说明不取代旧版。2025 年设备 A 连续运行至少 96 小时。",
    )
    try:
        resp3 = client3.post(
            "/api/personal-agent/compare",
            json={"task_id": tid3, "base_revision": 1, "left_ref": lref3, "right_ref": rref3, "focus": "连续运行"},
        )
        assert resp3.status_code == 200
        body3 = resp3.json()
        _assert_spans_exact(body3)
        assert body3["assessment"]["status"] == "numeric_different"
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn3.close()

    # 4. D19 多期手选入库端到端：needs_selection -> left_span 选中 72 小时 -> 绑定 2025 年且一致
    conn4, client4, tid4, lref4, rref4 = _seed_api_task(
        tmp_path / "t4",
        focus_terms=["连续运行"],
        left_doc="# 历史合集\n2024 年设备 A 连续运行 48 小时；2025 年设备 A 连续运行 72 小时。",
        right_doc="# 新版要求\n2025 年设备 A 连续运行 72 小时。",
    )
    try:
        first = client4.post(
            "/api/personal-agent/compare",
            json={"task_id": tid4, "base_revision": 1, "left_ref": lref4, "right_ref": rref4, "focus": "连续运行"},
        )
        assert first.status_code == 200
        first_json = first.json()
        assert first_json["assessment"]["status"] == "needs_selection"
        c72 = next(c for c in first_json["left"]["candidates"] if c["value"] == "72")

        chosen = client4.post(
            "/api/personal-agent/compare",
            json={
                "task_id": tid4,
                "base_revision": 1,
                "left_ref": lref4,
                "right_ref": rref4,
                "focus": "连续运行",
                "left_span": {"start": c72["start"], "end": c72["end"]},
            },
        )
        assert chosen.status_code == 200, chosen.text
        chosen_json = chosen.json()
        _assert_spans_exact(chosen_json)
        assert chosen_json["assessment"]["status"] == "numeric_consistent"
        assert chosen_json["left"]["time_scope"]["value"] == "2025年"
        assert conn4.execute("SELECT revision FROM pa_tasks WHERE task_id = ?", (tid4,)).fetchone()[0] == 1
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn4.close()


def test_swap_symmetry_signed_units_and_version_anti_examples():
    """验证左右交换对称性、正负区间、未支持单位、版本演进反例以及 Emoji/无关年份隔离。"""
    # 左右交换对称性：不论先后，结论冲突/差异/范围不同保持对称不变
    sym_pairs = [
        ("连续运行", "2025 年设备 A 连续运行至少 96 小时。", "2025 年设备 A 连续运行最多 72 小时。", "possible_conflict"),
        ("连续运行", "2025 年设备 A 连续运行至少 96 小时。", "2025 年设备 A 响应时间最多 2 小时。", "scope_different"),
        ("准确率", "2025 年系统 A 准确率为 95%。", "2025 年系统 A 合格率为 95%。", "scope_different"),
        ("连续运行", "2025 年初验，设备 A 连续运行至少 96 小时。", "2025 年终验，设备 A 连续运行最多 72 小时。", "scope_different"),
        ("响应时间", "2025 年设备 A 平均响应时间 96 分钟。", "2025 年设备 A 响应时间 72 分钟。", "insufficient_data"),
        ("连续运行", "2025 年设备 A 连续运行至少 1.5 小时。", "2025 年设备 A 连续运行至少 90 分钟。", "numeric_consistent"),
    ]
    for focus, ltxt, rtxt, expected_status in sym_pairs:
        res_lr = pa_compare.analyze_excerpts(_mock_item(ltxt, "l"), _mock_item(rtxt, "r"), focus=focus)
        res_rl = pa_compare.analyze_excerpts(_mock_item(rtxt, "l"), _mock_item(ltxt, "r"), focus=focus)
        _assert_spans_exact(res_lr)
        _assert_spans_exact(res_rl)
        assert res_lr["assessment"]["status"] == expected_status
        assert res_rl["assessment"]["status"] == expected_status

    # 正负区间、零值、千分位小数、Emoji 前缀偏移与未支持科学单位
    r_neg_range = pa_compare.analyze_excerpts(
        _mock_item("2025 年冷库环境温度要求 -5 至 -2 ℃。", "l"),
        _mock_item("2025 年冷库环境温度要求 -5 至 2 ℃。", "r"),
        focus="温度",
    )
    _assert_spans_exact(r_neg_range)
    assert r_neg_range["left"]["value"] == "-5"
    assert r_neg_range["left"]["range_high"] == "-2"
    assert r_neg_range["assessment"]["status"] == "numeric_different"

    r_neg_dec = pa_compare.analyze_excerpts(
        _mock_item("🔬2025 年样本增长率为 -0.5%。", "l"),
        _mock_item("2025 年样本增长率为 0%。", "r"),
        focus="增长率",
    )
    _assert_spans_exact(r_neg_dec)
    assert r_neg_dec["left"]["value"] == "-0.5"
    assert r_neg_dec["right"]["value"] == "0"
    assert r_neg_dec["assessment"]["status"] == "numeric_different"

    r_comma = pa_compare.analyze_excerpts(
        _mock_item("2025 年设备 A 采购预算 1,200.50 元（含税）。", "l"),
        _mock_item("2025 年设备 A 采购预算 0.12005 万元（含税）。", "r"),
        focus="采购预算",
    )
    _assert_spans_exact(r_comma)
    assert r_comma["assessment"]["status"] == "numeric_consistent"

    # 存储容量：十进制 TB == 1000 GB；二进制 TiB != 十进制 TB；大小写 Gb (bit) != GB (byte)
    r_tb_gb = pa_compare.analyze_excerpts(
        _mock_item("2025 年服务器存储容量为 1.5 TB。", "l"),
        _mock_item("2025 年服务器存储容量为 1500 GB。", "r"),
        focus="存储容量",
    )
    assert r_tb_gb["assessment"]["status"] == "numeric_consistent"

    r_tb_tib = pa_compare.analyze_excerpts(
        _mock_item("2025 年服务器存储容量为 1 TB。", "l"),
        _mock_item("2025 年服务器存储容量为 1 TiB。", "r"),
        focus="存储容量",
    )
    assert r_tb_tib["assessment"]["status"] == "insufficient_data"

    r_gb_bits = pa_compare.analyze_excerpts(
        _mock_item("2025 年系统存储容量为 100 GB。", "l"),
        _mock_item("2025 年系统存储容量为 100 Gb。", "r"),
        focus="存储容量",
    )
    assert r_gb_bits["assessment"]["status"] == "insufficient_data"

    # 不支持单位（kWh vs MJ）严禁当成无单位 1 判相等
    r_unsupported = pa_compare.analyze_excerpts(
        _mock_item("2025 年设备 A 能耗为 1 kWh。", "l"),
        _mock_item("2025 年设备 A 能耗为 1 MJ。", "r"),
        focus="能耗",
    )
    assert r_unsupported["assessment"]["status"] == "insufficient_data"

    # 插入无关前序句子的年份不影响所选数字的年份绑定
    l_extra_year = "2020 年立项预算 30 万元；2025 年设备 A 连续运行至少 72 小时。"
    r_clean_year = "2025 年设备 A 连续运行至少 4320 分钟。"
    first = pa_compare.analyze_excerpts(_mock_item(l_extra_year, "l"), _mock_item(r_clean_year, "r"), focus="连续运行")
    assert first["assessment"]["status"] == "numeric_consistent"
    assert first["left"]["time_scope"]["value"] == "2025年"

    # 版本反例（替代材料 / 旧版仍有效 / 拟废止 / 如新规替代 / 取代其他设备规范）均不得判 version_evolution
    anti_texts = [
        "2025 年设备 A 连续运行至少 96 小时，现场配备替代材料。",
        "本文件提及旧版仍有效，2025 年设备 A 连续运行至少 96 小时。",
        "2025 年计划拟废止旧版，现阶段设备 A 连续运行至少 96 小时。",
        "如新规替代旧版前，2025 年设备 A 连续运行至少 96 小时。",
        "本规范仅取代其他设备规范，2025 年设备 A 连续运行至少 96 小时。",
    ]
    for anti in anti_texts:
        res_anti = pa_compare.analyze_excerpts(
            _mock_item("2025 年设备 A 连续运行至少 72 小时。", "l"),
            _mock_item(anti, "r"),
            focus="连续运行",
        )
        assert res_anti["assessment"]["status"] == "numeric_different", f"误判版本演进: {anti}"


# ==============================================================================
# 独立冻结盲测集（14 对未参与规则微调的合成自然表达，先定预期后统一评测与错误归类）
# 领域覆盖：办公采购、科研实验、工程技术（均标明为人工构造合成样本）
# ==============================================================================
BLIND_SYNTHETIC_CASES: list[tuple[str, str, str, str, str, set[str]]] = [
    ("B01", "办公采购", "交付周期", "2025 年系统甲要求交付周期不超过 15 个工作日。", "2025 年系统甲要求交付周期不超过 15 个自然日。", {"scope_different"}),
    ("B02", "办公采购", "采购预算", "2025 年项目预算为 25 万元（未税）。", "2025 年项目预算为 250,000 元（含税）。", {"scope_different"}),
    ("B03", "办公采购", "质保期", "合同规定设备 X1 质保期不少于 36 个月。", "招标书要求设备 X1 质保期至少 24 个月。", {"numeric_different"}),
    ("B04", "办公采购", "故障恢复时间", "2025 年核心系统必须保障故障恢复时间不超过 30 分钟。", "2025 年核心系统规定连续运行时长至少 72 小时。", {"scope_different"}),
    ("B05", "科研实验", "召回率", "2024 年全样本下模型 M1 召回率为 88.5%。", "2024 年西部子样本下模型 M1 召回率为 79.0%。", {"scope_different"}),
    ("B06", "科研实验", "准确率", "2025 年测试中，方案 A 精确率达 92%。", "2025 年测试中，方案 A 误报率低于 5%。", {"scope_different"}),
    ("B07", "科研实验", "环境温度", "2025 年冷储区环境温度上限为 -15 ℃。", "2025 年冷储区环境温度下限为 -10 ℃。", {"possible_conflict"}),
    ("B08", "科研实验", "功率", "实验装置 Q1 额定功率为 1.2 千瓦时。", "实验装置 Q1 额定功率为 1200 焦耳。", {"insufficient_data"}),
    ("B09", "工程技术", "载荷", "2025 年现场验收，机组 Y2 最大载荷不得低于 2.5 吨。", "2025 年现场验收，机组 Y2 载荷上限为 2,000 千克。", {"possible_conflict"}),
    ("B10", "工程技术", "内存容量", "2025 年节点 A 内存容量至少 1024 GiB。", "2025 年节点 A 内存容量至少 1 TiB。", {"numeric_consistent"}),
    ("B11", "工程技术", "验收时长", "2025 年设备 A 项目预算 120 万元（不含税）。", "2025 年设备 A 项目预算 110 万元（不含税）。", {"insufficient_data"}),
    ("B12", "工程技术", "连续运行", "2025 年复验阶段，设备 Z1 无需连续运行 48 小时。", "2025 年复验阶段，设备 Z1 必须连续运行至少 72 小时。", {"insufficient_data"}),
    ("B13", "工程技术", "延迟时间", "2025 年服务端 P95 接口延迟不超过 200 ms。", "2025 年服务端接口延迟不超过 150 ms。", {"insufficient_data"}),
    ("B14", "科研实验", "实施方向", "论文甲认为优先保证实验可复现性与流程透明。", "论文乙侧重探讨边缘场景下的样本偏差问题。", {"insufficient_data"}),
]


def test_frozen_independent_blind_set_and_error_categories():
    """在 14 对独立自然表达盲测样本上逐题验证，并统计七类错误分布。"""
    errors = {
        "false_conflict": [],
        "false_consistent": [],
        "false_version": [],
        "missed_conflict": [],
        "wrong_needs_selection": [],
        "unexpected_insufficient": [],
        "span_drift": [],
    }
    for bid, _domain, focus, ltxt, rtxt, allowed in BLIND_SYNTHETIC_CASES:
        res = pa_compare.analyze_excerpts(_mock_item(ltxt, "l"), _mock_item(rtxt, "r"), focus=focus)
        try:
            _assert_spans_exact(res)
        except AssertionError:
            errors["span_drift"].append(bid)
        actual = res["assessment"]["status"]
        if actual not in allowed:
            if actual == "possible_conflict":
                errors["false_conflict"].append(bid)
            elif actual == "numeric_consistent":
                errors["false_consistent"].append(bid)
            elif actual == "version_evolution":
                errors["false_version"].append(bid)
            elif "possible_conflict" in allowed:
                errors["missed_conflict"].append(bid)
            elif actual == "needs_selection":
                errors["wrong_needs_selection"].append(bid)
            else:
                errors["unexpected_insufficient"].append(bid)
        assert actual in allowed, f"{bid} 预期 {allowed}，实际 {actual}: {res['assessment']['summary']}"

    assert all(len(v) == 0 for v in errors.values()), f"盲测错误分类统计非零: {errors}"

    # 补充复核集合（验证无空格设施实体、负温度区间冲突及科学单位护栏未过拟合）
    followup_cases = [
        ("F01", "环境温度", "2025年试验区环境温度不超过-10℃。", "2025年试验区环境温度不低于-5℃。", {"possible_conflict"}),
        ("F02", "响应时间", "2025年机房接口延迟P99为40ms。", "2025年机房接口延迟40ms。", {"insufficient_data"}),
        ("F03", "增长率", "2025年项目A增幅为2个百分点。", "2025年项目A增幅为2%。", {"scope_different"}),
        ("F04", "噪声", "2025年车间噪声不超过65分贝。", "2025年车间噪声不超过60分贝。", {"insufficient_data"}),
    ]
    for fid, focus, ltxt, rtxt, allowed in followup_cases:
        res = pa_compare.analyze_excerpts(_mock_item(ltxt, "l"), _mock_item(rtxt, "r"), focus=focus)
        _assert_spans_exact(res)
        assert res["assessment"]["status"] in allowed, f"{fid} 预期 {allowed}，实际 {res['assessment']['status']}"
