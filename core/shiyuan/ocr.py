"""L2 深度解析：默认用随包的 PP-OCRv6（RapidOCR）识别图片与无文本层 PDF。

精度优先：默认引擎为 RapidOCR，并对超高图片按水平带切分，保证小字分辨率；
Windows 系统 OCR 仅作为显式选择或 RapidOCR 不可用时的回退。两者都本地运行、不联网。
识别结果只是"另一路文本来源"，按行保留像素坐标（x/y/w/h），PDF 页面定位到页码；
图片没有页码，但同样保留行坐标。混合版式 PDF 可以只识别缺失文本层的页。
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import sqlite3
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

IMAGE_EXTS = {"png", "jpg", "jpeg", "bmp", "tif", "tiff", "webp"}
OCR_EXTS = IMAGE_EXTS | {"pdf"}
MAX_PDF_PAGES = 30
MAX_PPTX_IMAGES = 20
MAX_PPTX_IMAGE_BYTES = 20 * 1024 * 1024

PREFERRED_LANGUAGES = ("zh-hans", "zh", "en-us", "en")

SETTINGS_KEY = "ocr"
POLICIES = {"rapidocr"}
# 强制锁定随包分发的离线 PP-OCRv6 small，不再开放引擎切换选项。
DEFAULT_SETTINGS = {"policy": "rapidocr"}
ENGINE_LABELS = {
    "windows": "Windows OCR",
    "rapidocr": "PP-OCRv6 small",
}

_CJK = r"\u4e00-\u9fff"

_ENGINE_CACHE: tuple[float, dict] | None = None
_RAPID_AVAILABLE: bool | None = None
_RAPID_ENGINE = None
_RAPID_LOCK = threading.Lock()


@dataclass
class Section:
    text: str
    page: int | None = None
    sheet: str | None = None
    boxes: list[list[int]] | None = None  # 与 text 的分行一一对应：[x, y, w, h]


class OcrUnavailable(RuntimeError):
    """系统没有可用的 OCR 引擎或语言包。"""


class OcrEmptyFile(RuntimeError):
    """文件为空或没有可解码的图像数据；应记为 empty，而不是 failed。"""


class OcrImageTooLarge(RuntimeError):
    """图片过大，预处理阶段无法安全读取。"""


WINDOWS_MAX_IMAGE_DIM = 10000
WINDOWS_TILE_TRIGGER = 20000
WINDOWS_TILE_SIZE = 8000
WINDOWS_TILE_OVERLAP = 200
MAX_PREPROCESS_PIXELS = 800_000_000

# RapidOCR 精度参数：检测输入的最短边提高到 1280（默认 736 会把整页小字压糊），
# 超高图片再按 1400px 水平带重叠切分，保证每行文字在检测时仍有足够像素高度。
RAPID_SETTINGS = {
    "Det.limit_side_len": 1280,
    "Global.max_side_len": 3000,
}
RAPID_TILE_HEIGHT = 1400
RAPID_TILE_OVERLAP = 120
RAPID_TILE_TRIGGER = 1800
MAX_RAPID_PIXELS = 120_000_000


def _language_tags() -> list[str]:
    from winsdk.windows.media.ocr import OcrEngine

    return [str(language.language_tag) for language in OcrEngine.available_recognizer_languages]


def rapidocr_available() -> bool:
    """RapidOCR/PP-OCRv6 是否随包可用；不可用时自动回退 Windows OCR。"""
    global _RAPID_AVAILABLE
    if _RAPID_AVAILABLE is None:
        try:
            import rapidocr  # noqa: F401
        except Exception:
            _RAPID_AVAILABLE = False
        else:
            _RAPID_AVAILABLE = True
    return _RAPID_AVAILABLE


def _windows_info() -> dict:
    global _ENGINE_CACHE
    now = time.monotonic()
    if _ENGINE_CACHE is not None and now - _ENGINE_CACHE[0] < 30:
        return _ENGINE_CACHE[1]
    try:
        tags = _language_tags()
    except Exception as exc:  # winsdk 缺失、系统版本过低等
        info = {"available": False, "engine": "windows-ocr", "label": ENGINE_LABELS["windows"],
                "languages": [], "message": f"Windows OCR 不可用：{exc}"}
    else:
        info = {
            "available": bool(tags),
            "engine": "windows-ocr",
            "label": ENGINE_LABELS["windows"],
            "languages": tags,
            "message": None if tags else "系统未安装 OCR 语言包（设置 → 时间和语言 → 语言 → 可选功能）",
        }
    _ENGINE_CACHE = (now, info)
    return info


def engine_info(engine: str = "windows") -> dict:
    if engine == "rapidocr":
        available = rapidocr_available()
        return {
            "available": available,
            "engine": "rapidocr",
            "label": ENGINE_LABELS["rapidocr"],
            "languages": ["zh-Hans", "en"] if available else [],
            "message": None if available else "未安装 RapidOCR（需要 rapidocr + onnxruntime 与 PP-OCRv6 模型）",
        }
    return _windows_info()


# ---------------------------------------------------------------- 策略设置

def load_settings(conn: sqlite3.Connection) -> dict:
    # 无论历史数据库是否曾保存过 windows 策略，统一强制使用内置 PP-OCRv6（rapidocr）。
    return dict(DEFAULT_SETTINGS)


def public_settings(conn: sqlite3.Connection) -> dict:
    return {
        "policy": "rapidocr",
        "engines": [engine_info("rapidocr")],
    }


def update_settings(conn: sqlite3.Connection, payload: dict) -> dict:
    policy = payload.get("policy")
    if policy is not None and policy not in POLICIES:
        raise ValueError("OCR 引擎已固定使用内置 PP-OCRv6 small，不支持切换其他引擎")
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, json.dumps(DEFAULT_SETTINGS, ensure_ascii=False)),
    )
    conn.commit()
    return public_settings(conn)


def plan_engines(conn: sqlite3.Connection) -> dict:
    """返回策略与可用性，供 indexer 做按文件路由。"""
    settings = load_settings(conn)
    return {
        "policy": settings["policy"],
        "windows": engine_info()["available"],
        "rapidocr": rapidocr_available(),
    }


def _create_engine():
    from winsdk.windows.globalization import Language
    from winsdk.windows.media.ocr import OcrEngine

    tags = _language_tags()
    for preferred in PREFERRED_LANGUAGES:
        for tag in tags:
            if tag.lower().startswith(preferred):
                engine = OcrEngine.try_create_from_language(Language(tag))
                if engine is not None:
                    return engine
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise OcrUnavailable("系统未安装可用的 OCR 语言包")
    return engine


def normalize(text: str) -> str:
    """OCR 常在汉字之间、数字与指数之间插入空格，检索前先收紧。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])", "", text)
    text = re.sub(r"(?<=\d)\s+(?=[eE][+-]?\d)", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _line_box(line) -> list[int] | None:
    rects = [word.bounding_rect for word in line.words]
    if not rects:
        return None
    left = min(rect.x for rect in rects)
    top = min(rect.y for rect in rects)
    right = max(rect.x + rect.width for rect in rects)
    bottom = max(rect.y + rect.height for rect in rects)
    return [int(round(left)), int(round(top)),
            int(round(right - left)), int(round(bottom - top))]


def _section(result, page: int | None) -> Section | None:
    """把识别结果转成「按行文本 + 行坐标」；坐标只在本次识别内有效。"""
    lines: list[str] = []
    boxes: list[list[int]] = []
    for line in result.lines:
        text = normalize(line.text)
        if not text:
            continue
        box = _line_box(line)
        lines.append(text)
        boxes.append(box if box is not None else [0, 0, 0, 0])
    text = "\n".join(lines)
    if not text.strip():
        return None
    return Section(text=text, page=page, boxes=boxes)


async def _recognize_image(engine, path: Path) -> Section | None:
    from winsdk.windows.graphics.imaging import BitmapDecoder
    from winsdk.windows.storage import StorageFile

    file = await StorageFile.get_file_from_path_async(str(path))
    stream = await file.open_async(0)  # FileAccessMode.Read
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(bitmap)
    return _section(result, None)


async def _recognize_pdf(engine, path: Path, max_pages: int,
                         skip_pages: set[int] | None = None) -> list[Section]:
    from winsdk.windows.data.pdf import PdfDocument
    from winsdk.windows.graphics.imaging import BitmapDecoder
    from winsdk.windows.storage import StorageFile
    from winsdk.windows.storage.streams import InMemoryRandomAccessStream

    skip = skip_pages or set()
    file = await StorageFile.get_file_from_path_async(str(path))
    document = await PdfDocument.load_from_file_async(file)
    sections: list[Section] = []
    for index in range(min(document.page_count, max_pages)):
        page_number = index + 1
        if page_number in skip:
            continue
        page = document.get_page(index)
        try:
            stream = InMemoryRandomAccessStream()
            await page.render_to_stream_async(stream)
            stream.seek(0)
            decoder = await BitmapDecoder.create_async(stream)
            bitmap = await decoder.get_software_bitmap_async()
            result = await engine.recognize_async(bitmap)
            section = _section(result, page_number)
            if section is not None:
                sections.append(section)
        finally:
            page.close()
    return sections


def _temp_png(image) -> Path:
    import tempfile

    handle = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    path = Path(handle.name)
    handle.close()
    image.save(path, format="PNG")
    return path


def _windows_tiles(path: Path) -> list[tuple[Path, int, int, Path | None]]:
    """把超过 Windows OCR 上限的图片缩放或切块，返回 (图片, x偏移, y偏移, 临时文件)。

    Windows OCR 的 max_image_dimension 为 10000；13k 以上的科研图很常见。
    普通超大图先整体缩放；极宽/极高的图按 8000px 重叠切块，保留小字。
    """
    try:
        from PIL import Image
    except ImportError as exc:
        raise OcrUnavailable("缺少 Pillow，无法处理超大图片") from exc
    Image.MAX_IMAGE_PIXELS = None
    try:
        with Image.open(path) as image:
            width, height = image.size
            if width <= 0 or height <= 0:
                raise OcrEmptyFile("图片尺寸为 0")
            if max(width, height) <= WINDOWS_MAX_IMAGE_DIM:
                return [(path, 0, 0, None)]
            if max(width, height) <= WINDOWS_TILE_TRIGGER or width * height > MAX_PREPROCESS_PIXELS:
                scale = WINDOWS_MAX_IMAGE_DIM / max(width, height)
                size = (max(1, round(width * scale)), max(1, round(height * scale)))
                resized = image.convert("RGB").resize(size, Image.LANCZOS)
                temp = _temp_png(resized)
                return [(temp, 0, 0, temp)]
            step = WINDOWS_TILE_SIZE - WINDOWS_TILE_OVERLAP
            tiles: list[tuple[Path, int, int, Path | None]] = []
            try:
                for top in range(0, height, step):
                    for left in range(0, width, step):
                        box = (
                            left, top,
                            min(left + WINDOWS_TILE_SIZE, width),
                            min(top + WINDOWS_TILE_SIZE, height),
                        )
                        tile = image.crop(box).convert("RGB")
                        temp = _temp_png(tile)
                        tiles.append((temp, left, top, temp))
            except Exception:
                for _, _, _, temp in tiles:
                    if temp is not None:
                        temp.unlink(missing_ok=True)
                raise
            return tiles
    except MemoryError as exc:
        raise OcrImageTooLarge("图片过大，内存不足，无法预处理") from exc


def extract_image(path: str | Path) -> list[Section]:
    source = Path(path)
    if source.stat().st_size == 0:
        raise OcrEmptyFile("文件为空（0 字节）")
    tiles = _windows_tiles(source)
    engine = _create_engine()
    texts: list[str] = []
    boxes: list[list[int]] = []
    try:
        for tile_path, offset_x, offset_y, _ in tiles:
            section = asyncio.run(_recognize_image(engine, tile_path))
            if section is None:
                continue
            texts.append(section.text)
            for box in (section.boxes or []):
                boxes.append([box[0] + offset_x, box[1] + offset_y, box[2], box[3]])
    finally:
        for _, _, _, temp in tiles:
            if temp is not None:
                temp.unlink(missing_ok=True)
    if not texts:
        return []
    return [Section(text="\n".join(texts), page=None, boxes=boxes or None)]


def extract_pdf(path: str | Path, max_pages: int = MAX_PDF_PAGES,
                skip_pages: set[int] | None = None) -> list[Section]:
    engine = _create_engine()
    return asyncio.run(_recognize_pdf(engine, Path(path), max_pages, skip_pages))


# ---------------------------------------------------------------- RapidOCR

def _rapid_engine():
    global _RAPID_ENGINE
    if _RAPID_ENGINE is None:
        from rapidocr import RapidOCR

        _RAPID_ENGINE = RapidOCR(params=RAPID_SETTINGS)
    return _RAPID_ENGINE


def _run_rapid(content) -> list[tuple[str, list, float]]:
    """单次识别，返回（文本, 四边形坐标, 置信度）列表。"""
    with _RAPID_LOCK:
        result = _rapid_engine()(content)
    texts = getattr(result, "txts", None)
    boxes = getattr(result, "boxes", None)
    if texts is None or boxes is None:
        return []
    scores = getattr(result, "scores", None)
    items: list[tuple[str, list, float]] = []
    for index, (text, poly) in enumerate(zip(list(texts), list(boxes))):
        value = normalize(str(text))
        if not value or not len(poly):
            continue
        score = float(scores[index]) if scores is not None else 1.0
        items.append((value, [[float(x), float(y)] for x, y in poly], score))
    return items


def _xy_cut_ocr_boxes(
    boxes: list[tuple[float, float, float, float, float, float, str, list]],
    *,
    min_gutter: float,
    line_tol: float,
    depth: int = 0,
) -> list[tuple[str, list]]:
    """递归 XY-Cut 排序 OCR 文本框：先检测多行垂直栏间槽，无垂直槽时再按通栏/大空白带水平切分。"""
    if len(boxes) <= 1 or depth >= 14:
        return [(b[6], b[7]) for b in sorted(boxes, key=lambda b: (b[4], b[5]))]

    x_min = min(b[0] for b in boxes)
    x_max = max(b[2] for b in boxes)
    span_w = max(x_max - x_min, 1.0)
    heights = sorted(max(b[3] - b[1], 1.0) for b in boxes)
    med_h = heights[len(heights) // 2]

    # 1. 优先尝试垂直栏间槽切分（左右均需跨多行，避免把同行左右两段拆成两栏）
    by_x = sorted(boxes, key=lambda b: (b[0], b[1]))
    max_x1 = by_x[0][2]
    best_x_split = -1
    best_x_gap = -1.0
    for i in range(1, len(by_x)):
        gap = by_x[i][0] - max_x1
        if gap >= min_gutter and gap > best_x_gap and i >= 2 and (len(by_x) - i) >= 2:
            left_span = max(b[3] for b in by_x[:i]) - min(b[1] for b in by_x[:i])
            right_span = max(b[3] for b in by_x[i:]) - min(b[1] for b in by_x[i:])
            if left_span > med_h * 1.4 and right_span > med_h * 1.4:
                best_x_gap = gap
                best_x_split = i
        if by_x[i][2] > max_x1:
            max_x1 = by_x[i][2]
    if best_x_split > 0:
        return (
            _xy_cut_ocr_boxes(by_x[:best_x_split], min_gutter=min_gutter, line_tol=line_tol, depth=depth + 1)
            + _xy_cut_ocr_boxes(by_x[best_x_split:], min_gutter=min_gutter, line_tol=line_tol, depth=depth + 1)
        )

    # 2. 无垂直槽时尝试水平切分（优先切分通栏标题与下方多栏区域的边界）
    by_y = sorted(boxes, key=lambda b: (b[1], b[0]))
    max_y1 = by_y[0][3]
    best_y_split = -1
    best_y_score = -1.0
    for i in range(1, len(by_y)):
        gap = by_y[i][1] - max_y1
        if gap >= -2.0:
            prev_wide = any((b[2] - b[0]) > span_w * 0.55 for b in by_y[:i])
            next_wide = any((b[2] - b[0]) > span_w * 0.55 for b in by_y[i:])
            spans_boundary = prev_wide != next_wide
            if spans_boundary or gap > med_h * 0.9:
                score = gap + (1000.0 if spans_boundary else 0.0)
                if score > best_y_score:
                    best_y_score = score
                    best_y_split = i
        if by_y[i][3] > max_y1:
            max_y1 = by_y[i][3]
    if best_y_split > 0:
        return (
            _xy_cut_ocr_boxes(by_y[:best_y_split], min_gutter=min_gutter, line_tol=line_tol, depth=depth + 1)
            + _xy_cut_ocr_boxes(by_y[best_y_split:], min_gutter=min_gutter, line_tol=line_tol, depth=depth + 1)
        )

    # 3. 原子栏内：按旋转后的基线聚类（同视觉行内按 x' 从左到右）
    by_cy = sorted(boxes, key=lambda b: (b[4], b[5]))
    grouped: list[list[tuple[float, float, float, float, float, float, str, list]]] = []
    for item in by_cy:
        if grouped:
            mean_y = sum(entry[4] for entry in grouped[-1]) / len(grouped[-1])
        if not grouped or abs(item[4] - mean_y) > line_tol:
            grouped.append([item])
        else:
            grouped[-1].append(item)
    ordered: list[tuple[str, list]] = []
    for group in grouped:
        group.sort(key=lambda item: item[5])
        ordered.extend((entry[6], entry[7]) for entry in group)
    return ordered


def order_rapid_items(items: list[tuple[str, list]]) -> list[tuple[str, list]]:
    """把 RapidOCR 的行按阅读顺序排序（支持竖排古籍、多栏/宽幅版面与倾斜行纠偏）。"""
    if not items:
        return []

    # 1. 检测竖排文本页（如中文线装古籍：多数多字框高宽比 > 1.5），按右→左分列、列内上→下排序
    multi_char = []
    vertical_boxes = 0
    widths = []
    for text, poly in items:
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        bw = max(xs) - min(xs)
        bh = max(ys) - min(ys)
        if len(text.strip()) >= 2:
            multi_char.append((bw, bh))
            if bh > max(bw, 1.0) * 1.5:
                vertical_boxes += 1
        widths.append(bw)

    if len(multi_char) >= 3 and (vertical_boxes / len(multi_char)) >= 0.6:
        med_w = sorted(widths)[len(widths) // 2] if widths else 20.0
        col_tol = max(12.0, med_w * 0.65)
        decorated_v = []
        for text, poly in items:
            xs = [p[0] for p in poly]
            ys = [p[1] for p in poly]
            decorated_v.append((sum(xs) / len(xs), sum(ys) / len(ys), text, poly))
        # 先按 x 从右到左聚列
        decorated_v.sort(key=lambda it: -it[0])
        cols: list[list[tuple[float, float, str, list]]] = []
        for item in decorated_v:
            if cols:
                mean_x = sum(e[0] for e in cols[-1]) / len(cols[-1])
            if not cols or abs(item[0] - mean_x) > col_tol:
                cols.append([item])
            else:
                cols[-1].append(item)
        ordered_v: list[tuple[str, list]] = []
        for col in cols:
            col.sort(key=lambda e: e[1])
            ordered_v.extend((e[2], e[3]) for e in col)
        return ordered_v

    # 2. 横排页面：用所有水平行的平均角度纠偏到水平坐标系
    sum_dx = sum_dy = 0.0
    for _, poly in items:
        (x0, y0), (x1, y1) = poly[0], poly[1]
        sum_dx += x1 - x0
        sum_dy += y1 - y0
    theta = math.atan2(sum_dy, sum_dx) if (sum_dx or sum_dy) else 0.0
    sin_t, cos_t = math.sin(theta), math.cos(theta)

    rot_boxes: list[tuple[float, float, float, float, float, float, str, list]] = []
    heights: list[float] = []
    for text, poly in items:
        rxs = [p[0] * cos_t + p[1] * sin_t for p in poly]
        rys = [-p[0] * sin_t + p[1] * cos_t for p in poly]
        rx0, rx1 = min(rxs), max(rxs)
        ry0, ry1 = min(rys), max(rys)
        cx = sum(rxs) / len(rxs)
        cy = sum(rys) / len(rys)
        heights.append(max(ry1 - ry0, 1.0))
        rot_boxes.append((rx0, ry0, rx1, ry1, cy, cx, text, poly))

    page_w = max(b[2] for b in rot_boxes) - min(b[0] for b in rot_boxes)
    med_h = sorted(heights)[len(heights) // 2] if heights else 18.0
    line_tol = max(8.0, min(18.0, med_h * 0.45))
    min_gutter = max(24.0, page_w * 0.025)
    return _xy_cut_ocr_boxes(rot_boxes, min_gutter=min_gutter, line_tol=line_tol)


def _poly_bbox(poly: list) -> list[int]:
    xs = [point[0] for point in poly]
    ys = [point[1] for point in poly]
    left, top = min(xs), min(ys)
    return [int(round(left)), int(round(top)),
            int(round(max(xs) - left)), int(round(max(ys) - top))]


def _same_line(a: list[int], b: list[int]) -> bool:
    """两个文本框是否指向同一视觉行（用于去掉切带重叠区的重复识别）。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    vertical = min(ay + ah, by + bh) - max(ay, by)
    horizontal = min(ax + aw, bx + bw) - max(ax, bx)
    return vertical > 0.5 * min(ah, bh) and horizontal > 0.5 * min(aw, bw)


def _merge_rapid_items(items: list[tuple[str, list, float]]) -> list[tuple[str, list, float]]:
    """合并分带结果：重叠区同一行只保留更完整（更高）或置信度更高的一条。"""
    kept: list[tuple[str, list, float]] = []
    boxes: list[list[int]] = []
    for item in items:
        box = _poly_bbox(item[1])
        for index, existing in enumerate(boxes):
            if not _same_line(box, existing):
                continue
            if box[3] > existing[3] * 1.3 or (box[3] >= existing[3] * 0.7
                                             and item[2] > kept[index][2]):
                kept[index] = item
                boxes[index] = box
            break
        else:
            kept.append(item)
            boxes.append(box)
    return kept


def _rapid_items_for_image(image) -> list[tuple[str, list, float]]:
    """识别 PIL 图片；超高图片按水平带切分，避免整页缩放把小字压糊。"""
    width, height = image.size
    if width <= 0 or height <= 0:
        raise OcrEmptyFile("图片尺寸为 0")
    if width * height > MAX_RAPID_PIXELS:
        from PIL import Image

        scale = (MAX_RAPID_PIXELS / (width * height)) ** 0.5
        image = image.resize((max(1, int(width * scale)), max(1, int(height * scale))),
                             Image.LANCZOS)
        width, height = image.size
    if height <= RAPID_TILE_TRIGGER:
        return _run_rapid(image)
    items: list[tuple[str, list, float]] = []
    step = RAPID_TILE_HEIGHT - RAPID_TILE_OVERLAP
    for top in range(0, height, step):
        bottom = min(top + RAPID_TILE_HEIGHT, height)
        band = image.crop((0, top, width, bottom)).convert("RGB")
        for text, poly, score in _run_rapid(band):
            items.append((text, [[x, y + top] for x, y in poly], score))
        if bottom >= height:
            break
    return _merge_rapid_items(items) if items else []


def _rapid_section(items: list[tuple[str, list, float]], page: int | None) -> Section | None:
    ordered = order_rapid_items([(text, poly) for text, poly, _ in items])
    if not ordered:
        return None
    return Section(
        text="\n".join(text for text, _ in ordered),
        page=page,
        boxes=[_poly_bbox(poly) for _, poly in ordered],
    )


def extract_image_rapid(path: str | Path) -> list[Section]:
    from PIL import Image

    source = Path(path)
    if source.stat().st_size == 0:
        raise OcrEmptyFile("文件为空（0 字节）")
    Image.MAX_IMAGE_PIXELS = None
    with Image.open(source) as image:
        items = _rapid_items_for_image(image.convert("RGB"))
    section = _rapid_section(items, None)
    return [section] if section is not None else []


def extract_pdf_rapid(path: str | Path, max_pages: int = MAX_PDF_PAGES,
                      skip_pages: set[int] | None = None) -> list[Section]:
    import pypdfium2 as pdfium

    skip = skip_pages or set()
    document = pdfium.PdfDocument(str(path))
    sections: list[Section] = []
    try:
        for index in range(min(len(document), max_pages)):
            page_number = index + 1
            if page_number in skip:
                continue
            page = document[index]
            try:
                image = page.render(scale=2.0).to_pil()
            finally:
                page.close()
            section = _rapid_section(_rapid_items_for_image(image), page_number)
            if section is not None:
                sections.append(section)
    finally:
        document.close()
    return sections


def _iter_picture_shapes(shapes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _iter_picture_shapes(shape.shapes)
        elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
            yield shape


def extract_pptx(path: str | Path, rapid: bool = False) -> list[Section]:
    """识别 PPTX 内嵌图片中的文字，页码对应幻灯片序号。"""
    from pptx import Presentation

    presentation = Presentation(str(path))
    sections: list[Section] = []
    used = 0
    for index, slide in enumerate(presentation.slides, start=1):
        texts: list[str] = []
        for shape in _iter_picture_shapes(slide.shapes):
            if used >= MAX_PPTX_IMAGES:
                break
            try:
                image = shape.image
                ext = (image.ext or "").lower()
                blob = image.blob
            except Exception:
                continue
            if ext not in IMAGE_EXTS or len(blob) > MAX_PPTX_IMAGE_BYTES:
                continue
            used += 1
            with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as handle:
                temp_path = Path(handle.name)
                handle.write(blob)
            try:
                result = extract_image_rapid(temp_path) if rapid else extract_image(temp_path)
            except OcrUnavailable:
                raise
            except Exception:
                result = []
            finally:
                temp_path.unlink(missing_ok=True)
            text = "\n".join(section.text for section in result if section.text.strip()).strip()
            if text:
                texts.append(text)
        if texts:
            sections.append(Section(text="\n".join(texts), page=index))
    return sections


def quality_of(sections: list[Section]) -> str:
    text = "".join(section.text for section in sections)
    if not text.strip():
        return "empty"
    # OCR 结果里常见大量单字空格或替换字符；这里只做粗粒度判断。
    if text.count("\ufffd") > max(10, len(text) * 0.05):
        return "low"
    return "good"
