"""Personal Agent（Beta 4）双方案决策矩阵、约束求交与历史复核测试（DA01–DA16）。"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from shiyuan import api, db, external, indexer, migrations, scanner, store, task_memory
from shiyuan.personal_agent import decision_rules


def _uuid() -> str:
    return uuid.uuid4().hex


def _ref_from_ev(ev: dict) -> dict:
    return dict(ev["ref"])


def _seed_procurement_library(tmp_path: Path, *, with_supplement: bool = False):
    conn = db.connect(tmp_path / "pa_beta4.db")
    db.init_db(conn)
    root = tmp_path / "docs"
    other = tmp_path / "other_secret"
    root.mkdir()
    other.mkdir()

    (root / "采购要求.md").write_text(
        "# 采购要求\n本次采购一套设备，交付地为南京。每套设备含税总价不超过 80 万元，签约后 20 个工作日内到货。\n",
        encoding="utf-8",
    )
    (root / "方案甲.md").write_text(
        "# 方案甲\n交付地为南京。每套设备含税总价 78 万元，签约后 25 个工作日到货。\n",
        encoding="utf-8",
    )
    (root / "方案乙.md").write_text(
        "# 方案乙\n交付地为南京。每套设备含税总价 79 万元，签约后 18 个自然日到货。\n",
        encoding="utf-8",
    )
    if with_supplement:
        (root / "乙方补充说明.md").write_text(
            "# 乙方补充说明\n本次报价对应南京交付。交货承诺修订为签约后 18 个工作日内到货。\n",
            encoding="utf-8",
        )
    (other / "外部秘密.md").write_text(
        "# 外部秘密\nBETA4_CANARY_999 每套设备含税总价 50 万元，签约后 5 个工作日内到货。\n",
        encoding="utf-8",
    )

    sid = store.add_source(conn, root, label="采购资料库")["source_id"]
    other_sid = store.add_source(conn, other, label="外部隔离库")["source_id"]
    for s in (sid, other_sid):
        scanner.scan_source(conn, s)
        indexer.index_pending(conn, s, ignore_budget=True)

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)

    cands = client.post(
        "/api/personal-agent/candidates",
        json={
            "goal": "选择设备采购方案",
            "hard_constraints": ["含税总价", "到货", "方案甲", "方案乙", "乙方补充说明"],
            "source_id": sid,
        },
    ).json()
    by_name = {e["name"]: e for e in cands["evidence"] if e["ref"]}
    refs = [_ref_from_ev(by_name[n]) for n in ("采购要求.md", "方案甲.md", "方案乙.md") if n in by_name]
    if with_supplement and "乙方补充说明.md" in by_name:
        refs.append(_ref_from_ev(by_name["乙方补充说明.md"]))

    saved = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": "选择设备采购方案",
            "source_id": sid,
            "hard_constraints": ["含税总价", "到货", "乙方补充说明"],
            "progress": "已整理两份候选方案报价",
            "next_step": "比较硬约束满足情况",
            "references": refs,
        },
    ).json()
    other_cands = client.post(
        "/api/personal-agent/candidates",
        json={"goal": "含税总价", "hard_constraints": ["含税总价"], "source_id": other_sid},
    ).json()
    foreign_ref = _ref_from_ev(other_cands["evidence"][0])
    return conn, client, sid, root, saved["task_id"], by_name, foreign_ref


def _close(conn):
    api.app.dependency_overrides.pop(api.get_conn, None)
    conn.close()


def _std_options():
    return [
        {"option_id": "A", "label": "方案甲", "qualitative_notes": ""},
        {"option_id": "B", "label": "方案乙", "qualitative_notes": ""},
    ]


def _std_constraints(tax_basis="included", scope_note="每套", start_event="签约后"):
    return [
        {
            "constraint_id": "c_price",
            "name": "含税总价",
            "kind": "amount",
            "operator": "<=",
            "value": "80",
            "unit": "万元",
            "tax_basis": tax_basis,
            "scope_note": scope_note,
            "source_mode": "user_defined",
        },
        {
            "constraint_id": "c_delivery",
            "name": "签约后到货",
            "kind": "duration",
            "operator": "<=",
            "value": "20",
            "unit": "工作日",
            "start_event": start_event,
            "source_mode": "user_defined",
        },
    ]


def _mock_verified(snippet: str, *, asset: str = "a1", name: str = "材料.md") -> dict:
    return {
        "ref": {
            "source_id": "src_1",
            "location_id": f"loc_{asset}",
            "asset_id": asset,
            "version_id": f"ver_{asset}",
            "chunk_id": f"chk_{asset}",
            "start": 0,
            "end": max(1, len(snippet)),
            "normalization": "ws-v1",
            "quote_hash": "d" * 64,
        },
        "name": name,
        "current_name": name,
        "saved_version_id": f"ver_{asset}",
        "page": 1,
        "sheet": None,
        "snippet": snippet,
    }


def test_schema_upgrade_12_to_13_preserves_tasks_and_legacy(tmp_path: Path, monkeypatch):
    """Schema 12 -> 13 幂等迁移，保留既有 Beta 任务与旧版 task_decisions。"""
    conn = db.connect(tmp_path / "upgrade_12_to_13.db")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(migrations, "MIGRATIONS", tuple(m for m in migrations.MIGRATIONS if m.version < 13))
            patch.setattr(db, "SCHEMA_VERSION", 12)
            db.init_db(conn)
            assert migrations.current_version(conn) == 12

            old_task = task_memory.save(conn, task_memory.SaveRequest(goal="旧版决策任务"))
            task_memory.append_decision(
                conn,
                old_task["task_id"],
                task_memory.DecisionRequest(revision=1, decision="旧结论", rationale="不能受迁移影响"),
            )
            tid = store.new_id("pa")
            conn.execute(
                "INSERT INTO pa_tasks (task_id, source_id, source_label, revision, created_at, updated_at)"
                " VALUES (?, NULL, '全部知识库', 1, '2026-12-16T00:00:00Z', '2026-12-16T00:00:00Z')",
                (tid,),
            )
            conn.execute(
                "INSERT INTO pa_checkpoints (task_id, revision, request_id, request_hash, goal, hard_constraints, progress, next_step, evidence_refs, saved_at)"
                " VALUES (?, 1, ?, 'h1', '老Beta2任务', '[]', '', '', '[]', '2026-12-16T00:00:00Z')",
                (tid, _uuid()),
            )
            conn.commit()

        expected = [m.version for m in migrations.MIGRATIONS if m.version >= 13]
        assert migrations.apply_all(conn) == expected
        assert migrations.apply_all(conn) == []
        assert migrations.current_version(conn) == db.SCHEMA_VERSION
        db.init_db(conn)
        assert migrations.current_version(conn) == db.SCHEMA_VERSION

        assert len(task_memory.resume(conn, old_task["task_id"])["decisions"]) == 1
        assert conn.execute("SELECT goal FROM pa_checkpoints WHERE task_id = ?", (tid,)).fetchone()["goal"] == "老Beta2任务"
    finally:
        conn.close()


def test_da01_and_da02_procurement_story_real_pg_e2e(tmp_path: Path):
    """DA01 采购首轮（甲价格满足交期不满足；乙价格满足交期待核实；无自动选中）与 DA02 确认乙方补充说明后乙符合已列条件。"""
    conn, client, sid, root, tid, by_name, _ = _seed_procurement_library(tmp_path)
    try:
        ref_a = _ref_from_ev(by_name["方案甲.md"])
        ref_b = _ref_from_ev(by_name["方案乙.md"])

        round1_bindings = [
            {"option_id": "A", "constraint_id": "c_price", "ref": ref_a, "confirmed": True},
            {"option_id": "A", "constraint_id": "c_delivery", "ref": ref_a, "confirmed": True},
            {"option_id": "B", "constraint_id": "c_price", "ref": ref_b, "confirmed": True},
            {"option_id": "B", "constraint_id": "c_delivery", "ref": ref_b, "confirmed": True},
        ]
        r1 = client.post(
            "/api/personal-agent/decisions/evaluate",
            json={
                "task_id": tid,
                "base_revision": 1,
                "question": "选择设备采购方案",
                "options": _std_options(),
                "constraints": _std_constraints(),
                "bindings": round1_bindings,
            },
        )
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        ev1 = b1["evaluation"]
        assert ev1["recommended_option"] is None
        cells1 = {(c["option_id"], c["constraint_id"]): c for c in ev1["cells"]}
        assert cells1[("A", "c_price")]["status"] == "pass"
        assert cells1[("A", "c_delivery")]["status"] == "fail"
        assert "超出 5 工作日" in cells1[("A", "c_delivery")]["reason"]
        assert cells1[("B", "c_price")]["status"] == "pass"
        assert cells1[("B", "c_delivery")]["status"] == "needs_verify"
        assert cells1[("B", "c_delivery")]["reason_code"] == "unit_caliber_mismatch"
        assert "自然日" in cells1[("B", "c_delivery")]["display_value"]
        assert len(ev1["open_questions"]) >= 1

        # DA02：用户放入乙方补充说明并保存进任务（revision 1 -> 2），仅更新乙方交期绑定
        (root / "乙方补充说明.md").write_text(
            "# 乙方补充说明\n本次报价对应南京交付。交货承诺修订为签约后 18 个工作日内到货。\n",
            encoding="utf-8",
        )
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)
        cands2 = client.post(
            "/api/personal-agent/candidates",
            json={"goal": "补充交期承诺", "hard_constraints": ["签约后到货", "乙方补充说明"], "source_id": sid},
        ).json()
        sup_ev = next(e for e in cands2["evidence"] if e["name"] == "乙方补充说明.md" and e["ref"])
        ref_sup = _ref_from_ev(sup_ev)

        upd = client.put(
            f"/api/personal-agent/tasks/{tid}",
            json={
                "request_id": _uuid(),
                "base_revision": 1,
                "goal": "选择设备采购方案",
                "hard_constraints": ["含税总价", "到货", "乙方补充说明"],
                "progress": "补充乙方工作日承诺",
                "next_step": "重新评估乙方案",
                "references": [_ref_from_ev(by_name["采购要求.md"]), ref_a, ref_b, ref_sup],
            },
        )
        assert upd.status_code == 200
        assert upd.json()["revision"] == 2

        round2_bindings = [
            {"option_id": "A", "constraint_id": "c_price", "ref": ref_a, "confirmed": True},
            {"option_id": "A", "constraint_id": "c_delivery", "ref": ref_a, "confirmed": True},
            {"option_id": "B", "constraint_id": "c_price", "ref": ref_b, "confirmed": True},
            {"option_id": "B", "constraint_id": "c_delivery", "ref": ref_sup, "confirmed": True},
        ]
        r2 = client.post(
            "/api/personal-agent/decisions/evaluate",
            json={
                "task_id": tid,
                "base_revision": 2,
                "question": "选择设备采购方案",
                "options": _std_options(),
                "constraints": _std_constraints(),
                "bindings": round2_bindings,
            },
        )
        assert r2.status_code == 200, r2.text
        ev2 = r2.json()["evaluation"]
        assert ev2["recommended_option"] is None
        sum_by_opt = {s["option_id"]: s for s in ev2["option_summaries"]}
        assert sum_by_opt["A"]["fail_count"] == 1
        assert sum_by_opt["A"]["pass_count"] == 1
        assert sum_by_opt["B"]["all_passed"] is True
        assert sum_by_opt["B"]["overall_label"] == "符合已列条件"
    finally:
        _close(conn)


def test_da03_to_da09_calculation_rules_and_multi_candidate_selection():
    """DA03–DA09：跨单位金额换算、严格边界、重叠区间、单弱下限、税率缺失、起算点不同与多候选不猜首个。"""
    # DA03：预算 <=80 万，报价 800,000 元
    c_budget = decision_rules._constraint_spec({
        "constraint_id": "c1", "name": "采购预算", "kind": "amount", "operator": "<=",
        "value": "80", "unit": "万元", "tax_basis": "included",
    })
    cell_da03 = decision_rules.evaluate_cell(
        option_id="A",
        constraint_spec=c_budget,
        binding={"option_id": "A", "constraint_id": "c1", "ref": _mock_verified("x")["ref"], "relation_mode": "quote_against_budget", "confirmed": True},
        verified_item=_mock_verified("本次项目含税报价为 800,000 元。"),
    )
    assert cell_da03["status"] == "pass"
    assert "80 万元" in cell_da03["display_value"] and "800000" in cell_da03["display_value"]

    # DA04：<80 万时 80 万不满足；<=80 万时满足
    c_lt = decision_rules._constraint_spec({
        "constraint_id": "c_lt", "name": "含税总价", "kind": "amount", "operator": "<",
        "value": "80", "unit": "万元", "tax_basis": "included",
    })
    c_le = decision_rules._constraint_spec({
        "constraint_id": "c_le", "name": "含税总价", "kind": "amount", "operator": "<=",
        "value": "80", "unit": "万元", "tax_basis": "included",
    })
    item_80 = _mock_verified("每套设备含税总价 80 万元。")
    b_item = {"option_id": "A", "constraint_id": "c_lt", "ref": item_80["ref"], "confirmed": True}
    assert decision_rules.evaluate_cell(option_id="A", constraint_spec=c_lt, binding=b_item, verified_item=item_80)["status"] == "fail"
    assert decision_rules.evaluate_cell(option_id="A", constraint_spec=c_le, binding=b_item, verified_item=item_80)["status"] == "pass"

    # DA05：报价区间 75-85 万 vs 上限 <=80 万 -> 待核实，不得因有交集判通过
    item_rng = _mock_verified("每套设备含税总价 75 至 85 万元。")
    cell_da05 = decision_rules.evaluate_cell(option_id="A", constraint_spec=c_le, binding=b_item, verified_item=item_rng)
    assert cell_da05["status"] == "needs_verify"
    assert cell_da05["reason_code"] == "interval_ambiguous"

    # DA06：要求 >=96 小时，承诺至少 72 小时 -> 待核实；明确仅 72 小时 -> 不满足
    c_rt = decision_rules._constraint_spec({
        "constraint_id": "c_rt", "name": "连续运行", "kind": "duration", "operator": ">=",
        "value": "96", "unit": "小时", "tax_basis": "unspecified",
    })
    b_rt = {"option_id": "A", "constraint_id": "c_rt", "ref": item_80["ref"], "confirmed": True}
    assert decision_rules.evaluate_cell(
        option_id="A", constraint_spec=c_rt, binding=b_rt, verified_item=_mock_verified("设备 A 连续运行至少 72 小时。")
    )["status"] == "needs_verify"
    assert decision_rules.evaluate_cell(
        option_id="A", constraint_spec=c_rt, binding=b_rt, verified_item=_mock_verified("设备 A 连续运行仅能达到 72 小时。")
    )["status"] == "fail"

    # DA07：预算要求含税，报价未税或未写 -> 待核实
    assert decision_rules.evaluate_cell(
        option_id="A", constraint_spec=c_le, binding=b_item, verified_item=_mock_verified("设备含税总价 75 万元（未税）。")
    )["status"] == "needs_verify"
    assert decision_rules.evaluate_cell(
        option_id="A", constraint_spec=c_le, binding=b_item, verified_item=_mock_verified("报价 75 万元。")
    )["status"] == "needs_verify"

    # DA08：签约后 20 工作日 vs 发货后 18 工作日 -> 起算点不同，待核实
    c_dlv = decision_rules._constraint_spec({
        "constraint_id": "c_dlv", "name": "签约后到货", "kind": "duration", "operator": "<=",
        "value": "20", "unit": "工作日", "start_event": "签约后", "tax_basis": "unspecified",
    })
    b_dlv = {"option_id": "A", "constraint_id": "c_dlv", "ref": item_80["ref"], "confirmed": True}
    cell_da08 = decision_rules.evaluate_cell(
        option_id="A", constraint_spec=c_dlv, binding=b_dlv, verified_item=_mock_verified("发货后 18 个工作日内到货。")
    )
    assert cell_da08["status"] == "needs_verify"
    assert cell_da08["reason_code"] == "start_event_mismatch"

    # 额外：约数 / 预计表达 -> 待核实
    assert decision_rules.evaluate_cell(
        option_id="A", constraint_spec=c_dlv, binding=b_dlv, verified_item=_mock_verified("签约后预计 15 个工作日左右到货。")
    )["reason_code"] == "approximate_value"

    # DA09：同段写设备费 60 万与含税总价 85 万，未传 span 不猜首个，传 span 后精确重算
    item_two = _mock_verified("设备费 60 万元，含税总价 85 万元。")
    cell_da09_unset = decision_rules.evaluate_cell(
        option_id="A", constraint_spec=c_le, binding=b_item, verified_item=item_two
    )
    assert cell_da09_unset["status"] == "needs_verify"
    assert cell_da09_unset["reason_code"] == "needs_selection"
    assert len(cell_da09_unset["candidates"]) == 2
    cand_85 = next(c for c in cell_da09_unset["candidates"] if c["value"] == "85")
    cell_da09_chosen = decision_rules.evaluate_cell(
        option_id="A",
        constraint_spec=c_le,
        binding={**b_item, "span": {"start": cand_85["start"], "end": cand_85["end"]}},
        verified_item=item_two,
    )
    assert cell_da09_chosen["status"] == "fail"


def test_da10_to_da16_persistence_version_invalidation_security_and_cascade(tmp_path: Path):
    """DA10 选不满足项保留记录、DA11 换版拦保存、DA13 幂等重放、DA14 越权/伪造拦截、DA15 暂缓、DA16 删除级联。"""
    conn, client, sid, root, tid, by_name, foreign_ref = _seed_procurement_library(tmp_path, with_supplement=True)
    try:
        ref_a = _ref_from_ev(by_name["方案甲.md"])
        ref_b = _ref_from_ev(by_name["方案乙.md"])
        ref_sup = _ref_from_ev(by_name["乙方补充说明.md"])

        bindings = [
            {"option_id": "A", "constraint_id": "c_price", "ref": ref_a, "confirmed": True},
            {"option_id": "A", "constraint_id": "c_delivery", "ref": ref_a, "confirmed": True},
            {"option_id": "B", "constraint_id": "c_price", "ref": ref_b, "confirmed": True},
            {"option_id": "B", "constraint_id": "c_delivery", "ref": ref_sup, "confirmed": True},
        ]
        ev_resp = client.post(
            "/api/personal-agent/decisions/evaluate",
            json={
                "task_id": tid, "base_revision": 1, "question": "选择设备采购方案",
                "options": _std_options(), "constraints": _std_constraints(), "bindings": bindings,
            },
        )
        assert ev_resp.status_code == 200
        fp = ev_resp.json()["fingerprint"]

        # DA14：禁止客户端伪造多余通过字段、禁止跨范围外部引用、禁止外库引用
        forging = client.post(
            "/api/personal-agent/decisions",
            json={
                "request_id": _uuid(), "task_id": tid, "base_revision": 1, "question": "选择设备采购方案",
                "options": _std_options(), "constraints": _std_constraints(), "bindings": bindings,
                "fingerprint": fp, "choice": "A", "rationale": "强行通过", "next_step": "下一步",
                "all_passed": True,
            },
        )
        assert forging.status_code == 422

        foreign = client.post(
            "/api/personal-agent/decisions/evaluate",
            json={
                "task_id": tid, "base_revision": 1, "question": "越界测试",
                "options": _std_options(), "constraints": _std_constraints()[:1],
                "bindings": [{"option_id": "A", "constraint_id": "c_price", "ref": foreign_ref, "confirmed": True}],
            },
        )
        assert foreign.status_code == 409
        assert "BETA4_CANARY_999" not in foreign.text

        # DA10：用户明知甲交期不满足仍选甲并写下理由，须如实保存不满足项，且不改任务 revision
        req_id_10 = _uuid()
        payload_10 = {
            "request_id": req_id_10, "task_id": tid, "base_revision": 1, "question": "选择设备采购方案",
            "options": _std_options(), "constraints": _std_constraints(), "bindings": bindings,
            "fingerprint": fp, "choice": "A", "rationale": "甲报价更低，先选甲并由项目组协调工期。", "next_step": "确认加急排产",
        }
        s10 = client.post("/api/personal-agent/decisions", json=payload_10)
        assert s10.status_code == 201, s10.text
        d10_id = s10.json()["decision_id"]

        # DA13：同一 request_id 幂等重放不重复写入
        replay = client.post("/api/personal-agent/decisions", json=payload_10)
        assert replay.status_code == 201
        assert replay.json()["deduplicated"] is True
        assert replay.json()["decision_id"] == d10_id

        # DA15：零绑定暂缓决定可保存
        ev_defer = client.post(
            "/api/personal-agent/decisions/evaluate",
            json={
                "task_id": tid, "base_revision": 1, "question": "暂缓决策",
                "options": _std_options(), "constraints": _std_constraints()[:1], "bindings": [],
            },
        )
        s_defer = client.post(
            "/api/personal-agent/decisions",
            json={
                "request_id": _uuid(), "task_id": tid, "base_revision": 1, "question": "暂缓决策",
                "options": _std_options(), "constraints": _std_constraints()[:1], "bindings": [],
                "fingerprint": ev_defer.json()["fingerprint"], "choice": "defer",
                "rationale": "材料尚不齐备", "next_step": "补充报价单",
            },
        )
        assert s_defer.status_code == 201

        # DA11：原文档乙方补充说明在磁盘改版并重扫重索引 -> 旧指纹无法继续保存；只读历史标待复核但不篡改原记录
        (root / "乙方补充说明.md").write_text(
            "# 乙方补充说明\n本次报价对应南京交付。交货承诺变更为签约后 22 个工作日内到货。\n",
            encoding="utf-8",
        )
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)

        stale_save = client.post(
            "/api/personal-agent/decisions",
            json={**payload_10, "request_id": _uuid(), "choice": "B", "rationale": "尝试用旧指纹保存"},
        )
        assert stale_save.status_code == 409

        hist = client.get(f"/api/personal-agent/tasks/{tid}/decisions")
        assert hist.status_code == 200
        hdata = hist.json()
        assert hdata["total"] == 2
        d10_hist = next(it for it in hdata["items"] if it["decision_id"] == d10_id)
        assert d10_hist["recorded"]["choice"] == "A"
        assert d10_hist["current_evidence_status"]["needs_review"] is True
        assert any(a["name"] == "乙方补充说明.md" for a in d10_hist["current_evidence_status"]["affected_items"])
        # 记录当时的不满足项仍保留在 evaluation snapshot 内
        a_sum = next(s for s in d10_hist["recorded"]["evaluation"]["option_summaries"] if s["option_id"] == "A")
        assert a_sum["fail_count"] == 1

        # DA14：鉴权隔离（开启 SHIYUAN_API_AUTH 时，外部令牌 403 / 匿名 401）
        token = "local_secret_beta4"
        issued_ext = external.create_client(conn, preset="custom", transport="http", name="ext_reader")
        ext_auth = external.client_config(conn, issued_ext["client_id"])["http"]["authorization"]
        api.app.state.api_token = token
        old_env = api.os.environ.get("SHIYUAN_API_AUTH")
        api.os.environ["SHIYUAN_API_AUTH"] = "on"
        try:
            anon_r = client.get(f"/api/personal-agent/tasks/{tid}/decisions")
            assert anon_r.status_code == 401
            ext_r = client.post(
                "/api/personal-agent/decisions/evaluate",
                headers={"Authorization": ext_auth},
                json={"task_id": tid, "base_revision": 1, "question": "q", "options": _std_options(), "constraints": _std_constraints()[:1], "bindings": []},
            )
            assert ext_r.status_code == 403
        finally:
            if old_env is None:
                api.os.environ.pop("SHIYUAN_API_AUTH", None)
            else:
                api.os.environ["SHIYUAN_API_AUTH"] = old_env
            api.app.state.api_token = None

        # DA16：删除 Beta 任务级联清理 pa_decisions，知识库文件及另一任务不受影响
        other_saved = client.post(
            "/api/personal-agent/tasks",
            json={"request_id": _uuid(), "goal": "另一任务", "source_id": sid, "hard_constraints": [], "references": []},
        ).json()["task_id"]
        del_r = client.delete(f"/api/personal-agent/tasks/{tid}?revision=1")
        assert del_r.status_code == 200
        assert conn.execute("SELECT COUNT(*) FROM pa_decisions WHERE task_id = ?", (tid,)).fetchone()[0] == 0
        assert (root / "方案甲.md").exists()
        assert client.get(f"/api/personal-agent/tasks/{other_saved}").status_code == 200
    finally:
        _close(conn)
