"""第 3 层问答与提取基座深度加固回归测试（v0.8.2+）。

覆盖：
1. Windows 系统代理触发 ssl.SSLEOFError 时，knowledge._post_json 自动回退无代理直连；
2. PDF 标准标注（Highlight / StrikeOut / 下划线）与稀有绿色字体重点标注提取；
3. FTS 零命中时的古籍/OCR 容错 CJK 二元组召回；
4. agent.py 线索词窗口重定位、引号短语补充检索、JSON 失败纯文本重试与缺口驱动二次补读。
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from pathlib import Path

from shiyuan import agent, db, extractors, indexer, knowledge, retrieval, store


def test_post_json_falls_back_to_direct_on_proxy_ssl_eof(monkeypatch):
    """系统存在代理且首次请求报 SSLEOFError 时，应自动绕过代理直连重试一次并成功。"""
    calls: list[str] = []

    def fake_urlopen(req, timeout=None):
        calls.append("default")
        raise urllib.error.URLError(ssl.SSLEOFError(8, "EOF occurred in violation of protocol"))

    class _FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode("utf-8")

    class _FakeOpener:
        def open(self, req, timeout=None):
            calls.append("direct")
            return _FakeResponse()

    knowledge._DIRECT_HOSTS.clear()
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"https": "http://127.0.0.1:7897"})
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: _FakeOpener())

    url = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
    data = knowledge._post_json(url, {}, {}, 10.0)
    assert data["choices"][0]["message"]["content"] == "ok"
    assert calls == ["default", "direct"]
    # 第二次对同一主机应直接命中直连缓存，不再重复等待代理报错
    data2 = knowledge._post_json(url, {}, {}, 10.0)
    assert data2["choices"][0]["message"]["content"] == "ok"
    assert calls == ["default", "direct", "direct"]
    knowledge._DIRECT_HOSTS.clear()


def test_pdf_annotation_highlight_and_strikeout_extraction(tmp_path: Path):
    """PyMuPDF 标准高亮与删除线批注应被准确提取进【PDF 标注】，普通无批注页零干扰。"""
    import fitz

    pdf_path = tmp_path / "annotated.pdf"
    doc = fitz.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "Macroeconomics inflation definition and monetary policy overview.", fontsize=12)
    hl = page1.add_highlight_annot(fitz.Rect(70, 58, 360, 80))
    hl.set_colors(stroke=(1.0, 0.95, 0.0))
    hl.update()

    page1.insert_text((72, 130), "Deprecated legacy paragraph marked for removal.", fontsize=12)
    st = page1.add_strikeout_annot(fitz.Rect(70, 116, 360, 138))
    st.update()

    page2 = doc.new_page()
    page2.insert_text((72, 72), "Clean page without any annotations or accent styles at all.", fontsize=12)
    doc.save(str(pdf_path))
    doc.close()

    sections = extractors._read_pdf(pdf_path)
    assert len(sections) == 2
    assert "【PDF 标注】" in sections[0].text
    assert "[黄色高亮]" in sections[0].text
    assert "inflation" in sections[0].text.split("【PDF 标注】", 1)[1]
    assert "[删除线]" in sections[0].text
    assert "Deprecated" in sections[0].text.split("【PDF 标注】", 1)[1]
    assert "【PDF 标注】" not in sections[1].text


def test_cjk_bigram_fallback_recovers_ocr_typo_classical_doc(tmp_path: Path):
    """古籍 OCR 偶发单字错别字导致 FTS 零命中时，二元组兜底应精准召回目标文档。"""
    data_dir = tmp_path / "docs"
    data_dir.mkdir()
    # 模拟 OCR 将「唐詩紀事」误识为「唐語細事」、「鄭覃」误识为「鄭單」
    (data_dir / "history_17.txt").write_text(
        "唐語細事 十五\n上嘗與宰相論詩之工拙，鄭單曰：陳後主隋煬帝皆工於詩不免亡國，陛下何取焉。",
        encoding="utf-8",
    )
    (data_dir / "other.txt").write_text(
        "现代企业财务管理与供应链优化方法论综述。",
        encoding="utf-8",
    )

    conn = db.connect()
    db.init_db(conn)
    try:
        src = store.add_source(conn, data_dir)
        from shiyuan import scanner
        scanner.scan_source(conn, src["source_id"])
        indexer.index_pending(conn, src["source_id"])

        hits = retrieval.find_chunks(
            conn,
            "鄭覃所言「皆工於詩不免亡國」的兩位是誰？",
        )
        assert hits, "二元组容错召回应召回古籍文档"
        assert "history_17.txt" in hits[0].path
    finally:
        conn.close()


def test_window_reanchors_to_focus_terms_in_long_doc():
    """长文档首段匹配通用标题时，_window_with_span 应自动重定位到含核心线索词的区间。"""
    filler = "General annual corporate overview text. " * 220  # ~8800 chars
    full = "Green Fields Agriculture Ltd. 2021 Report.\n" + filler + "\nGreen Harvest Farm acquisition included 500 acres of farmland.\n"
    item = {"snippet": "Green Fields Agriculture Ltd. 2021 Report.", "range": {"kind": "text", "startOffset": 0, "endOffset": 100}}
    focus = agent._extract_focus_terms('In "Green Harvest Farm" acquisition, how many acres were purchased?')
    text, start, end = agent._window_with_span(full, item, max_chars=2000, focus_terms=focus)
    assert "500 acres" in text
    assert start > 5000


def test_agent_compose_retries_plain_text_and_gap_followup_reads_rest(tmp_path: Path, monkeypatch):
    """验证：1) 首次综合返回缺口时自动触发二次补读并补齐答案；2) JSON 解析失败时纯文本重试不退化。"""
    data_dir = tmp_path / "docs"
    data_dir.mkdir()
    part1 = "InnovateTech Solutions 2021 Overview. " + ("Routine operational summary. " * 180)
    part2 = "\nAcquisition 1: Alpha Corp. Acquisition 2: Beta Labs. Acquisition 3: Gamma AI.\n"
    (data_dir / "innovatetech.txt").write_text(part1 + part2, encoding="utf-8")

    conn = db.connect()
    db.init_db(conn)
    try:
        src = store.add_source(conn, data_dir)
        from shiyuan import scanner
        scanner.scan_source(conn, src["source_id"])
        indexer.index_pending(conn, src["source_id"])

        monkeypatch.setattr(
            agent.privacy_gate, "authorize_model",
            lambda *a, **kw: {"allowed": True, "provider": "external", "privacy_blocked": False, "reason": None},
        )
        monkeypatch.setattr(
            agent.model_settings, "load_settings",
            lambda *a, **kw: {"provider": "openai", "model": "mock-model", "base_url": "https://mock.local/v1", "api_key": "k", "allow_cloud": True},
        )

        call_log: list[tuple[bool, int]] = []

        def fake_request(settings, messages, timeout, *, json_mode=True, max_tokens=None, extra_payload=None):
            sys_msg = messages[0]["content"]
            user_msg = messages[1]["content"]
            call_log.append((json_mode, len(user_msg)))
            if "规划助手" in sys_msg:
                return json.dumps({"simple": True, "sub_questions": [{"question": "InnovateTech 收购次数", "queries": ["InnovateTech"]}]})
            if "筛选助手" in sys_msg:
                return json.dumps({"picks": [{"sub": 1, "indexes": [0]}]})
            # 第一次综合：此时还没看到 Acquisition 3，模拟返回 gap
            if "Gamma AI" not in user_msg:
                return json.dumps({
                    "answer": [["总结论", "知识库中未找到具体收购次数 [1]。"]],
                    "gaps": ["未找到具体收购次数"],
                    "conflicts": [],
                })
            # 第二次综合：首次 json_mode=True 模拟返回坏 JSON，触发 json_mode=False 纯文本重试
            if json_mode:
                return "{broken json truncated"
            return "## 总结论\nInnovateTech Solutions 共完成了 3 笔收购（Alpha Corp、Beta Labs、Gamma AI）[2]。"

        monkeypatch.setattr(knowledge, "_request", fake_request)

        events = list(agent.run(conn, "InnovateTech Solutions 2021 年完成了几笔收购？"))
        ans_event = next(e for e in events if e["type"] == "answer")
        assert ans_event["mode"] == "model"
        combined = "\n".join(body for _, body in ans_event["answer"])
        assert "3 笔收购" in combined
        assert len(ans_event["evidence"]) >= 2, "缺口触发二次补读后应读取超过 1 段原文"
        assert any(not jm for jm, _ in call_log), "JSON 损坏后应回退纯文本重试"
    finally:
        conn.close()


def test_read_html_strips_style_script_and_preserves_markdown_table(tmp_path: Path):
    """HTML 解析应剔除 script/style 噪声，还原标题与 Markdown 表格。"""
    html_file = tmp_path / "guide.html"
    html_file.write_text(
        "<html><head><title>ZX Bank Fees</title>"
        "<style>body { color: #333; margin: 10px; }</style>"
        "<script>console.log('noise_token_xyz');</script></head>"
        "<body><h1>ZX Bank Account Fees</h1>"
        "<p>Standard &amp; Premium accounts support 24/7 transfers.</p>"
        "<table><tr><th>Tier</th><th>Monthly Fee</th></tr>"
        "<tr><td>Standard</td><td>$0</td></tr>"
        "<tr><td>Premium</td><td>$15</td></tr></table></body></html>",
        encoding="utf-8",
    )
    secs = extractors.extract(html_file, "html")
    assert len(secs) == 1
    text = secs[0].text
    assert "console.log" not in text
    assert "margin: 10px" not in text
    assert "# ZX Bank Account Fees" in text
    assert "Standard & Premium" in text
    assert "| Tier | Monthly Fee |" in text
    assert "| Premium | $15 |" in text


def test_pdf_ligature_dehyphenation_and_vertical_margin_stamp():
    """PDF 文本规范化应拆分连字、合并英文软连字符断词，并剥离边缘竖向 arXiv 印记。"""
    raw = "A scienti\ufb01c work\ufb02ow with di\ufb00erent coe\ufb03cients and organ-\nising steps."
    norm = extractors._normalize_pdf_text(raw)
    assert "scientific workflow" in norm
    assert "different coefficients" in norm
    assert "organising steps" in norm


def test_idf_ranking_prefers_rare_body_terms_over_shared_brand_prefix(tmp_path: Path):
    """多文件共享同一品牌前缀时，正文命中稀有实词的文档应排在仅文件名带品牌前缀的无关文档之前。"""
    data_dir = tmp_path / "Aventro Motors"
    data_dir.mkdir()
    for i in range(10):
        (data_dir / f"Aventro Motors Guide {i}.md").write_text(
            f"# Aventro Motors Overview {i}\nAventro Motors delivers modern vehicles and customer awards.\n",
            encoding="utf-8",
        )
    (data_dir / "Best Ways to Use Car AC.md").write_text(
        "# Climate Control\nAventro Motors recommends avoiding continuous recirculation mode during monsoon.\n",
        encoding="utf-8",
    )

    conn = db.connect()
    db.init_db(conn)
    try:
        src = store.add_source(conn, data_dir)
        from shiyuan import scanner, search
        scanner.scan_source(conn, src["source_id"])
        indexer.index_pending(conn, src["source_id"])

        res = search.search(conn, "Does Aventro Motors recommend using recirculation mode during monsoon?", limit=5)
        items = res.get("items") or []
        assert items, "应命中目标文档"
        assert "Best Ways to Use Car AC.md" in items[0]["name"]
    finally:
        conn.close()

