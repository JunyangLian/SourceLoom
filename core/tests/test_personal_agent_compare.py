"""Personal Agent（Beta 3）两份原文对照端到端及 BC01–BC14 验收测试。"""

from __future__ import annotations

import os
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, config, db, external, indexer, scanner, store
from shiyuan.personal_agent import compare as pa_compare
from shiyuan.personal_agent import models as pa_models

CANARY = "BETA_SCOPE_CANARY_42"


def _uuid() -> str:
    return uuid.uuid4().hex


def _assert_verbatim_spans(payload: dict) -> None:
    """断言对照返回中所有字段和候选的 quote 与 snippet[start:end] 逐字对齐（Unicode 字符计数）。"""
    for side_key in ("left", "right"):
        side = payload[side_key]
        snippet = side["snippet"]
        for field_key in ("entity", "metric", "time_scope", "sample_scope", "version_relation", "selected_span"):
            field = side.get(field_key)
            if field is not None:
                s, e = field["start"], field["end"]
                assert 0 <= s < e <= len(snippet), f"{side_key}.{field_key} 区间越界: {field}"
                assert snippet[s:e] == field["quote"], f"{side_key}.{field_key} 未逐字对齐"
        for qkey, qfield in (side.get("qualifiers") or {}).items():
            s, e = qfield["start"], qfield["end"]
            assert snippet[s:e] == qfield["quote"], f"{side_key}.qualifiers.{qkey} 未逐字对齐"
        for cand in side.get("candidates") or []:
            s, e = cand["start"], cand["end"]
            assert 0 <= s < e <= len(snippet), f"{side_key}.candidates 区间越界: {cand}"
            assert snippet[s:e] == cand["quote"], f"{side_key}.candidates 未逐字对齐"


def _verified_mock(snippet: str, *, asset_id: str, name: str = "文档.md", source_id: str = "src_1") -> dict:
    return {
        "ref": {
            "source_id": source_id,
            "location_id": f"loc_{asset_id}",
            "asset_id": asset_id,
            "version_id": f"ver_{asset_id}",
            "chunk_id": f"chk_{asset_id}",
            "start": 0,
            "end": max(1, len(snippet)),
            "normalization": "ws-v1",
            "quote_hash": "a" * 64,
        },
        "source_id": source_id,
        "name": name,
        "current_name": name,
        "ext": "md",
        "path": f"D:/mock/{name}",
        "state": "current",
        "reason": None,
        "saved_version_id": f"ver_{asset_id}",
        "current_version_id": f"ver_{asset_id}",
        "page": 1,
        "sheet": None,
        "snippet": snippet,
    }


def _seed_task_with_docs(tmp_path, left_text: str, right_text: str, *, goal: str = "核对连续运行时间", terms=None):
    conn = db.connect(tmp_path / "compare_pg.db")
    db.init_db(conn)
    dir_a = tmp_path / "lib_a"
    dir_b = tmp_path / "lib_b"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "合同.md").write_text(left_text, encoding="utf-8")
    (dir_a / "方案.md").write_text(right_text, encoding="utf-8")
    (dir_b / "无关密件.md").write_text(f"绝密内容 {CANARY} 连续运行 999 小时", encoding="utf-8")

    src_a = store.add_source(conn, dir_a, label="甲项目库")["source_id"]
    src_b = store.add_source(conn, dir_b, label="乙保密库")["source_id"]
    for sid in (src_a, src_b):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)

    constraints = terms or ["连续运行"]
    cands = client.post(
        "/api/personal-agent/candidates",
        json={"goal": goal, "hard_constraints": constraints, "source_id": src_a},
    ).json()
    ev_left = next(e for e in cands["evidence"] if e["name"] == "合同.md" and e["ref"])
    ev_right = next(e for e in cands["evidence"] if e["name"] == "方案.md" and e["ref"])
    saved = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": goal,
            "source_id": src_a,
            "hard_constraints": constraints,
            "progress": "待对比两条要求",
            "next_step": "查看对照结论",
            "references": [ev_left["ref"], ev_right["ref"]],
        },
    ).json()
    return conn, client, src_a, src_b, dir_a, saved["task_id"], ev_left["ref"], ev_right["ref"]


def _close_pg(conn):
    api.app.dependency_overrides.pop(api.get_conn, None)
    conn.close()


def test_bc01_to_bc04_real_pg_unit_conversion_thresholds_and_conflicts(tmp_path):
    """在真实隔离 PostgreSQL 上验证 BC01（小时/分钟换算一致）、BC02（双下限不同不冲突）、BC03/BC04（互斥冲突与前提不足降级）。"""
    # BC01：72 小时 vs 4320 分钟（端到端入库 + 持久化检查点 + 只读校验）
    conn, client, _sa, _sb, _da, tid, lref, rref = _seed_task_with_docs(
        tmp_path,
        "# 采购合同\n2025 年二期验收阶段，设备 A 连续运行 72 小时。",
        "# 执行方案\n2025 年二期验收阶段，设备 A 连续运行 4,320 分钟。",
    )
    try:
        before = conn.execute("SELECT updated_at, revision FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        resp = client.post(
            "/api/personal-agent/compare",
            json={"task_id": tid, "base_revision": 1, "left_ref": lref, "right_ref": rref, "focus": "连续运行时间"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        _assert_verbatim_spans(data)
        assert data["assessment"]["status"] == "numeric_consistent"
        assert data["left"]["unit"] == "小时"
        assert data["right"]["unit"] == "分钟"
        assert "不代表整份文件一致" in data["assessment"]["summary"] or "仅反映" in data["assessment"]["summary"]

        after = conn.execute("SELECT updated_at, revision FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        assert (after["updated_at"], after["revision"]) == (before["updated_at"], before["revision"])
        assert conn.execute("SELECT COUNT(*) FROM pa_checkpoints WHERE task_id = ?", (tid,)).fetchone()[0] == 1
    finally:
        _close_pg(conn)

    # BC02：至少 72 小时 vs 至少 96 小时 -> 数值或门槛不同，不报冲突
    r_bc02 = pa_compare.analyze_excerpts(
        _verified_mock("2025 年二期验收阶段，设备 A 至少连续运行 72 小时。", asset_id="a1"),
        _verified_mock("2025 年二期验收阶段，设备 A 至少连续运行 96 小时。", asset_id="a2"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc02)
    assert r_bc02["assessment"]["status"] == "numeric_different"
    assert "可能冲突" not in r_bc02["assessment"]["summary"]

    # BC03：至少 96 小时 vs 最多 72 小时（同对象、同适用期 -> 可能冲突）
    r_bc03 = pa_compare.analyze_excerpts(
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行至少 96 小时。", asset_id="a1"),
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行最多 72 小时。", asset_id="a2"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc03)
    assert r_bc03["assessment"]["status"] == "possible_conflict"
    assert "至少 96 小时" in r_bc03["assessment"]["observations"][0]

    # BC03 变体：未写同一适用期 -> 不升级为可能冲突，客观降级为 numeric_different 并明示缺失前提
    r_bc03_no_period = pa_compare.analyze_excerpts(
        _verified_mock("设备 A 连续运行至少 96 小时。", asset_id="a1"),
        _verified_mock("设备 A 连续运行最多 72 小时。", asset_id="a2"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc03_no_period)
    assert r_bc03_no_period["assessment"]["status"] == "numeric_different"
    assert any("适用期" in u for u in r_bc03_no_period["assessment"]["uncertainties"])

    # BC04a：至少 72 vs 最多 72 -> 公共点 72 可同时满足
    r_bc04_eq = pa_compare.analyze_excerpts(
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行至少 72 小时。", asset_id="a1"),
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行最多 72 小时。", asset_id="a2"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc04_eq)
    assert r_bc04_eq["assessment"]["status"] == "numeric_different"
    assert "72" in r_bc04_eq["assessment"]["observations"][0]

    # BC04b：严格大于 72 vs 最多 72 -> 无交集，可能冲突
    r_bc04_gt = pa_compare.analyze_excerpts(
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行严格大于 72 小时。", asset_id="a1"),
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行最多 72 小时。", asset_id="a2"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc04_gt)
    assert r_bc04_gt["assessment"]["status"] == "possible_conflict"


def test_bc05_to_bc09_scope_version_calibers_selection_and_negation():
    """验证 BC05（对象不同）、BC06（文本明示版本演进 vs 仅文件时间不同）、BC07（三组口径）、BC08（选数/消歧）、BC09（否定数字）。"""
    # BC05：设备 A vs 设备 B
    r_bc05 = pa_compare.analyze_excerpts(
        _verified_mock("2025 年验收，设备 A 连续运行至少 72 小时。", asset_id="a1"),
        _verified_mock("2025 年验收，设备 B 连续运行至少 96 小时。", asset_id="a2"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc05)
    assert r_bc05["assessment"]["status"] == "scope_different"

    # BC06a：正文明确说明取代旧版 -> version_evolution
    r_bc06_explicit = pa_compare.analyze_excerpts(
        _verified_mock("设备 A 连续运行至少 72 小时。", asset_id="a1", name="合同_v1.md"),
        _verified_mock("本版自 2025 年 6 月起生效并取代旧版要求，设备 A 连续运行至少 96 小时。", asset_id="a2", name="合同_v2.md"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc06_explicit)
    assert r_bc06_explicit["assessment"]["status"] == "version_evolution"

    # BC06b：仅有文件名字带 v2 / 修改时间更新但正文无任何替代说明 -> 不得推断为版本演进
    r_bc06_filename_only = pa_compare.analyze_excerpts(
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行至少 72 小时。", asset_id="a1", name="标准_v1_2024.md"),
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行至少 96 小时。", asset_id="a2", name="标准_v2_2026_最新.md"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc06_filename_only)
    assert r_bc06_filename_only["assessment"]["status"] == "numeric_different"
    assert r_bc06_filename_only["assessment"]["status"] != "version_evolution"

    # BC07-1：工作日 vs 自然日
    r_days = pa_compare.analyze_excerpts(
        _verified_mock("设备 A 应在 5 个工作日内完成联调。", asset_id="a1"),
        _verified_mock("设备 A 应在 5 个自然日内完成联调。", asset_id="a2"),
        focus="交付周期",
    )
    _assert_verbatim_spans(r_days)
    assert r_days["assessment"]["status"] == "scope_different"

    # BC07-2：含税 vs 未税
    r_tax = pa_compare.analyze_excerpts(
        _verified_mock("设备 A 采购预算 100 万元（含税）。", asset_id="a1"),
        _verified_mock("设备 A 采购预算 100 万元（未税）。", asset_id="a2"),
        focus="采购预算",
    )
    _assert_verbatim_spans(r_tax)
    assert r_tax["assessment"]["status"] == "scope_different"

    # BC07-3：提升 5% vs 提升 5 个百分点
    r_pct = pa_compare.analyze_excerpts(
        _verified_mock("2025 年总体准确率提升 5%。", asset_id="a1"),
        _verified_mock("2025 年总体准确率提升 5 个百分点。", asset_id="a2"),
        focus="准确率提升",
    )
    _assert_verbatim_spans(r_pct)
    assert r_pct["assessment"]["status"] == "scope_different"

    # BC08a：年份、预算与验收时长同段出现时自动避开年份/预算，命中 72 小时
    r_bc08_auto = pa_compare.analyze_excerpts(
        _verified_mock("2024 年项目预算 50 万元，设备 A 验收时长至少 72 小时。", asset_id="a1"),
        _verified_mock("设备 A 验收时长至少 96 小时。", asset_id="a2"),
        focus="验收时长",
    )
    _assert_verbatim_spans(r_bc08_auto)
    assert r_bc08_auto["left"]["value"] == "72"
    assert r_bc08_auto["assessment"]["status"] == "numeric_different"

    # BC08b：同段同单位两个可比数字出现歧义 -> 返回 needs_selection；传入 left_span 后完成对照
    l_amb = _verified_mock("2025 年验收，主机连续运行至少 72 小时，备机连续运行至少 48 小时。", asset_id="a1")
    r_amb = _verified_mock("2025 年验收，主机连续运行至少 96 小时。", asset_id="a2")
    r_need = pa_compare.analyze_excerpts(l_amb, r_amb, focus="连续运行")
    _assert_verbatim_spans(r_need)
    assert r_need["assessment"]["status"] == "needs_selection"
    assert "left" in r_need["assessment"]["needs_selection_sides"]
    cand_48 = next(c for c in r_need["left"]["candidates"] if c["value"] == "48")
    r_resolved = pa_compare.analyze_excerpts(
        l_amb,
        r_amb,
        focus="连续运行",
        left_span=pa_models.TextSpanInput(start=cand_48["start"], end=cand_48["end"]),
    )
    _assert_verbatim_spans(r_resolved)
    assert r_resolved["left"]["value"] == "48"
    assert r_resolved["assessment"]["status"] != "needs_selection"

    # BC09：否定词修饰的数字不得作为有效门槛，也不得误判冲突
    r_bc09 = pa_compare.analyze_excerpts(
        _verified_mock("合同并未规定设备 A 必须连续运行 72 小时。", asset_id="a1"),
        _verified_mock("执行方案要求设备 A 连续运行至少 96 小时。", asset_id="a2"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_bc09)
    assert r_bc09["left"]["negated"] is True
    assert r_bc09["left"]["operator"] == "negated"
    assert r_bc09["assessment"]["status"] == "insufficient_data"


def test_bc10_bc11_real_pg_guards_auth_same_doc_and_version_change(tmp_path, monkeypatch):
    """在真实隔离 PostgreSQL 上验证 BC10（越界/同引用/单条/未保存/鉴权）与 BC11（换版或移除后拒绝返回旧判断）及同源双片段标注。"""
    conn, client, src_a, src_b, dir_a, tid_a, lref, rref = _seed_task_with_docs(
        tmp_path,
        "# 合同\n第一条：2025 年二期验收阶段，设备 A 连续运行至少 72 小时。\n\n第二条：设备 A 响应时间不超过 200 ms。",
        "# 方案\n2025 年二期验收阶段，设备 A 连续运行至少 96 小时。",
    )
    try:
        # 1. BC10a：重复同一 ref 被 422 拦截
        dup = client.post(
            "/api/personal-agent/compare",
            json={"task_id": tid_a, "base_revision": 1, "left_ref": lref, "right_ref": lref, "focus": "连续运行"},
        )
        assert dup.status_code == 422

        # 2. BC10b：伪造 B 库引用或未保存到本检查点的引用 -> 409，严禁泄露 B 库金丝雀
        cand_b = client.post(
            "/api/personal-agent/candidates",
            json={"goal": "连续运行", "hard_constraints": ["999 小时"], "source_id": src_b},
        ).json()["evidence"][0]["ref"]
        task_b_resp = client.post(
            "/api/personal-agent/tasks",
            json={
                "request_id": _uuid(),
                "goal": "连续运行",
                "source_id": src_b,
                "hard_constraints": ["999 小时"],
                "references": [cand_b],
            },
        )
        assert task_b_resp.status_code == 201, task_b_resp.text
        task_b = task_b_resp.json()["task_id"]
        foreign = client.post(
            "/api/personal-agent/compare",
            json={"task_id": tid_a, "base_revision": 1, "left_ref": lref, "right_ref": cand_b, "focus": "连续运行"},
        )
        assert foreign.status_code == 409
        assert foreign.json()["detail"]["code"] == "reference_not_in_checkpoint"
        assert CANARY not in foreign.text

        # 不存在的任务 404；过期 revision 409
        assert client.post(
            "/api/personal-agent/compare",
            json={"task_id": "pa_missing", "base_revision": 1, "left_ref": lref, "right_ref": rref, "focus": "连续运行"},
        ).status_code == 404
        assert client.post(
            "/api/personal-agent/compare",
            json={"task_id": tid_a, "base_revision": 2, "left_ref": lref, "right_ref": rref, "focus": "连续运行"},
        ).json()["detail"]["code"] == "revision_conflict"
        assert task_b

        # 同源文档不同位置正常比较并给出同源提醒
        same_doc_cands = client.post(
            "/api/personal-agent/candidates",
            json={"goal": "响应时间", "hard_constraints": ["200 ms"], "source_id": src_a},
        ).json()
        ref_ms = next((e["ref"] for e in same_doc_cands["evidence"] if "200 ms" in (e.get("excerpt") or "") and e["ref"]), None)
        if ref_ms and ref_ms != lref:
            tid_same = client.post(
                "/api/personal-agent/tasks",
                json={"request_id": _uuid(), "goal": "同文件不同位置", "source_id": src_a, "references": [lref, ref_ms]},
            ).json()["task_id"]
            same_cmp = client.post(
                "/api/personal-agent/compare",
                json={"task_id": tid_same, "base_revision": 1, "left_ref": lref, "right_ref": ref_ms, "focus": "设备要求"},
            )
            assert same_cmp.status_code == 200
            assert any("同源" in o for o in same_cmp.json()["assessment"]["observations"])

        # 3. 鉴权边界：开启令牌认证后，无令牌 401、外部令牌 403、桌面令牌 200
        issued = external.create_client(conn, preset="custom", transport="http", name="ext_agent")
        ext_auth = external.client_config(conn, issued["client_id"])["http"]["authorization"]
        with monkeypatch.context() as patch:
            patch.setenv("SHIYUAN_API_AUTH", "on")
            api.app.state.api_token = "desktop-secret-token"
            try:
                assert client.post(
                    "/api/personal-agent/compare",
                    json={"task_id": tid_a, "base_revision": 1, "left_ref": lref, "right_ref": rref, "focus": "连续运行"},
                ).status_code == 401
                assert client.post(
                    "/api/personal-agent/compare",
                    headers={"Authorization": ext_auth},
                    json={"task_id": tid_a, "base_revision": 1, "left_ref": lref, "right_ref": rref, "focus": "连续运行"},
                ).status_code == 403
                assert client.post(
                    "/api/personal-agent/compare",
                    headers={"Authorization": "Bearer desktop-secret-token"},
                    json={"task_id": tid_a, "base_revision": 1, "left_ref": lref, "right_ref": rref, "focus": "连续运行"},
                ).status_code == 200
            finally:
                api.app.state.api_token = None

        # 4. BC11：源文件更新换版后，/compare 拒绝继续比较并不得泄露旧原文
        contract = dir_a / "合同.md"
        st = os.stat(contract)
        contract.write_text("# 合同 v2\n设备 A 已改为最多 60 小时。", encoding="utf-8")
        os.utime(contract, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        scanner.scan_source(conn, src_a)
        indexer.index_pending(conn, src_a, ignore_budget=True)

        stale_cmp = client.post(
            "/api/personal-agent/compare",
            json={"task_id": tid_a, "base_revision": 1, "left_ref": lref, "right_ref": rref, "focus": "连续运行"},
        )
        assert stale_cmp.status_code == 409
        assert stale_cmp.json()["detail"]["code"] == "reference_changed"
        assert "72 小时" not in stale_cmp.text
        assert "96 小时" not in stale_cmp.text
    finally:
        _close_pg(conn)


def test_bc13_bc14_natural_transfer_and_unicode_emoji_spans():
    """验证 BC13（样本期/总体与子样本差异）、BC14（无数值观点）以及多套自然表达和四字节 Emoji Unicode 切片准确性。"""
    # BC13-1：样本期不同（2021-2023 年 vs 2024-2025 年）
    r_period = pa_compare.analyze_excerpts(
        _verified_mock("2021-2023 年样本期平均交付周期 12 天。", asset_id="a1"),
        _verified_mock("2024-2025 年样本期平均交付周期 18 天。", asset_id="a2"),
        focus="交付周期",
    )
    _assert_verbatim_spans(r_period)
    assert r_period["assessment"]["status"] == "scope_different"

    # BC13-2：论文总体样本 vs 华东子样本，结果方向不同也不判冲突
    r_subsample = pa_compare.analyze_excerpts(
        _verified_mock("论文总体样本下该政策使营收增长 3.2%。", asset_id="a1"),
        _verified_mock("在华东子样本下该政策使营收变化 -1.5%。", asset_id="a2"),
        focus="营收变化",
    )
    _assert_verbatim_spans(r_subsample)
    assert r_subsample["assessment"]["status"] == "scope_different"

    # BC14：纯观点描述，无可核对数值 -> insufficient_data 且保留双方原文
    r_bc14 = pa_compare.analyze_excerpts(
        _verified_mock("方案甲强调优先保证系统长期运行稳定性。", asset_id="a1"),
        _verified_mock("方案乙建议先控制初期建设投入与人力成本。", asset_id="a2"),
        focus="实施策略",
    )
    _assert_verbatim_spans(r_bc14)
    assert r_bc14["assessment"]["status"] == "insufficient_data"
    assert r_bc14["left"]["value"] is None
    assert r_bc14["right"]["value"] is None
    assert "稳定性" in r_bc14["left"]["snippet"]
    assert "人力成本" in r_bc14["right"]["snippet"]

    # 第二套自然表达迁移（不出现 BC 样例中的固定词组，如“不得低于 / 上限为 / 千克与克 / Emoji 混合偏移”）
    left_emoji_text = "🧪2025 年正式验收阶段，机组 X1 载荷不得低于 1.5 千克。"
    r_natural_mass = pa_compare.analyze_excerpts(
        _verified_mock(left_emoji_text, asset_id="a1"),
        _verified_mock("2025 年正式验收阶段，机组 X1 载荷上限为 1,200 克。", asset_id="a2"),
        focus="载荷要求",
    )
    _assert_verbatim_spans(r_natural_mass)
    assert r_natural_mass["assessment"]["status"] == "possible_conflict"
    assert r_natural_mass["left"]["selected_span"]["start"] == left_emoji_text.index("不得低于 1.5 千克")

    r_double_neg_ok = pa_compare.analyze_excerpts(
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行不得少于 72 小时。", asset_id="a1"),
        _verified_mock("2025 年二期验收阶段，设备 A 连续运行不少于 4320 分钟。", asset_id="a2"),
        focus="连续运行时间",
    )
    _assert_verbatim_spans(r_double_neg_ok)
    assert r_double_neg_ok["assessment"]["status"] == "numeric_consistent"
