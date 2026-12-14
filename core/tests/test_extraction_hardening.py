"""提取与检索基座加固测试（P0-1 ~ P1-2）。"""

from __future__ import annotations

import pytest

from shiyuan import db, extractors, indexer, ocr, scanner, search, store


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "hardening.db")
    db.init_db(connection)
    yield connection
    connection.close()


def test_nul_bytes_sanitized_before_postgres_write(conn, tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "with_nul.txt").write_bytes("关键指标\x00数值为 42.5%。\n".encode("utf-8"))
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    result = indexer.index_pending(conn, source["source_id"], ignore_budget=True)
    assert result["indexed"] == 1
    chunk = conn.execute("SELECT text FROM chunks LIMIT 1").fetchone()
    assert "\x00" not in chunk["text"]
    assert "42.5%" in chunk["text"]


def test_garbled_font_detection_catches_founder_garbage_without_false_positives():
    garbled = (
        "收稿日期!!\"!$ #\"7 #$1*修回日期!!\"!$ #$\" #!%\n"
        "基金项目!浙江省重点研发项目(!\"$'6\"!\"%7%!\"!$6\"!\"7$)\n"
        "香榧籽油对高脂膳食R!大鼠脂质代谢的影响及机理\n"
        "肖铭慧$\"!\"黄敏婕!\"董5捷!\"宋丽丽$\"王德前!\n"
        "!$&浙江农林大学亚热带森林培育国家重点实验室\n"
    )
    assert extractors._usable_pdf_text(garbled) is False

    clean_zh = "本文以高脂膳食大鼠模型评估香榧籽油的降脂与抗氧化功效，实验周期为 7 周，样本量 40 只，置信度 95%。"
    clean_en = "SourceLoom v0.8.1 parses PDF/DOCX/XLSX locally; visit https://yangzz.online/SourceLoom/ (p < 0.05, R^2 = 0.94)."
    clean_md = "### Section 1\n\n| Metric | Value |\n| --- | --- |\n| Precision | 98.2% |\n"
    assert extractors._usable_pdf_text(clean_zh) is True
    assert extractors._usable_pdf_text(clean_en) is True
    assert extractors._usable_pdf_text(clean_md) is True


def test_xy_cut_orders_two_column_layout_with_full_width_header():
    elements = [
        # 故意打乱输入顺序：先右栏、再左栏、最后通栏标题
        (310.0, 120.0, 560.0, 180.0, "RIGHT_1"),
        (310.0, 200.0, 560.0, 260.0, "RIGHT_2"),
        (40.0, 200.0, 280.0, 260.0, "LEFT_2"),
        (40.0, 120.0, 280.0, 180.0, "LEFT_1"),
        (40.0, 30.0, 560.0, 90.0, "TITLE_HEADER"),
    ]
    ordered = [e[4] for e in extractors._xy_cut_elements(elements)]
    assert ordered == ["TITLE_HEADER", "LEFT_1", "LEFT_2", "RIGHT_1", "RIGHT_2"]


def test_chunk_sections_carries_markdown_table_header_across_chunks():
    header = "| 指标名称 | 实验组数值 | 对照组数值 |"
    sep = "| --- | --- | --- |"
    rows = [f"| 样本指标编号_{i:02d}_长名称说明 | {100 + i}.5 mg/L | {80 + i}.2 mg/L |" for i in range(40)]
    table_text = "\n".join([header, sep, *rows])
    chunks = indexer.chunk_sections([extractors.Section(text=table_text, page=1)])
    assert len(chunks) >= 2
    for chunk in chunks:
        assert chunk.text.startswith(header + "\n" + sep)


def test_rapid_ocr_orders_vertical_chinese_right_to_left():
    def vbox(x, y, w=20, h=140):
        return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]

    # 3 列竖排古籍：最右侧是第 1 列
    items = [
        ("第三列", vbox(100, 50)),
        ("第一列", vbox(300, 50)),
        ("第二列", vbox(200, 50)),
    ]
    ordered = [text for text, _ in ocr.order_rapid_items(items)]
    assert ordered == ["第一列", "第二列", "第三列"]


def test_rapid_ocr_orders_two_column_horizontal_layout():
    def hbox(x, y, w=200, h=20):
        return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]

    items = [
        ("右栏第一行", hbox(360, 100)),
        ("左栏第一行", hbox(40, 100)),
        ("右栏第二行", hbox(360, 135)),
        ("左栏第二行", hbox(40, 135)),
        ("通栏大标题", hbox(40, 20, w=520, h=30)),
    ]
    ordered = [text for text, _ in ocr.order_rapid_items(items)]
    assert ordered == ["通栏大标题", "左栏第一行", "左栏第二行", "右栏第一行", "右栏第二行"]


def test_search_returns_multiple_passages_for_long_document(conn, tmp_path):
    root = tmp_path / "longdoc"
    root.mkdir()
    filler = "无关背景段落用于拉长正文距离以便切分到不同分块。" * 45
    content = (
        "量子纠缠测量的背景概述。\n\n"
        + filler + "\n\n"
        + "实验阶段二：量子纠缠保真度达到 99.4%，对应误差为 0.6%。\n\n"
        + filler + "\n\n"
        + "附录补充：量子纠缠系统在低温环境下稳定运行 72 小时。\n"
    )
    (root / "长报告.md").write_text(content, encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"], ignore_budget=True)

    res = search.search(conn, "量子纠缠 保真度 低温", limit=10)
    assert res["items"]
    passages = res["items"][0].get("passages") or []
    assert len(passages) >= 2
    combined = " ".join(p.get("snippet") or "" for p in passages)
    assert "99.4%" in combined or "72 小时" in combined


def test_pdf_table_prefilter_skips_empty_plain_and_dense_vector_pages():
    class FakePage:
        def __init__(self, drawings):
            self._drawings = drawings

        def get_cdrawings(self):
            return self._drawings

    text_blocks = [(0, i * 20, 200, i * 20 + 12, f"line {i}") for i in range(6)]
    # 1. 空文本扫描页跳过
    assert extractors._page_may_have_table(FakePage([{"rect": (0, 0, 100, 1)}] * 10), []) is False
    # 2. 纯文本无框线页跳过
    assert extractors._page_may_have_table(FakePage([{"rect": (0, 0, 10, 10)}]), text_blocks) is False
    # 3. 含 >=4 条表线/单元格矩形的页面放行
    grid = [{"rect": (10, y, 400, y + 1)} for y in (50, 80, 110, 140)]
    assert extractors._page_may_have_table(FakePage(grid), text_blocks) is True
    # 4. 超密集矢量图页（>2000 drawings）跳过防止 O(D^2) 卡顿
    dense = [{"rect": (0, i, 100, i + 1)} for i in range(2500)]
    assert extractors._page_may_have_table(FakePage(dense), text_blocks) is False

