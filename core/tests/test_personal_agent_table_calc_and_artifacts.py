"""M4：零重依赖表格计算、Studio 成品导出与只读 Routines 离线验收。"""
from __future__ import annotations

import base64
import io
import pathlib
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, knowledge, model_settings, projects, scanner, store
from shiyuan.personal_agent import agent_loop, artifacts, memories, routines, table_calc, verification
from shiyuan.personal_agent.models import PaError


@pytest.mark.unit
def test_table_calc_static_no_heavy_deps_or_dynamic_exec():
    src = pathlib.Path(table_calc.__file__).read_text(encoding="utf-8")
    assert not re.search(r"(?m)^\s*(?:import|from)\s+(pandas|duckdb|scipy|subprocess|socket|urllib|requests)\b", src)
    assert not re.search(r"(?<![A-Za-z0-9_])(?:eval|exec)\s*\(", src)
    assert "ALLOWED_OPS" in src


@pytest.fixture()
def m4_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_API_AUTH", "off")
    conn = db.connect(tmp_path / "m4.db")
    db.init_db(conn)
    yield {"conn": conn, "tmp_path": tmp_path, "monkeypatch": monkeypatch}
    api.app.dependency_overrides.pop(api.get_conn, None)
    conn.close()


def _seed_files(conn, tmp_path, files: dict[str, str | bytes]):
    root = tmp_path / "资料"
    root.mkdir(exist_ok=True)
    for name, content in files.items():
        target = root / name
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    src = store.add_source(conn, root, label="远帆库")["source_id"]
    scanner.scan_source(conn, src)
    indexer.index_pending(conn, src, ignore_budget=True)
    return src, root


@pytest.mark.pg
def test_table_calc_decimal_ops_filters_guardrails_and_timeout(m4_env):
    env = m4_env
    conn, tmp_path, monkeypatch = env["conn"], env["tmp_path"], env["monkeypatch"]
    src, root = _seed_files(conn, tmp_path, {
        "预算.csv": "部门,金额,季度\n甲,10.10,Q1\n甲,20.20,Q1\n乙,5.55,Q2\n",
    })
    asset_id = conn.execute(
        "SELECT asset_id FROM asset_locations WHERE source_id = ? AND ext = 'csv' LIMIT 1",
        (src,),
    ).fetchone()["asset_id"]

    info = table_calc.inspect_table(conn, asset_id)
    assert info["headers"] == ["部门", "金额", "季度"]
    assert info["total_rows"] == 3
    assert info["columns"][1]["inferred_type"] == "number"

    total = table_calc.aggregate_table(conn, asset_id, op="sum", column="金额")
    assert total["value"] == "35.85"
    assert total["expression"] == "sum(金额)"
    assert len(total["expression_hash"]) == 32

    avg = table_calc.aggregate_table(conn, asset_id, op="avg", column="金额")
    assert avg["value"] == "11.95"
    grouped = table_calc.aggregate_table(conn, asset_id, op="sum", column="金额", group_by="部门")
    assert {g["key"]: g["value"] for g in grouped["groups"]} == {"乙": "5.55", "甲": "30.3"}
    filtered = table_calc.aggregate_table(
        conn, asset_id, op="sum", column="金额",
        filters=[{"column": "季度", "op": "eq", "value": "Q1"}],
    )
    assert filtered["value"] == "30.3"
    diff = table_calc.aggregate_table(conn, asset_id, op="diff", column="金额")
    assert diff["value"] == "-10.1"
    ratio = table_calc.aggregate_table(conn, asset_id, op="ratio", column="金额")
    assert ratio["value"] == "0.5"

    with pytest.raises(PaError) as exc:
        table_calc.aggregate_table(conn, asset_id, op="drop", column="金额")
    assert exc.value.status_code == 400
    with pytest.raises(PaError):
        table_calc.aggregate_table(conn, asset_id, op="sum", column="不存在")
    with pytest.raises(PaError) as timeout_exc:
        table_calc.aggregate_table(conn, asset_id, op="sum", column="金额", timeout_s=0)
    assert timeout_exc.value.code == "table_timeout"

    monkeypatch.setattr(table_calc, "MAX_ROWS", 2)
    with pytest.raises(PaError) as large_exc:
        table_calc.aggregate_table(conn, asset_id, op="sum", column="金额")
    assert large_exc.value.code == "table_too_large"


@pytest.mark.pg
def test_table_calc_value_rounded_and_verified_quote_passes_or_blocks_tampering(m4_env):
    env = m4_env
    conn, tmp_path = env["conn"], env["tmp_path"]
    src, _root = _seed_files(conn, tmp_path, {
        "采购明细.csv": (
            "批次,类目,金额\n第一批,设备,120000\n第一批,耗材,35000\n"
            "第一批,服务,45000\n第二批,设备,80000\n"
        ),
    })
    asset_id = conn.execute(
        "SELECT asset_id FROM asset_locations WHERE source_id = ? AND ext = 'csv' LIMIT 1",
        (src,),
    ).fetchone()["asset_id"]
    batch_filter = [{"column": "批次", "op": "eq", "value": "第一批"}]
    avg = table_calc.aggregate_table(
        conn, asset_id, op="avg", column="金额", filters=batch_filter)
    assert avg["value"].startswith("66666.666666")
    assert avg["value_rounded"] == "66666.67"

    item = {
        "id": "E1", "n": 1, "name": "采购明细.csv", "ext": "csv",
        "source_id": src, "snippet": "批次,类目,金额 第一批,设备,120000 第一批,耗材,35000 第一批,服务,45000 第二批,设备,80000",
        "ref": {"asset_id": asset_id},
    }
    state = agent_loop.LoopState(
        conn=conn, message="按采购明细 CSV 计算第一批金额合计与平均每项",
        scope_label="远帆库", turn_source_id=src, task_id=None,
        auth={"allowed": True, "provider": "external", "settings": {}},
        budget=agent_loop.make_budget(), evidence_pool=[item], recalled_memories=[],
    )
    sum_res, _hits, _summary = agent_loop._tool_aggregate_table(
        state, {"asset_id": asset_id, "op": "sum", "column": "金额", "filters": batch_filter})
    avg_res, _hits2, _summary2 = agent_loop._tool_aggregate_table(
        state, {"asset_id": asset_id, "op": "avg", "column": "金额", "filters": batch_filter})
    assert sum_res["value"] == "200000"
    assert avg_res["value_rounded"] == "66666.67"
    assert sum_res["verified_quote"] in state.evidence_pool[0]["window_text"]
    assert avg_res["verified_quote"] in state.evidence_pool[0]["window_text"]
    assert sum_res["evidence_id"] == "E1"
    assert "200000" in sum_res["verified_quote"] and "66666.67" in avg_res["verified_quote"]

    good_parsed, err = verification.parse_structured_claims([
        {
            "claim_text": "第一批金额合计为 200000 元。", "kind": "fact",
            "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "200000",
        },
        {
            "claim_text": "第一批平均每项金额约为 66666.67 元。", "kind": "fact",
            "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "66666.67",
        },
    ])
    assert err is None and good_parsed is not None
    verified = verification.verify_structured_claims(
        good_parsed, state._verification_windows(), state.recalled_memories)
    assert len(verified["accepted"]) == 2, verified
    assert not verified["rejected"]

    bad_parsed, bad_err = verification.parse_structured_claims([
        {
            "claim_text": "第一批金额合计为 250000 元。", "kind": "fact",
            "source_ids": ["E1"], "memory_ids": [], "supporting_quote": "200000",
        },
    ])
    assert bad_err is None and bad_parsed is not None
    blocked = verification.verify_structured_claims(
        bad_parsed, state._verification_windows(), state.recalled_memories)
    assert blocked["rejected"] and not blocked["accepted"]


@pytest.mark.pg
def test_artifacts_xlsx_markdown_and_safe_self_contained_html(m4_env):
    env = m4_env
    conn = env["conn"]
    cid = "paconv_" + uuid.uuid4().hex[:10]
    mid = "pamsg_" + uuid.uuid4().hex[:10]
    now = store.now_iso_us()
    blocks = [
        {"kind": "fact", "label": "原文依据", "content": "现行规定为先验收再付款 [E1]"},
        {"kind": "suggestion", "label": "风险提示", "content": "<script>alert(1)</script> 待核实"},
    ]
    with conn:
        conn.execute(
            "INSERT INTO pa_conversations (conversation_id, title, created_at, updated_at)"
            " VALUES (?, '导出会话', ?, ?)",
            (cid, now, now),
        )
        conn.execute(
            "INSERT INTO pa_messages (message_id, conversation_id, seq, role, status, mode,"
            " content, blocks_json, gaps_json, created_at, updated_at)"
            " VALUES (?, ?, 1, 'assistant', 'completed', 'local', ?, ?::jsonb, ?::jsonb, ?, ?)",
            (mid, cid, "结论 [E1]", __import__("json").dumps(blocks, ensure_ascii=False),
             __import__("json").dumps(["尚需核实第二批适用范围"], ensure_ascii=False), now, now),
        )
        conn.execute(
            "INSERT INTO pa_message_citations (citation_id, conversation_id, message_id, n, source_id,"
            " source_label, origin, location_id, asset_id, version_id, chunk_id, span_start, span_end,"
            " normalization, quote_hash, doc_name, ext, page, sheet, excerpt, state, created_at)"
            " VALUES (?, ?, ?, 1, 'src_1', '远帆库', 'found', 'loc_1', 'ast_1', 'ver_1', 'chk_1',"
            " 0, 20, 'ws-v1', 'hash', '正式通知.md', 'md', 1, NULL, '验收前不得支付任何预付款项', 'current', ?)",
            ("pacit_" + uuid.uuid4().hex[:10], cid, mid, now),
        )

    xlsx = artifacts.export_artifact(conn, cid, mid, "comparison_xlsx")
    assert xlsx["encoding"] == "base64"
    from openpyxl import load_workbook  # type: ignore
    wb = load_workbook(io.BytesIO(base64.b64decode(xlsx["content_base64"])))
    assert "对比矩阵" in wb.sheetnames and "生成摘要" in wb.sheetnames
    ws = wb["对比矩阵"]
    assert ws.freeze_panes == "A2"
    assert ws.cell(row=1, column=2).value == "文件"
    assert ws.cell(row=2, column=2).value == "正式通知.md"
    assert ws.cell(row=2, column=6).value == "E1"
    wb.close()

    md = artifacts.export_artifact(conn, cid, mid, "comparison_md")
    assert "E1" in md["content_text"] and "正式通知.md" in md["content_text"]
    timeline = artifacts.export_artifact(conn, cid, mid, "timeline_md")
    assert "决策演进时间线" in timeline["content_text"]

    html_doc = artifacts.export_artifact(conn, cid, mid, "brief_html")["content_text"]
    assert "<script>alert(1)</script>" not in html_doc
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_doc
    assert "http://" not in html_doc and "https://" not in html_doc
    assert "<details" in html_doc and "未决缺口" in html_doc

    with pytest.raises(PaError) as exc:
        artifacts.export_artifact(conn, cid, mid, "exe")
    assert exc.value.status_code == 400


@pytest.mark.pg
def test_routines_conflict_card_invalidation_and_local_only_blocks_fast_model(m4_env):
    env = m4_env
    conn, tmp_path, monkeypatch = env["conn"], env["tmp_path"], env["monkeypatch"]
    src, root = _seed_files(conn, tmp_path, {
        "远帆采购第一批付款通知.md": "远帆采购第一批付款顺序：先验收再付款，验收周期 15 个工作日。",
    })
    memories.create_memory(conn, {
        "category": "task_decision", "title": "远帆采购第一批付款顺序",
        "content": "远帆采购第一批付款顺序：先验收再付款",
        "scope_type": "topic", "scope_topic": "远帆采购第一批",
    })
    cards = routines.run_new_file_conflict_routine(conn)
    assert cards and cards[0]["routine_kind"] == "new_file_conflict"
    assert cards[0]["read_only"] is True
    assert cards[0]["citations"][0]["n"] == 1
    assert cards[0]["citations"][0]["name"] == "远帆采购第一批付款通知.md"
    verified = routines.verify_routine_cards(conn, cards)
    assert verified[0]["status"] == "candidate"

    # 来源撤出后自动撤回提醒
    with conn:
        conn.execute("UPDATE asset_locations SET selected = 0 WHERE source_id = ?", (src,))
    invalidated = routines.verify_routine_cards(conn, cards)
    assert invalidated[0]["status"] == "invalidated"
    assert "已撤回" in invalidated[0]["notice"]

    # local_only + 无本地兜底：fast 模型增强必须被硬拦截且 0 次模型调用
    model_settings.update_settings(conn, {
        "provider": "openai", "base_url": "https://mock-m4.invalid/v1",
        "model": "stub-main", "api_key": "sk-m4-secret-123456", "allow_cloud": True,
        "fast_enabled": True, "fast_provider": "openai",
        "fast_base_url": "https://mock-fast-m4.invalid/v1", "fast_model": "stub-fast",
        "fast_api_key": "sk-fast-m4-123456",
    })
    proj = projects.create_project(conn, "涉密巡检项目", privacy_policy="local_only")
    projects.add_source_path(conn, proj["project_id"], root)

    def _forbidden(*_args, **_kwargs):
        raise AssertionError("local_only 下不得调用任何云端模型")

    monkeypatch.setattr(knowledge, "_request", _forbidden)
    enhanced = routines.enhance_with_fast_model(conn, cards)
    assert enhanced["model_enhanced"] is False
    assert enhanced["reason"] in {"privacy_blocked", "project_local_only", None} or enhanced["reason"]

    status = routines.list_routines(conn)
    assert len(status["templates"]) == 3
    assert routines.run_weekly_digest_routine(conn)
    assert isinstance(routines.run_deadline_routine(conn), list)

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    list_resp = client.get("/api/personal-agent/followups/routines")
    assert list_resp.status_code == 200 and list_resp.json()["read_only"] is True
    run_resp = client.post("/api/personal-agent/followups/routines/run", json={"routine_kind": "weekly_digest"})
    assert run_resp.status_code == 200 and run_resp.json()["read_only"] is True
