"""版式还原译文：去字底图 + 按原坐标定位的译文（预览页「版式译文」用）。

- 分析：PDF 直接按页取文字块；图片（多帧图片的每一帧各算一页）先用 OCR 取文字行，
  再拼成段落。然后判断哪些块保留原文（页眉、作者行、参考文献、网址等）；
- 底图：需要翻译的块整块脱敏（只删文字，保留图片与线条）后渲染；图片用周边像素补全；
- 翻译：块内条目按批发给已配置的生成模型，失败对半拆批，单条失败保留原文；
- 缓存：译文、版面结果与页面图按文件签名缓存在应用数据目录，文件变了自动失效。
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import shutil
import statistics
import threading
from pathlib import Path

from . import config, knowledge, model_settings, ocr

MAX_PAGES = 100  # 整篇翻译的页数上限，避免超长文档占用过久
IMAGE_RENDER_SIDE = 4000  # 图片页生成页面图时最长边的像素上限
INK_CONTRAST = 48  # 像素与底色的最大通道差超过它，算作文字笔画
OCR_FONT_RATIO = 0.8  # OCR 行框比字形高：行高乘以它作为译文字号
LAYOUT_PERCENT = 5   # 版式分析在总进度中占的比例
TRANSLATE_PERCENT = 90  # 翻译在总进度中占的比例；其余留给界面生成页面图
BATCH_ITEMS = 24
BATCH_CHARS = 3200
BOLD, ITALIC = 16, 2
BOLD_FONT = re.compile(r"bold|black|heavy|semibold|demi", re.I)
URL_RE = re.compile(r"(?:https?://|www\.)\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|10\.\d{4,9}/\S+", re.I)
LATIN_NAME = re.compile(r"^[A-Z][a-z]+ [a-z]+(?: [a-z]+)?\.?$")

SYSTEM = (
    "你是专业的学术文献译者（英译中）。用户消息由若干条带编号的段落组成，每条以「【n】」开头，"
    "条目之间用一个空行分隔。请把每一条翻译成简体中文，按原编号顺序输出，每条格式为「【n】译文」，"
    "条目之间用一个空行分隔。\n"
    "要求：\n"
    "1. 忠实原意，术语准确，符合中文科技论文的表达习惯，语句通顺。\n"
    "2. 数字、单位、百分比、化学式、基因/蛋白名称、物种拉丁学名、人名、软件与数据库名称、机构缩写、"
    "邮箱、网址、DOI 以及文献引用标注（如 [1,2]、[5–7]、a,b,1、*、**）保持原样，不要翻译或改写。\n"
    "3. Fig. 1 译为「图 1」，Table 1 译为「表 1」，Section 3.2 译为「3.2 节」。\n"
    "4. 不要合并、拆分或遗漏任何条目，不要添加解释、注释或译文以外的任何内容。"
)

_state = {"location_id": None, "running": False, "stage": None,
          "done": 0, "total": 0, "percent": 0, "error": None}
_lock = threading.Lock()


class Busy(RuntimeError):
    """已有别的文档正在翻译。"""


def _fitz():
    import fitz

    return fitz


def _cache_root() -> Path:
    return config.app_home() / "cache" / "facsimile"


# ---------------------------------------------------------------- 页面分析

def _join_lines(texts):
    """把多行拼成一段：行尾软连字符/断词连字符直接拼接，其余用空格连接。"""
    out = ""
    for text in texts:
        if not out:
            out = text
        elif out.endswith("\u00ad"):
            out = out[:-1] + text.lstrip()
        elif _unfinished_url(out):
            out = out + text.lstrip()  # 网址折行：连字符要保留
        elif out.endswith("-") and text[:1].islower():
            out = out[:-1] + text
        else:
            out = out.rstrip() + " " + text.lstrip()
    # 字距拉开的小标题（A R T I C L E  I N F O）：合并成正常单词
    if len(re.findall(r"(?:^| )[A-Za-z](?= |$)", out)) >= 4 and len(out) < 60:
        out = re.sub(r"(?<=[A-Za-z]) (?=[A-Za-z])", "", out)
    return re.sub(r"\s+", " ", out).strip()


def _unfinished_url(text):
    """行尾是不是没写完的网址（下一行接着路径）。"""
    match = re.search(r"(?:https?://|doi:\s*)(\S*)$", text, re.I)
    return bool(match) and (match.group(1)[-1:] in "./-" or "/" not in match.group(1))


def _leading_mark(line, size):
    first = line["spans"][0]
    return first["size"] < 0.8 * size and len(first["text"].strip()) <= 4


def _split_items(lines, size):
    """把块内的行分成译文条目：按行首上标角标分组；短行列表逐行；其余整块成段。"""
    if any(_leading_mark(line, size) for line in lines):
        groups = []
        for line in lines:
            if not groups or _leading_mark(line, size):
                groups.append([line])
            else:
                groups[-1].append(line)
        return groups
    widths = [line["rect"].width for line in lines]
    widest = max(widths)
    link_line = any(URL_RE.search(line["text"]) and len(
        re.findall(r"[A-Za-z]{2,}", URL_RE.sub(" ", line["text"]))) < 2 for line in lines)
    # 短行列表（除末行外有明显的短行）或两三行的块里含纯网址行 -> 逐行
    if len(lines) >= 3 and any(width < 0.75 * widest for width in widths[:-1]) \
            or len(lines) <= 3 and len(lines) >= 2 and link_line:
        groups = []
        for line in lines:
            if groups and _unfinished_url(" ".join(item["text"] for item in groups[-1])):
                groups[-1].append(line)
            else:
                groups.append([line])
        return groups
    return [lines]


def _align_of(rect, lines):
    """对齐方式：多行两端顶满为两端对齐；行中线对齐为居中；所有行右缘对齐为右对齐。"""
    if len(lines) < 2:
        return "left"
    flush = [line for line in lines
             if abs(line["rect"].x0 - rect.x0) < 3 and abs(line["rect"].x1 - rect.x1) < 3]
    if len(lines) >= 3 and len(flush) >= 2:
        return "justify"
    center = (rect.x0 + rect.x1) / 2
    wide = [line for line in lines if line["rect"].width >= 0.5 * rect.width]
    if len(wide) >= 2 and max(abs((line["rect"].x0 + line["rect"].x1) / 2 - center) for line in wide) < 3:
        return "center"
    if all(abs(line["rect"].x1 - rect.x1) < 3 for line in lines) and min(line["rect"].x0 for line in lines) > rect.x0 + 3:
        return "right"
    return "left"


def analyze(page) -> list[dict]:
    """返回需要翻译的文字块：整块脱敏后由译文条目覆盖；其余文字留在底图里。"""
    fitz = _fitz()
    if isinstance(page, _ImagePage):
        return _analyze_image(page)
    units = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        lines = []
        for line in block["lines"]:
            direction = line["dir"]
            if abs(direction[0] - 1) > 0.01 or abs(direction[1]) > 0.01:
                lines = None  # 竖排/旋转文字：保持原样留在底图
                break
            spans = [span for span in line["spans"] if span["text"].strip()]
            if spans:
                lines.append({
                    "rect": fitz.Rect(line["bbox"]), "spans": spans,
                    "text": "".join(span["text"] for span in line["spans"]).replace("\u200b", "").strip(),
                })
        if not lines:
            continue
        unit = _unit_from_lines(lines, fitz.Rect(block["bbox"]), page, positional=True)
        if unit:
            units.append(unit)
    return units


def _unit_from_lines(lines, rect, page, positional: bool) -> dict | None:
    """把一个文字块整理成译文单元；应保留原文的返回 None。

    positional：PDF 页以磅为单位，可按位置判断页眉与首页顶部的短标题；
    图片页的坐标是像素，只按内容判断。
    """
    height = page.rect.height
    fitz = _fitz()
    spans = [span for line in lines for span in line["spans"]]
    sizes: dict[float, int] = {}
    colors: dict[int, int] = {}
    for span in spans:
        key = round(span["size"] * 2) / 2
        sizes[key] = sizes.get(key, 0) + len(span["text"].strip())
        colors[span["color"]] = colors.get(span["color"], 0) + len(span["text"])
    size = max(sizes, key=sizes.get)
    total = sum(len(span["text"].strip()) for span in spans) or 1
    sup = sum(1 for span in spans if span["size"] < 0.8 * size)
    bold = sum(len(span["text"].strip()) for span in spans
               if span["flags"] & BOLD or BOLD_FONT.search(span["font"])) / total
    ital = sum(len(span["text"].strip()) for span in spans
               if span["flags"] & ITALIC or "Italic" in span["font"]) / total
    plain = _join_lines([line["text"] for line in lines])
    words = re.findall(r"[A-Za-z]{2,}", URL_RE.sub(" ", plain))
    links = len(URL_RE.findall(plain))
    # 拉丁学名的判断：粗体的两词短语多半是标题（如 Data availability），不算学名
    latin_name = bool(LATIN_NAME.match(plain)) and bold < 0.6
    keep = (not words or latin_name
            or (links and len(words) < 4)
            or (positional and (rect.y1 < 50
                or (page.number == 0 and rect.y1 < 0.17 * height
                    and len(words) <= 3 and not links))))
    if sup >= 5 and ital < 0.5 and not re.search(r"[.!?]$", plain):
        keep = True  # 作者行：大量上标角标、没有句号
    refs = sum(1 for line in lines if re.match(r"^\[\d+\]", line["text"]))
    if refs >= 3 and refs * 5 >= len(lines):
        keep = True  # 参考文献列表：保留原文
    if keep:
        return None
    align = _align_of(rect, lines)
    latin = len(re.findall(r"[A-Za-z]", plain))
    if align == "justify" and latin > 0.35 * max(1, len(plain.replace(" ", ""))):
        align = "left"  # 拉丁学名多的段落两端对齐会出现大空隙
    unit = {
        "rect": [round(value, 2) for value in rect],
        "size": size, "bold": bold >= 0.6,
        "color": "#%06x" % max(colors, key=colors.get),
        "align": align, "orig": plain, "items": [],
    }
    for group in _split_items(lines, size):
        item_rect = fitz.Rect(group[0]["rect"])
        for line in group[1:]:
            item_rect |= line["rect"]
        first = group[0]["spans"][0]
        item = {
            "rect": [round(value, 2) for value in item_rect],
            "text": _join_lines([line["text"] for line in group]),
            "orig": _join_lines([line["text"] for line in group]),
            "mark": first["text"].strip() if first["size"] < 0.8 * size
            and len(first["text"].strip()) <= 4 else "",
            "indent": 0,
        }
        # 首行缩进：首行比其余行靠右，且不是以脚注符号开头（那通常是悬挂缩进）
        if len(group) >= 2 and group[0]["rect"].x0 > rect.x0 + 3 and not item["mark"] \
                and not group[0]["text"].startswith(("*", "†", "‡")) \
                and all(abs(line["rect"].x0 - rect.x0) < 3 for line in group[1:]):
            item["indent"] = round(group[0]["rect"].x0 - rect.x0, 2)
        unit["items"].append(item)
    return unit


# ---------------------------------------------------------------- 图片页

class _ImagePage:
    """图片的一帧：当作一页处理，坐标单位为像素（与 PDF 页的磅同等对待）。"""

    def __init__(self, frame, number: int, engine: str | None):
        self.image = frame
        self.number = number
        self.engine = engine
        self.rect = _fitz().Rect(0, 0, frame.width, frame.height)


class _ImageDocument:
    """图片文档：多帧图片（如多页 TIFF）的每一帧各算一页，用到时才解码。"""

    def __init__(self, path: Path, engine: str | None):
        from PIL import Image

        try:
            self._image = Image.open(path)
            self.page_count = getattr(self._image, "n_frames", 1)
        except Exception as exc:  # noqa: BLE001 - 损坏的文件统一按无法读取处理
            raise ValueError("图片无法读取") from exc
        self._engine = engine

    def __getitem__(self, index: int) -> _ImagePage:
        from PIL import ImageOps

        try:
            self._image.seek(index)
            # 按 EXIF 方向摆正，与图片查看器显示的一致
            frame = ImageOps.exif_transpose(self._image).convert("RGB")
        except Exception as exc:  # noqa: BLE001 - 损坏的文件统一按无法读取处理
            raise ValueError("图片无法读取") from exc
        return _ImagePage(frame, index, self._engine)

    def close(self) -> None:
        self._image.close()


def _is_image(path: Path) -> bool:
    return path.suffix.lower().lstrip(".") in ocr.IMAGE_EXTS


def _ocr_engine(conn) -> str:
    """按 OCR 设置与引擎可用性，选出图片页文字识别用的引擎。"""
    from . import indexer  # 延迟导入：索引模块较重，且只在处理图片时需要

    engine = indexer._route_engine("", 0, ocr.plan_engines(conn))
    if engine is None:
        raise ValueError("没有可用的 OCR 引擎：请安装 RapidOCR，或在系统里添加 OCR 语言包")
    return engine


def _ocr_lines(page: _ImagePage) -> list[dict]:
    """识别一帧图片里的文字行：rect 为行框（像素），字号按行高估算。"""
    image = page.image
    scale = 1.0
    pixels = image.width * image.height
    if pixels > ocr.MAX_RAPID_PIXELS:  # 缩到识别模块的上限以内，坐标再换算回来
        scale = (ocr.MAX_RAPID_PIXELS / pixels) ** 0.5
        image = image.resize((max(1, round(image.width * scale)),
                              max(1, round(image.height * scale))))
    try:
        if page.engine == "rapidocr":
            section = ocr._rapid_section(ocr._rapid_items_for_image(image), None)
        else:
            temp = ocr._temp_png(image)
            try:
                sections = ocr.extract_image(temp)
            finally:
                temp.unlink(missing_ok=True)
            section = sections[0] if sections else None
    except ocr.OcrUnavailable as exc:
        raise ValueError(f"OCR 不可用：{exc}") from exc
    fitz = _fitz()
    lines = []
    texts = section.text.split("\n") if section else []
    for text, (x, y, width, height) in zip(texts, section.boxes if section else []):
        if not text.strip() or width <= 0 or height <= 0:
            continue
        rect = fitz.Rect(x / scale, y / scale, (x + width) / scale, (y + height) / scale)
        lines.append({
            "rect": rect, "text": text,
            "spans": [{"text": text, "size": round(rect.height * OCR_FONT_RATIO, 2),
                       "flags": 0, "font": "", "color": 0}],
        })
    return lines


def _group_lines(lines: list[dict]) -> list[list[dict]]:
    """把识别到的文字行拼成段落：接到上方最近的段落后面，条件是行距正常、字号相近、
    左右有重叠；行首明显缩进、或上一行是段末短行时另起一段。

    双栏版面里两栏的行按高度交错出现，靠「左右有重叠」把它们分到各自的段落。
    """
    blocks: list[list[dict]] = []
    for line in lines:
        best, best_gap = None, 0.0
        for block in blocks:
            last = block[-1]
            height = min(line["rect"].height, last["rect"].height)
            if not 0.7 <= line["rect"].height / last["rect"].height <= 1.4:
                continue  # 字号不同：标题与正文、正文与脚注
            gap = line["rect"].y0 - last["rect"].y1
            if len(block) >= 2:
                # 行距按本段已有行距推算，单倍、双倍行距的段落都能接上
                limit = 1.5 * statistics.median(
                    block[index]["rect"].y0 - block[index - 1]["rect"].y0
                    for index in range(1, len(block)))
            else:
                limit = 1.2 * height
            if not -0.5 * height <= gap <= limit:
                continue  # 离上一行太远（被图表或空行隔开），或与上一行重叠
            if line["rect"].x0 >= last["rect"].x1 or line["rect"].x1 <= last["rect"].x0:
                continue  # 左右并排：另一栏
            left = min([item["rect"].x0 for item in block[1:]] or [last["rect"].x0])
            if line["rect"].x0 > left + 1.2 * height:
                continue  # 行首缩进：新的一段
            if best is None or gap < best_gap:
                best, best_gap = block, gap
        if best is not None:
            widest = max(item["rect"].width for item in best)
            if not (len(best) >= 2 and best[-1]["rect"].width < 0.75 * widest):
                best.append(line)
                continue
        blocks.append([line])  # 接不上，或上一行是段末短行：另起一段
    return blocks


def _clip(rect, width: int, height: int) -> tuple[int, int, int, int]:
    """文字框取整并限制在图片范围内。"""
    return (max(0, math.floor(rect.x0)), max(0, math.floor(rect.y0)),
            min(width, math.ceil(rect.x1)), min(height, math.ceil(rect.y1)))


def _local_background(rgb, box: tuple[int, int, int, int], pad: int = 4):
    """文字框四周一圈像素的中位数颜色，当作这块区域的底色；贴满整张图时返回 None。"""
    import numpy as np

    x0, y0, x1, y1 = box
    height, width = rgb.shape[:2]
    left, right, top, bottom = max(0, x0 - pad), min(width, x1 + pad), max(0, y0 - pad), min(height, y1 + pad)
    strips = [rgb[top:y0, left:right], rgb[y1:bottom, left:right],
              rgb[y0:y1, left:x0], rgb[y0:y1, x1:right]]
    ring = [strip.reshape(-1, 3) for strip in strips if strip.size]
    if not ring:
        return None
    return np.median(np.concatenate(ring), axis=0)


def _ink_color(image, rect) -> str:
    """文字颜色：块内与底色差得远的像素里，取较暗一半的中位数（抗锯齿边缘会冲淡颜色）。"""
    import numpy as np

    rgb = np.asarray(image)
    x0, y0, x1, y1 = _clip(rect, image.width, image.height)
    if x1 <= x0 or y1 <= y0:
        return "#000000"
    region = rgb[y0:y1, x0:x1].astype(np.int16)
    background = _local_background(rgb, (x0, y0, x1, y1))
    if background is None:
        background = np.median(region.reshape(-1, 3), axis=0)
    strokes = region[np.abs(region - background).max(axis=2) > INK_CONTRAST]
    if len(strokes) < 16:
        return "#000000"
    luminance = strokes @ np.array([299, 587, 114])
    color = np.median(strokes[luminance <= np.median(luminance)], axis=0).astype(int)
    return "#%02x%02x%02x" % tuple(color)


def _erase_text(frame, rects):
    """底图去字：文字框内与底色差得远的像素当作笔画，用周边像素补全（inpaint）；
    底色与文字分不开（深色底、照片上的字）时整块补全。"""
    import numpy as np
    from PIL import Image

    try:
        import cv2
    except ImportError:  # cv2 随 RapidOCR 安装；没有时退回用底色填平
        cv2 = None
    rgb = np.array(frame.convert("RGB"))
    height, width = rgb.shape[:2]
    for rect in rects:
        # 识别框常常贴着字形，上下各多擦 2 像素，免得下伸部（g、p、y）留边
        x0, y0, x1, y1 = _clip(_fitz().Rect(rect.x0 - 2, rect.y0 - 2, rect.x1 + 2, rect.y1 + 2),
                               width, height)
        if x1 <= x0 or y1 <= y0:
            continue
        region = rgb[y0:y1, x0:x1].astype(np.int16)
        background = _local_background(rgb, (x0, y0, x1, y1))
        if background is None:
            background = np.median(region.reshape(-1, 3), axis=0)
        mask = np.abs(region - background).max(axis=2) > INK_CONTRAST
        if mask.mean() > 0.5:
            mask = np.ones(mask.shape, dtype=bool)
        if cv2 is None:
            rgb[y0:y1, x0:x1][mask] = background.astype(np.uint8)
            continue
        # 连抗锯齿的浅色边缘一起盖掉；窗口比文字框大一圈，补全时看得到四周的底色
        mask = cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8))
        wx0, wy0, wx1, wy1 = max(0, x0 - 8), max(0, y0 - 8), min(width, x1 + 8), min(height, y1 + 8)
        window = np.ascontiguousarray(rgb[wy0:wy1, wx0:wx1])
        local = np.zeros(window.shape[:2], np.uint8)
        local[y0 - wy0:y1 - wy0, x0 - wx0:x1 - wx0] = mask
        rgb[wy0:wy1, wx0:wx1] = cv2.inpaint(window, local, 3, cv2.INPAINT_TELEA)
    return Image.fromarray(rgb)


def _analyze_image(page: _ImagePage) -> list[dict]:
    """图片页：OCR 取文字行并拼成段落，再用与 PDF 相同的规则判断哪些保留原文。"""
    fitz = _fitz()
    units = []
    for group in _group_lines(_ocr_lines(page)):
        rect = fitz.Rect(group[0]["rect"])
        for line in group[1:]:
            rect |= line["rect"]
        unit = _unit_from_lines(group, rect, page, positional=False)
        if unit:
            unit["color"] = _ink_color(page.image, rect)
            units.append(unit)
    return units


# ---------------------------------------------------------------- 文件与缓存

def _document(conn, location_id: str) -> tuple[Path, str]:
    row = conn.execute(
        "SELECT path, ext, asset_id FROM asset_locations WHERE location_id = ?",
        (location_id,),
    ).fetchone()
    if row is None:
        raise KeyError("文件不存在")
    path = Path(row["path"])
    if not path.is_file():
        raise KeyError("文件不在磁盘上")
    ext = (row["ext"] or path.suffix.lstrip(".")).lower().lstrip(".")
    if ext != "pdf" and ext not in ocr.IMAGE_EXTS:
        raise ValueError("只有 PDF 和图片（png / jpg / jpeg / bmp / tif / tiff / webp）支持版式还原译文")
    return path, row["asset_id"]


def _open(path: Path, engine: str | None = None):
    """打开文档：PDF 直接读取；图片的每一帧当作一页（1 像素 = 1 磅），
    页内文字由 engine 指定的 OCR 引擎识别（只为取页数时可以不传）。"""
    if _is_image(path):
        return _ImageDocument(path, engine)
    fitz = _fitz()
    try:
        document = fitz.open(path)
    except Exception as exc:  # noqa: BLE001 - 损坏的文件统一按无法读取处理
        raise ValueError("PDF 无法读取") from exc
    if document.needs_pass:
        document.close()
        raise ValueError("PDF 已加密，无法读取")
    return document


def _cache_dir(location_id: str, path: Path, create: bool = False) -> Path | None:
    """该文件的缓存目录；文件签名变了就清空重建。不创建时没有缓存返回 None。"""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", location_id)
    directory = _cache_root() / safe
    try:
        stat = path.stat()
        signature = f"{stat.st_mtime_ns}:{stat.st_size}"
    except OSError as exc:
        raise KeyError("文件不在磁盘上") from exc
    meta = directory / "meta.json"
    valid = False
    if meta.is_file():
        try:
            valid = json.loads(meta.read_text(encoding="utf-8")).get("signature") == signature
        except (OSError, ValueError):
            valid = False
    if not valid and directory.exists():
        shutil.rmtree(directory, ignore_errors=True)
    if valid:
        return directory
    if not create:
        return None
    directory.mkdir(parents=True, exist_ok=True)
    meta.write_text(json.dumps({"signature": signature}), encoding="utf-8")
    return directory


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data) -> None:
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _cached_result(location_id: str, path: Path) -> dict | None:
    directory = _cache_dir(location_id, path)
    if directory is None:
        return None
    result = _read_json(directory / "result.json", None)
    return result if isinstance(result, dict) and result.get("pages") else None


# ---------------------------------------------------------------- 翻译

def _batches(texts: list[str]) -> list[list[str]]:
    batches, current, chars = [], [], 0
    for text in texts:
        if current and (len(current) >= BATCH_ITEMS or chars + len(text) > BATCH_CHARS):
            batches.append(current)
            current, chars = [], 0
        current.append(text)
        chars += len(text)
    if current:
        batches.append(current)
    return batches


def _translate_all(texts: list[str], settings: dict) -> dict[str, str]:
    """一次请求带多个编号条目，返回 {原文: 译文}；条目不全时抛异常。"""
    numbered = "\n\n".join(f"【{index}】{text}" for index, text in enumerate(texts, 1))
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": numbered}]
    timeout = max(knowledge.timeout(), 300.0)
    # 翻译不需要推理过程：关闭深度思考，避免推理把输出额度耗光
    budget = min(16000, 4000 + len(numbered) * 3)
    content = ""
    if settings.get("provider") == "openai":
        try:
            content = knowledge._request(settings, messages, timeout, json_mode=False,
                                         max_tokens=budget,
                                         extra_payload={"thinking": {"type": "disabled"}})
        except knowledge.KnowledgeError as exc:
            # 接口不认识 thinking 参数（4xx）时去掉它重试
            if not re.match(r"生成接口返回 4\d\d", str(exc)):
                raise
    if not content:
        content = knowledge._request(settings, messages, timeout, json_mode=False,
                                     max_tokens=budget)
    content = (content or "").strip()
    if not content:
        raise RuntimeError("模型没有返回译文")
    parts = re.split(r"【\s*(\d+)\s*】", content)
    translated = {int(number): text.strip() for number, text in zip(parts[1::2], parts[2::2])}
    if any(not translated.get(index) for index in range(1, len(texts) + 1)):
        raise RuntimeError(f"模型返回的条目不全（{len(translated)}/{len(texts)}）")
    return {text: translated[index] for index, text in enumerate(texts, 1)}


def _translate_batch(texts: list[str], settings: dict) -> dict[str, str]:
    """翻译一批；失败就对半拆开重试，单条仍失败则保留原文。"""
    try:
        return _translate_all(texts, settings)
    except Exception:  # noqa: BLE001 - 任何失败都拆小重试
        if len(texts) == 1:
            return {}
        middle = len(texts) // 2
        return {**_translate_batch(texts[:middle], settings),
                **_translate_batch(texts[middle:], settings)}


def _percent(done: int, total: int, share: int) -> int:
    """把某个阶段的完成比例折算成总进度里占 share 的那一段。"""
    return round(done / total * share) if total else share


def _run(location_id: str, path: Path, settings: dict, engine: str | None = None) -> None:
    try:
        directory = _cache_dir(location_id, path, create=True)
        cache_path = directory / "trans.json"
        cache = _read_json(cache_path, {})
        if not isinstance(cache, dict):
            cache = {}
        pages, pending, seen = [], [], set()
        document = _open(path, engine)
        try:
            count = min(document.page_count, MAX_PAGES)
            with _lock:
                _state.update(done=0, total=count, percent=0)
            for index in range(count):
                page = document[index]
                units = analyze(page)
                pages.append({"number": index + 1, "width": round(page.rect.width, 2),
                              "height": round(page.rect.height, 2), "units": units})
                for unit in units:
                    for item in unit["items"]:
                        text = item["orig"]
                        if cache.get(_key(text)) == text:
                            cache.pop(_key(text))  # 上次失败留下的「译文=原文」，重新翻译
                        if _key(text) not in cache and text not in seen:
                            seen.add(text)
                            pending.append(text)
                # 版式分析也按页上报，界面从一开始就有进度可显示
                with _lock:
                    _state.update(done=index + 1,
                                  percent=_percent(index + 1, count, LAYOUT_PERCENT))
            page_count = document.page_count
            if isinstance(document, _ImageDocument) and not any(page["units"] for page in pages):
                raise ValueError("没有识别到可翻译的文字（图片里可能没有文字，或清晰度太低）")
        finally:
            document.close()
        if pending:
            with _lock:
                _state.update(stage="translate", done=0, total=len(pending),
                              percent=LAYOUT_PERCENT)
            done = 0
            for batch in _batches(pending):
                for text, translated in _translate_batch(batch, settings).items():
                    cache[_key(text)] = translated
                done += len(batch)
                _write_json(cache_path, cache)
                with _lock:
                    _state.update(done=done, percent=LAYOUT_PERCENT + _percent(
                        done, len(pending), TRANSLATE_PERCENT))
        for page in pages:
            for unit in page["units"]:
                for item in unit["items"]:
                    item["text"] = cache.get(_key(item["orig"]), item["orig"])
        _write_json(directory / "result.json", {
            "pages": pages, "page_count": page_count,
            "translated_pages": count, "model": settings.get("model") or None,
        })
        with _lock:
            _state.update(running=False, stage=None, done=0, total=0, percent=0,
                          error=None)
    except Exception as exc:  # noqa: BLE001 - 后台线程：把失败原因交给界面
        with _lock:
            _state.update(running=False, stage=None, percent=0, error=str(exc)[:300])


# ---------------------------------------------------------------- 对外接口

def status(conn, location_id: str) -> dict:
    """翻译进度；已完成时带每页的文字块与译文。"""
    path, _ = _document(conn, location_id)
    info = {"location_id": location_id, "state": "idle", "stage": None, "done": 0,
            "total": 0, "percent": 0, "message": None, "page_count": 0,
            "translated_pages": 0, "model": None, "pages": []}
    with _lock:
        mine = _state["location_id"] == location_id
        if mine and _state["running"]:
            info.update(state="running", stage=_state["stage"],
                        done=_state["done"], total=_state["total"],
                        percent=_state["percent"])
        elif mine and _state["error"]:
            info.update(state="error", message=_state["error"])
    if info["state"] != "running":
        cached = _cached_result(location_id, path)
        if cached is not None:
            info.update(state="done", pages=cached["pages"],
                        page_count=cached.get("page_count") or len(cached["pages"]),
                        translated_pages=cached.get("translated_pages") or len(cached["pages"]),
                        model=cached.get("model"))
    if not info["page_count"]:
        document = _open(path)
        try:
            info["page_count"] = document.page_count
        finally:
            document.close()
    return info


def start(conn, location_id: str) -> dict:
    """后台开始整篇翻译；同一文件重复点击直接返回当前进度。"""
    path, asset_id = _document(conn, location_id)
    settings = model_settings.load_settings(conn)
    if not knowledge.generated_enabled(settings):
        raise ValueError("尚未配置可用的生成模型，请先在设置页配置本地或云端模型")
    if knowledge._uses_remote_model(settings) and knowledge.scope_is_local_only(
            conn, "document", asset_id):
        raise ValueError("该文档属于仅限本地使用的项目，不能发送到云端模型翻译")
    engine = _ocr_engine(conn) if _is_image(path) else None
    with _lock:
        if _state["running"]:
            if _state["location_id"] == location_id:
                mine = True
            else:
                raise Busy("已有其他文档正在翻译，请等它完成")
        else:
            _state.update(location_id=location_id, running=True, stage="layout",
                          done=0, total=0, percent=0, error=None)
            mine = False
    if mine:
        return status(conn, location_id)
    threading.Thread(target=_run, args=(location_id, path, settings, engine),
                     name="facsimile-translate", daemon=True).start()
    return status(conn, location_id)


def _image_page_png(conn, location_id: str, path: Path, number: int, kind: str) -> bytes:
    """图片页的页面图：orig 为原图（EXIF 摆正），bg 为擦掉译文字块的底图；都是 PNG。"""
    from PIL import Image

    document = _open(path)
    try:
        if number < 1 or number > document.page_count:
            raise KeyError("页码超出范围")
        page = document[number - 1]
        frame = page.image
        # 页面整体缩小到上限以内：原图与底图用同一比例，保证叠放时对齐
        scale = min(1.0, IMAGE_RENDER_SIDE / max(frame.width, frame.height))
        if scale < 1:
            frame = frame.resize((max(1, round(frame.width * scale)),
                                  max(1, round(frame.height * scale))), Image.LANCZOS)
        if kind == "bg":
            rects = _image_units(conn, location_id, path, page)
            frame = _erase_text(frame, [_fitz().Rect(unit["rect"]) * scale for unit in rects])
        buffer = io.BytesIO()
        frame.save(buffer, format="PNG")
        return buffer.getvalue()
    finally:
        document.close()


def _image_units(conn, location_id: str, path: Path, page: _ImagePage) -> list[dict]:
    """图片页要擦掉的文字块：取译文结果里的（与译文位置一致）；缓存失效时重新识别。"""
    cached = _cached_result(location_id, path)
    if cached is not None and page.number < len(cached["pages"]):
        return cached["pages"][page.number]["units"]
    page.engine = _ocr_engine(conn)
    return analyze(page)


def page_image(conn, location_id: str, number: int, kind: str = "bg") -> bytes:
    """页面图：bg 为去字底图，orig 为原页；按文件签名缓存为 PNG。"""
    if kind not in {"bg", "orig"}:
        raise ValueError("页面图类型必须是 bg 或 orig")
    path, _ = _document(conn, location_id)
    directory = _cache_dir(location_id, path, create=True)
    target = directory / f"{kind}-p{number}.png"
    if not target.is_file():
        temp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp.png")
        if _is_image(path):
            temp.write_bytes(_image_page_png(conn, location_id, path, number, kind))
        else:
            fitz = _fitz()
            document = _open(path)
            try:
                if number < 1 or number > document.page_count:
                    raise KeyError("页码超出范围")
                page = document[number - 1]
                if kind == "bg":
                    # 只能整块脱敏：行框上下重叠，按行删会误删邻行
                    rects = [fitz.Rect(unit["rect"]) for unit in analyze(page)]
                    for rect in rects:
                        page.add_redact_annot(rect)
                    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE,
                                          graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                          text=fitz.PDF_REDACT_TEXT_REMOVE)
                pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            finally:
                document.close()
            pixmap.save(temp)
        os.replace(temp, target)
    return target.read_bytes()
