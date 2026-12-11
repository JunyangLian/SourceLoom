"""版式还原译文：页面分析（PDF 文字层 / 图片 OCR）、后台翻译、缓存与页面图。"""

from __future__ import annotations

import io
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shiyuan import db, facsimile, knowledge, ocr, scanner, store

MODEL = {"provider": "openai", "base_url": "https://example.invalid/v1",
         "model": "test-model", "api_key": "k", "allow_cloud": True}
PNG_HEAD = b"\x89PNG\r\n\x1a\n"


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "facsimile.db")
    db.init_db(connection)
    yield connection
    connection.close()


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(facsimile, "_cache_root", lambda: tmp_path / "cache")
    facsimile._state.update(location_id=None, running=False, error=None)
    yield


def _make_pdf(path, pages: int = 1) -> None:
    import fitz

    document = fitz.open()
    for number in range(pages):
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 100), "Chromosome-scale genomes of rabbitfish",
                         fontsize=16, fontname="helv")
        body = "The spotted rabbitfish Siganus guttatus is an ecologically important species. " * 6
        if pages > 1:
            body += f"Sample page {number + 1}."  # 每页文字不同，才有多个段落可翻
        page.insert_textbox(fitz.Rect(72, 150, 523, 420), body, fontsize=11, fontname="helv")
    document.save(path)
    document.close()


def _location(conn, root) -> str:
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    return conn.execute("SELECT location_id FROM asset_locations").fetchone()["location_id"]


def _paper(conn, tmp_path) -> str:
    root = tmp_path / "inbox"
    root.mkdir()
    _make_pdf(root / "论文.pdf")
    return _location(conn, root)


def _numbered_reply(messages) -> str:
    """按「【n】原文」的编号返回「【n】译文n」。"""
    numbers = re.findall(r"【(\d+)】", messages[1]["content"])
    return "\n\n".join(f"【{number}】译文{index}"
                       for index, number in enumerate(numbers, 1))


def _wait_done(conn, location_id) -> dict:
    deadline = time.time() + 10
    while time.time() < deadline:
        state = facsimile.status(conn, location_id)
        if state["state"] != "running":
            return state
        time.sleep(0.05)
    raise AssertionError("翻译没有结束")


def test_facsimile_translates_pdf_and_caches(conn, tmp_path, cache, monkeypatch):
    location_id = _paper(conn, tmp_path)
    monkeypatch.setattr(facsimile.model_settings, "load_settings", lambda conn: dict(MODEL))
    calls = []

    def fake_request(settings, messages, timeout, **kwargs):
        calls.append(kwargs)
        return _numbered_reply(messages)

    monkeypatch.setattr(knowledge, "_request", fake_request)

    before = facsimile.status(conn, location_id)
    assert before["state"] == "idle"
    assert before["page_count"] == 1

    assert facsimile.start(conn, location_id)["state"] == "running"
    done = _wait_done(conn, location_id)
    assert done["state"] == "done", done
    texts = [item["text"] for unit in done["pages"][0]["units"] for item in unit["items"]]
    assert texts and all(text.startswith("译文") for text in texts), texts
    assert done["model"] == "test-model"
    assert done["translated_pages"] == 1
    # 请求关闭了深度思考，并放宽了输出额度
    assert calls[0]["extra_payload"] == {"thinking": {"type": "disabled"}}
    assert calls[0]["max_tokens"] > 1600

    # 页面图：去字底图与原页都是 PNG
    assert facsimile.page_image(conn, location_id, 1, "bg").startswith(PNG_HEAD)
    assert facsimile.page_image(conn, location_id, 1, "orig").startswith(PNG_HEAD)

    # 再读进度直接用缓存，不再请求模型；同一文件重复启动也不会重新翻译
    assert facsimile.status(conn, location_id)["pages"] == done["pages"]
    assert facsimile.start(conn, location_id)["state"] == "running"
    assert _wait_done(conn, location_id)["state"] == "done"
    assert len(calls) == 1


def test_facsimile_reports_progress(conn, tmp_path, cache, monkeypatch):
    """版式分析按页、翻译按批上报进度，总进度从 0 一路涨到翻译结束。"""
    root = tmp_path / "inbox"
    root.mkdir()
    _make_pdf(root / "论文.pdf", pages=4)
    location_id = _location(conn, root)
    monkeypatch.setattr(facsimile.model_settings, "load_settings", lambda conn: dict(MODEL))
    monkeypatch.setattr(facsimile, "BATCH_CHARS", 600)  # 每段一批，才看得到中间进度
    reports = []
    real_analyze, real_request = facsimile.analyze, knowledge._request

    def report(stage: str) -> None:
        with facsimile._lock:
            reports.append((stage, facsimile._state["done"], facsimile._state["total"],
                            facsimile._state["percent"]))

    def spy_analyze(page):
        units = real_analyze(page)
        report("layout")
        return units

    def spy_request(settings, messages, timeout, **kwargs):
        report("translate")
        return _numbered_reply(messages)

    monkeypatch.setattr(facsimile, "analyze", spy_analyze)
    monkeypatch.setattr(knowledge, "_request", spy_request)

    facsimile.start(conn, location_id)
    assert _wait_done(conn, location_id)["state"] == "done"

    # 每条记录取的是「上一步上报之后」的进度：第 4 页分析完的进度在首个翻译请求前能看到
    layout = [item for item in reports if item[0] == "layout"]
    translate = [item for item in reports if item[0] == "translate"]
    assert [(item[1], item[2]) for item in layout] == [(0, 4), (1, 4), (2, 4), (3, 4)]
    assert translate[0][1:] == (0, 5, facsimile.LAYOUT_PERCENT)
    assert [item[1] for item in translate] == [0, 2, 3, 4]  # 每次请求前已完成 0、2、3、4 段
    assert all(item[2] == 5 for item in translate)
    percents = [item[3] for item in reports]
    assert percents == sorted(percents)  # 进度只增不减
    assert facsimile.LAYOUT_PERCENT < translate[-1][3] < (
        facsimile.LAYOUT_PERCENT + facsimile.TRANSLATE_PERCENT)
    assert facsimile.status(conn, location_id)["percent"] == 0


def test_facsimile_keeps_original_when_one_item_fails(conn, tmp_path, cache, monkeypatch):
    location_id = _paper(conn, tmp_path)
    monkeypatch.setattr(facsimile.model_settings, "load_settings", lambda conn: dict(MODEL))

    def fake_request(settings, messages, timeout, **kwargs):
        if "Chromosome-scale" in messages[1]["content"]:
            raise RuntimeError("模型没有返回译文")
        return _numbered_reply(messages)

    monkeypatch.setattr(knowledge, "_request", fake_request)

    facsimile.start(conn, location_id)
    done = _wait_done(conn, location_id)
    assert done["state"] == "done", done
    items = {item["orig"]: item["text"] for unit in done["pages"][0]["units"]
             for item in unit["items"]}
    assert items["Chromosome-scale genomes of rabbitfish"] == "Chromosome-scale genomes of rabbitfish"
    assert all(text.startswith("译文") for orig, text in items.items()
               if orig != "Chromosome-scale genomes of rabbitfish"), items


def test_facsimile_start_requires_model(conn, tmp_path, cache, monkeypatch):
    location_id = _paper(conn, tmp_path)
    monkeypatch.setattr(facsimile.model_settings, "load_settings",
                        lambda conn: {"provider": None})
    with pytest.raises(ValueError):
        facsimile.start(conn, location_id)


def test_facsimile_refuses_second_document_while_running(conn, tmp_path, cache, monkeypatch):
    location_id = _paper(conn, tmp_path)
    monkeypatch.setattr(facsimile.model_settings, "load_settings", lambda conn: dict(MODEL))
    facsimile._state.update(location_id="other-document", running=True)
    try:
        with pytest.raises(facsimile.Busy):
            facsimile.start(conn, location_id)
    finally:
        facsimile._state.update(location_id=None, running=False)


IMAGE_LINES = [
    # 参考文献列表：整块保留原文
    (60, 60, "[1] First reference with a long title.", "black"),
    (60, 90, "[2] Second reference with a long title.", "black"),
    (60, 120, "[3] Third reference with a long title.", "black"),
    # 左栏一段（三行，末行短）、右栏一段，两栏的行按高度交错
    (60, 200, "Siganus guttatus is an ecologically important fish.", "#141aa0"),
    (560, 200, "Right column first line of text.", "black"),
    (60, 230, "It lives in coral reefs of the Indo-Pacific.", "#141aa0"),
    (560, 230, "Right column second line of text.", "black"),
    (60, 260, "Young fish feed on algae.", "#141aa0"),
    (560, 260, "Right column third line of text.", "black"),
    # 段末短行之后：另起一段
    (60, 300, "Samples were collected from three sites along the coast.", "black"),
]


def _make_image(path, lines=(), frames: int = 1) -> None:
    """生成测试图片：按 (x, y, 文字, 颜色) 写入文字；frames > 1 时存成多帧 TIFF。"""
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default(size=20)
    pages = []
    for _ in range(frames):
        page = Image.new("RGB", (800, 600), "white")
        draw = ImageDraw.Draw(page)
        for x, y, text, color in lines:
            draw.text((x, y), text, fill=color, font=font)
        pages.append(page)
    pages[0].save(path, save_all=frames > 1, append_images=pages[1:])


def _fake_ocr(monkeypatch, lines) -> None:
    """让 OCR 按给定的文字行返回识别结果：行框比字形上下各多出几像素。"""
    from PIL import ImageFont

    font = ImageFont.load_default(size=20)
    items = []
    for x, y, text, _color in lines:
        right = x + font.getlength(text)
        items.append((text, [[x, y - 2], [right, y - 2], [right, y + 27], [x, y + 27]], 0.9))
    monkeypatch.setattr(ocr, "_rapid_items_for_image", lambda image: items)
    monkeypatch.setattr(facsimile, "_ocr_engine", lambda conn: "rapidocr")


def _dark_pixels(png: bytes, box) -> int:
    import numpy as np
    from PIL import Image

    with Image.open(io.BytesIO(png)) as image:
        return int((np.asarray(image.crop(box)).min(axis=2) < 128).sum())  # 深色像素（含彩色字）


def test_facsimile_translates_image_with_ocr(conn, tmp_path, cache, monkeypatch):
    """图片经 OCR 取行、拼成段落后翻译；底图擦掉译文块、保留原文块；原图原样输出。"""
    root = tmp_path / "inbox"
    root.mkdir()
    _make_image(root / "图版.png", IMAGE_LINES)
    location_id = _location(conn, root)
    monkeypatch.setattr(facsimile.model_settings, "load_settings", lambda conn: dict(MODEL))
    monkeypatch.setattr(knowledge, "_request",
                        lambda settings, messages, timeout, **kwargs: _numbered_reply(messages))
    _fake_ocr(monkeypatch, IMAGE_LINES)

    assert facsimile.status(conn, location_id)["page_count"] == 1
    facsimile.start(conn, location_id)
    done = _wait_done(conn, location_id)
    assert done["state"] == "done", done
    units = done["pages"][0]["units"]
    # 参考文献保留原文；两栏各成一段；段末短行之后另起一段
    assert sorted((round(unit["rect"][0]), round(unit["rect"][1])) for unit in units) == [
        (60, 198), (60, 298), (560, 198)]
    assert all(item["text"].startswith("译文") for unit in units for item in unit["items"])
    assert [len(unit["items"]) for unit in units] == [1, 1, 1]
    paragraph = next(unit for unit in units if round(unit["rect"][1]) == 198 and unit["rect"][0] < 100)
    assert paragraph["orig"].endswith("Young fish feed on algae.")  # 三行拼成一段
    assert int(paragraph["color"][1:3], 16) < 64 and int(paragraph["color"][5:7], 16) > 128

    orig = facsimile.page_image(conn, location_id, 1, "orig")
    bg = facsimile.page_image(conn, location_id, 1, "bg")
    assert orig.startswith(PNG_HEAD) and bg.startswith(PNG_HEAD)
    refs = (60, 58, 400, 142)
    assert _dark_pixels(orig, refs) > 0 and _dark_pixels(bg, refs) == _dark_pixels(orig, refs)
    for box in [(60, 198, 540, 282), (60, 298, 540, 322), (560, 198, 799, 282)]:
        assert _dark_pixels(orig, box) > 0
        assert _dark_pixels(bg, box) == 0, box  # 译文块的字迹擦干净了


def test_facsimile_image_pages_and_errors(conn, tmp_path, cache, monkeypatch):
    """多帧图片每帧算一页；不支持的格式、识别不到文字的图片给出明确错误。"""
    root = tmp_path / "inbox"
    root.mkdir()
    _make_image(root / "扫描件.tif", frames=2)
    _make_image(root / "空白.png")
    _make_image(root / "动图.gif")
    _location(conn, root)
    locations = {Path(row["path"]).suffix: row["location_id"] for row in
                 conn.execute("SELECT location_id, path FROM asset_locations")}
    assert facsimile.status(conn, locations[".tif"])["page_count"] == 2
    with pytest.raises(ValueError):  # gif 等其他格式不在支持范围内
        facsimile.status(conn, locations[".gif"])
    monkeypatch.setattr(facsimile.model_settings, "load_settings", lambda conn: dict(MODEL))
    monkeypatch.setattr(ocr, "_rapid_items_for_image", lambda image: [])
    monkeypatch.setattr(facsimile, "_ocr_engine", lambda conn: "rapidocr")
    facsimile.start(conn, locations[".png"])
    state = _wait_done(conn, locations[".png"])
    assert state["state"] == "error", state
    assert "没有识别到可翻译的文字" in state["message"]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "apphome"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setattr(facsimile, "_cache_root", lambda: tmp_path / "cache")
    from shiyuan.api import app

    with TestClient(app) as test_client:
        yield test_client


def test_facsimile_api_rejects_bad_requests(client):
    assert client.get("/api/document/facsimile",
                      params={"location_id": "missing"}).status_code == 404
    assert client.post("/api/document/facsimile",
                       json={"location_id": "missing"}).status_code == 404
    assert client.get("/api/document/facsimile/page",
                      params={"location_id": "missing", "page": 1}).status_code == 404
    assert client.get("/api/document/facsimile/page",
                      params={"location_id": "x", "page": 1,
                              "kind": "odd"}).status_code == 422
