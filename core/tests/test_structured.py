from __future__ import annotations

import json

import pytest

from shiyuan import db, indexer, scanner, store, structured


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "structured.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _seed(conn, tmp_path):
    root = tmp_path / "表格"
    root.mkdir()
    (root / "成绩.csv").write_text(
        "name,category,score\nA,甲,10\nB,甲,30\nC,乙,50\nD,乙,70\nE,丙,90\n",
        encoding="utf-8")
    (root / "名单.csv").write_text(
        "code,label\nA,x\nC,y\nZ,z\n", encoding="utf-8")
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "甲表"
    sheet.append(["城市", "分值"])
    sheet.append(["广州", 42])
    sheet.append(["深圳", 58])
    second = workbook.create_sheet("乙表")
    second.append(["城市", "分值"])
    second.append(["珠海", 77])
    workbook.save(root / "分值.xlsx")

    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return root, source["source_id"]


def _location(conn, name: str) -> str:
    return conn.execute(
        "SELECT location_id FROM asset_locations WHERE path LIKE ?",
        (f"%{name}",)).fetchone()["location_id"]


def test_filter_count_rank_and_aggregate(conn, tmp_path):
    _seed(conn, tmp_path)
    location = _location(conn, "成绩.csv")

    counted = structured.query_table(conn, location_id=location, aggregate="count")
    assert counted["rows"] == [{"count": 5}]
    assert counted["row_count"] == 5
    assert counted["coverage"]["rows_scanned"] == 5

    filtered = structured.query_table(
        conn, location_id=location,
        filters=[{"field": "score", "op": "ge", "value": 50}],
        order_by="score", order="desc", limit=2)
    assert [row["name"] for row in filtered["rows"]] == ["E", "D"]
    assert filtered["matched_rows"] == 3
    assert filtered["truncated"] is True

    grouped = structured.query_table(
        conn, location_id=location, group_by="category", aggregate="count",
        order_by="count", order="desc")
    groups = {row["group"]: row["count"] for row in grouped["rows"]}
    assert groups == {"甲": 2, "乙": 2, "丙": 1}

    summed = structured.query_table(
        conn, location_id=location, aggregate="sum", order_by="score")
    assert summed["rows"][0]["value"] == 250


def test_intersection_between_tables(conn, tmp_path):
    _seed(conn, tmp_path)
    report = structured.intersect_tables(
        conn,
        location_a=_location(conn, "成绩.csv"), field_a="name",
        location_b=_location(conn, "名单.csv"), field_b="code")
    assert report["intersection"] == ["A", "C"]
    assert report["a_distinct"] == 5
    assert report["b_distinct"] == 3
    assert report["coverage"]["statement"].startswith("按读取到")


def test_excel_sheet_selection(conn, tmp_path):
    _seed(conn, tmp_path)
    location = _location(conn, "分值.xlsx")

    first = structured.query_table(conn, location_id=location, sheet="甲表",
                                   order_by="分值", order="desc", limit=1)
    assert first["table"]["sheet"] == "甲表"
    assert first["rows"][0]["城市"] == "深圳"

    second = structured.query_table(conn, location_id=location, sheet="乙表")
    assert second["rows"][0]["城市"] == "珠海"
    with pytest.raises(structured.StructuredError):
        structured.query_table(conn, location_id=location, sheet="不存在")


def test_unknown_field_is_reported(conn, tmp_path):
    _seed(conn, tmp_path)
    with pytest.raises(structured.StructuredError) as error:
        structured.query_table(conn, location_id=_location(conn, "成绩.csv"),
                               filters=[{"field": "missing", "value": 1}])
    assert "字段不存在" in str(error.value)


def test_mcp_queries_table(conn, tmp_path):
    from shiyuan.mcp_server import MCPServer

    _seed(conn, tmp_path)
    server = MCPServer(conn)
    response = server.handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "query_table", "arguments": {
            "location_id": _location(conn, "成绩.csv"),
            "filters": [{"field": "name", "op": "in", "value": ["A", "C"]}],
            "order_by": "score", "order": "asc"}}})
    result = response["result"]
    assert result["isError"] is False
    payload = json.loads(result["content"][0]["text"])
    assert [row["name"] for row in payload["rows"]] == ["A", "C"]
