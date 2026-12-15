"""L1 文本提取：把常见文档转成可检索的章节（含页码 / 工作表定位）。

只读取原文件，不做 OCR，也不改写原件。提取失败必须显式记录，
不能让"没提取到"看起来像"内容里确实没有"。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path

MAX_FILE_BYTES = 64 * 1024 * 1024
# 纯文本按头部采样：几百 MB 的日志/表格只需要开头就能被检索到，
# 不再因为超过整文件上限直接判失败。
MAX_TEXT_SAMPLE_BYTES = 8 * 1024 * 1024
MAX_CHARS = 2_000_000

# 少于此长度的 PDF 页文本更可能是水印 / 页眉残片，留给 OCR 补全而不是当作正文。
PDF_MIN_PAGE_CHARS = 8

TEXT_EXTS = {
    "txt", "md", "markdown", "csv", "tsv", "log", "json", "yaml", "yml",
    "toml", "ini", "cfg", "conf", "xml", "css", "js", "jsx",
    "ts", "tsx", "py", "ipynb", "java", "c", "h", "cpp", "hpp", "cs", "go",
    "rs", "rb", "php", "sh", "bat", "ps1", "sql", "r", "m", "tex", "bib", "pl",
    # 盘点策略里声明为标准解析的纯文本/源码类型，必须与解析器能力一致，
    # 否则会显示「可解析」却永远解析失败。
    "rst", "cmd", "jsp", "kt", "kts", "scala", "lua", "svelte", "vue",
}
HTML_EXTS = {"html", "htm"}
PDF_EXTS = {"pdf"}
DOCX_EXTS = {"docx"}
PPTX_EXTS = {"pptx"}
SHEET_EXTS = {"xlsx", "xlsm"}
# 旧版 Office 与开放文档格式统一由 LibreOffice 转成 OOXML 后再走同一套解析；
# 转换产物只写临时目录。未安装 LibreOffice 时明确报错，不静默当成无文本。
LEGACY_EXTS = {
    "doc": "docx", "ppt": "pptx", "xls": "xlsx",
    "odt": "docx", "rtf": "docx", "ods": "xlsx", "odp": "pptx", "pptm": "pptx",
}
ARCHIVE_EXTS = {"zip", "7z", "rar"}
EMAIL_EXTS = {"eml", "msg", "mbox"}
CAD_EXTS = {"dxf", "dwg"}
AUDIO_EXTS = {"mp3", "flac", "wav", "m4a", "aac", "ogg", "opus", "wma", "aiff"}
VIDEO_EXTS = {"mp4", "m4v", "mov", "wmv", "avi", "mkv", "webm", "flv"}
MEDIA_EXTS = AUDIO_EXTS | VIDEO_EXTS

SUPPORTED_EXTS = (
    TEXT_EXTS | HTML_EXTS | PDF_EXTS | DOCX_EXTS | PPTX_EXTS | SHEET_EXTS
    | set(LEGACY_EXTS) | ARCHIVE_EXTS | EMAIL_EXTS | CAD_EXTS | MEDIA_EXTS
)

MAX_MEDIA_BYTES = 2 * 1024 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 300
MAX_ARCHIVE_FILE_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_TOTAL_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_PARSE_ENTRIES = 20
MAX_ARCHIVE_DEPTH = 2
MAX_MAIL_ATTACHMENTS = 20
MAX_MAIL_DEPTH = 2

_SOFFICE_LOCK = threading.Lock()
_SOFFICE_PROFILE: str | None = None


class ExtractError(RuntimeError):
    """文件存在但无法解析（加密、损坏、缺文本层之外的解析异常）。"""


class UnsupportedType(RuntimeError):
    """当前版本不处理该类型。"""


@dataclass
class Section:
    text: str
    page: int | None = None
    sheet: str | None = None


def is_supported(ext: str) -> bool:
    return ext.lower().lstrip(".") in SUPPORTED_EXTS


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(encoding).replace("\x00", "")
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace").replace("\x00", "")


def _read_text(path: Path) -> list[Section]:
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if size <= MAX_TEXT_SAMPLE_BYTES:
        return [Section(text=_decode(path.read_bytes()))]
    with path.open("rb") as handle:
        data = handle.read(MAX_TEXT_SAMPLE_BYTES)
    text = _decode(data)
    text += (f"\n\n[已截断] 原文件 {size / (1024 * 1024):.1f}MB，"
             f"仅解析前 {MAX_TEXT_SAMPLE_BYTES // (1024 * 1024)}MB；"
             "其余内容未进入索引。")
    return [Section(text=text)]


_GARBLE_PUNCT_SET = set("!\"#$%&'*+^`~")
_GARBLE_RUN_RE = re.compile(r"[!\"#$%&'*+^`~]{3,}")
_URL_STRIP_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_BENIGN_REPEAT_RE = re.compile(r"([!\"#$%&'*+^`~])\1{2,}")


def _has_garbled_font(text: str) -> bool:
    """检测自定义字体映射失效（如方正书版/老旧期刊 PDF 将数字与英文抽成密集标点串）。"""
    cleaned = _URL_STRIP_RE.sub(" ", text)
    cleaned = _BENIGN_REPEAT_RE.sub(" ", cleaned)
    visible = [ch for ch in cleaned if not ch.isspace()]
    if len(visible) < 30:
        return False
    # 统计由 >=2 种不同非常规符号连续组成的乱码串（排除 ### / """ / ''' / !!! 等正常符号）
    garble_runs = sum(
        1 for m in _GARBLE_RUN_RE.finditer(cleaned)
        if len(set(m.group(0))) >= 2
    )
    if garble_runs >= 8:
        return True
    cjk_count = sum(1 for ch in visible if "\u4e00" <= ch <= "\u9fff")
    if cjk_count >= 30:
        punct_hits = sum(1 for ch in visible if ch in _GARBLE_PUNCT_SET)
        if garble_runs >= 3 and (punct_hits / len(visible)) >= 0.05:
            return True
    return False


def _usable_pdf_text(text: str) -> bool:
    """判断 PDF 页文本是否值得作为正文保留；否则留空交给 L2 OCR。"""
    stripped = (text or "").replace("\x00", "").strip()
    if len(stripped) < PDF_MIN_PAGE_CHARS:
        return False
    visible = [char for char in stripped if not char.isspace()]
    if not visible:
        return False
    bad = sum(
        1 for char in visible
        if char == "\ufffd" or ord(char) < 32 or 0xE000 <= ord(char) <= 0xF8FF
    )
    if bad > max(20, len(visible) * 0.05):
        return False
    if _has_garbled_font(stripped):
        return False
    return True


def _xy_cut_elements(elements: list[tuple[float, float, float, float, str]],
                     depth: int = 0) -> list[tuple[float, float, float, float, str]]:
    """递归 XY-Cut 版面排序：先在多行栏间槽做垂直分栏，无垂直槽时按通栏/大空白带水平切分。"""
    if len(elements) <= 1 or depth >= 16:
        return sorted(elements, key=lambda e: (round(e[1] / 4.0), e[0]))

    # 1. 优先尝试垂直栏间槽切分（仅当左右两侧均包含多行内容，避免把同一行的左右两词误拆成两栏）
    x_min = min(e[0] for e in elements)
    x_max = max(e[2] for e in elements)
    span_w = max(x_max - x_min, 1.0)
    heights = sorted(max(e[3] - e[1], 1.0) for e in elements)
    med_h = heights[len(heights) // 2]
    min_gutter = max(8.0, span_w * 0.015)

    by_x = sorted(elements, key=lambda e: (e[0], e[1]))
    max_x1 = by_x[0][2]
    best_x_split = -1
    best_x_gap = -1.0
    for i in range(1, len(by_x)):
        gap = by_x[i][0] - max_x1
        if gap >= min_gutter and gap > best_x_gap and i >= 2 and (len(by_x) - i) >= 2:
            left_span = max(e[3] for e in by_x[:i]) - min(e[1] for e in by_x[:i])
            right_span = max(e[3] for e in by_x[i:]) - min(e[1] for e in by_x[i:])
            if left_span > med_h * 1.4 and right_span > med_h * 1.4:
                best_x_gap = gap
                best_x_split = i
        if by_x[i][2] > max_x1:
            max_x1 = by_x[i][2]
    if best_x_split > 0:
        return (_xy_cut_elements(by_x[:best_x_split], depth + 1)
                + _xy_cut_elements(by_x[best_x_split:], depth + 1))

    # 2. 无跨多行垂直槽（如通栏标题/页脚覆盖多栏）：按水平空白带切分，优先切分紧邻通栏元素的最大水平间隙
    by_y = sorted(elements, key=lambda e: (e[1], e[0]))
    max_y1 = by_y[0][3]
    best_y_split = -1
    best_y_score = -1.0
    for i in range(1, len(by_y)):
        gap = by_y[i][1] - max_y1
        if gap >= -1.0:
            # 紧邻通栏宽块（>55% 宽度）的水平间隙优先切分，以便尽快暴露出下方多栏正文
            prev_wide = any((e[2] - e[0]) > span_w * 0.55 for e in by_y[:i])
            next_wide = any((e[2] - e[0]) > span_w * 0.55 for e in by_y[i:])
            spans_boundary = prev_wide != next_wide
            score = gap + (1000.0 if spans_boundary else 0.0)
            if score > best_y_score:
                best_y_score = score
                best_y_split = i
        if by_y[i][3] > max_y1:
            max_y1 = by_y[i][3]
    if best_y_split > 0:
        return (_xy_cut_elements(by_y[:best_y_split], depth + 1)
                + _xy_cut_elements(by_y[best_y_split:], depth + 1))

    # 3. 原子区域兜底：按行带近似纵坐标 + 横坐标排序
    return sorted(elements, key=lambda e: (round(e[1] / 4.0), e[0]))


def _rect_overlap_ratio(inner: tuple[float, float, float, float],
                        outer: tuple[float, float, float, float]) -> float:
    ix0 = max(inner[0], outer[0])
    iy0 = max(inner[1], outer[1])
    ix1 = min(inner[2], outer[2])
    iy1 = min(inner[3], outer[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area = max((inner[2] - inner[0]) * (inner[3] - inner[1]), 1e-6)
    return inter / area


_MAX_TABLE_DRAWINGS = 2000


def _page_may_have_table(page, text_elements: list) -> bool:
    """1ms 级快速预筛：无足够正文块、超密集矢量图页或无足够线框的页面跳过 find_tables()。"""
    if len(text_elements) < 4:
        return False
    getter = getattr(page, "get_cdrawings", None) or getattr(page, "get_drawings", None)
    if getter is None:
        return True
    try:
        drawings = getter()
    except Exception:
        return False
    if not drawings or len(drawings) > _MAX_TABLE_DRAWINGS:
        return False
    lines_or_rects = 0
    for item in drawings:
        rect = item.get("rect")
        if not rect:
            continue
        x0, y0, x1, y1 = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
        w, h = abs(x1 - x0), abs(y1 - y0)
        if (w >= 25.0 and h <= 4.0) or (h >= 12.0 and w <= 4.0) or (w >= 25.0 and h >= 10.0):
            lines_or_rects += 1
            if lines_or_rects >= 4:
                return True
    return False


def _extract_pdf_tables(page, text_elements: list | None = None) -> list[tuple[tuple[float, float, float, float], str]]:
    """用 PyMuPDF find_tables() 恢复页面内的结构化表格并转为 Markdown。"""
    if not hasattr(page, "find_tables"):
        return []
    if text_elements is not None and not _page_may_have_table(page, text_elements):
        return []
    try:
        finder = page.find_tables()
        tables = getattr(finder, "tables", None) or []
    except Exception:
        return []
    results: list[tuple[tuple[float, float, float, float], str]] = []
    for table in tables:
        try:
            bbox = tuple(float(v) for v in table.bbox)
            raw_rows = table.extract() or []
        except Exception:
            continue
        cleaned_rows = [
            [(str(cell or "").replace("\x00", "")) for cell in row]
            for row in raw_rows
            if row and any(str(cell or "").strip() for cell in row)
        ]
        if len(cleaned_rows) < 2:
            continue
        max_cols = max(len(r) for r in cleaned_rows)
        non_empty_cells = sum(
            1 for r in cleaned_rows for c in r if c.strip()
        )
        if max_cols < 2 or non_empty_cells < 4:
            continue
        md_lines = _md_table(cleaned_rows)
        if md_lines:
            results.append((bbox, "\n".join(md_lines)))
    return results


def _classify_rgb_color(rgb: tuple[float, float, float] | list[float] | None) -> str:
    """将 0..1 的 RGB 颜色映射为简洁中文颜色名；黑/白等常规正文色返回空串。"""
    if not rgb or len(rgb) < 3:
        return ""
    r, g, b = float(rgb[0]), float(rgb[1]), float(rgb[2])
    if max(r, g, b) > 1.0:
        r, g, b = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(r, g, b), min(r, g, b)
    sat = mx - mn
    if sat < 0.12:
        if 0.35 <= mx <= 0.88:
            return "灰色"
        return ""
    if r >= 0.75 and g >= 0.65 and b <= 0.35:
        return "黄色"
    if r >= 0.75 and 0.30 <= g < 0.65 and b <= 0.30:
        return "橙色"
    if r >= 0.65 and r - max(g, b) >= 0.28:
        return "红色"
    if g >= 0.45 and g - max(r, b) >= 0.22:
        return "绿色"
    if b >= 0.55 and b - max(r, g) >= 0.22:
        return "蓝色"
    if r >= 0.45 and b >= 0.45 and g <= 0.35:
        return "紫色"
    return ""


_PDF_ANNOT_LABELS = {
    0: "批注",        # Text
    2: "批注",        # FreeText
    8: "高亮",        # Highlight
    9: "下划线",      # Underline
    10: "波浪线",     # Squiggly
    11: "删除线",     # StrikeOut
}


def _extract_pdf_annotations(page, page_dict: dict | None = None) -> tuple[list[str], list[tuple[str, str]]]:
    """提取 PDF 标准批注（高亮/删除线/下划线/文本批注）与候选稀有彩色重点文本。

    返回 (标准 PDF 批注列表, [(彩色标签, 文本), ...])；后者在文档级按“跨页稀有度”过滤，
    避免把整篇文档的绿色标题/绿色引用编号误当成重点标注。
    """
    notes: list[str] = []
    accent_notes: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    # 1. 标准 PDF 批注（Zotero / Acrobat / Edge / WPS 高亮、删除线、下划线、便签）
    annots_fn = getattr(page, "annots", None)
    if callable(annots_fn):
        try:
            annots = list(annots_fn() or [])
        except Exception:
            annots = []
        for annot in annots:
            try:
                atype = annot.type[0] if isinstance(annot.type, (tuple, list)) else int(annot.type)
            except Exception:
                continue
            kind_label = _PDF_ANNOT_LABELS.get(atype)
            if not kind_label:
                continue
            color_name = ""
            try:
                colors = annot.colors or {}
                rgb = colors.get("stroke") or colors.get("fill")
                if atype in (8, 9, 10):
                    color_name = _classify_rgb_color(rgb)
            except Exception:
                color_name = ""
            tag = f"{color_name}{kind_label}" if color_name else kind_label
            clipped = ""
            try:
                if atype in (8, 9, 10, 11) and annot.rect:
                    clipped = " ".join((page.get_textbox(annot.rect) or "").replace("\x00", "").split())
            except Exception:
                clipped = ""
            comment = ""
            try:
                info = annot.info or {}
                comment = " ".join(str(info.get("content") or "").replace("\x00", "").split())
            except Exception:
                comment = ""
            body = clipped
            if comment and comment != clipped:
                body = f"{clipped}（批注：{comment}）" if clipped else comment
            if not body:
                continue
            key = (tag, body[:80])
            if key in seen:
                continue
            seen.add(key)
            notes.append(f"- [{tag}] {body[:400]}")

    # 2. 稀有局部高亮彩色正文（如绿色/紫红色重点标注）：仅当整页主体为黑灰文本(>=78%)且该色占比 <= 22%
    if page_dict:
        total_chars = 0
        neutral_chars = 0
        accent_runs: dict[str, list[str]] = {}
        accent_chars: dict[str, int] = {}
        for block in page_dict.get("blocks") or []:
            if block.get("type") != 0:
                continue
            for line in block.get("lines") or []:
                direction = line.get("dir") or (1.0, 0.0)
                if abs(float(direction[0])) > 0.15 and abs(float(direction[1])) > 0.15:
                    continue
                for span in line.get("spans") or []:
                    txt = (span.get("text") or "").replace("\x00", "").strip()
                    if not txt:
                        continue
                    n = len(txt)
                    total_chars += n
                    col = int(span.get("color") or 0)
                    r = ((col >> 16) & 255) / 255.0
                    g = ((col >> 8) & 255) / 255.0
                    b = (col & 255) / 255.0
                    if max(r, g, b) - min(r, g, b) < 0.12:
                        neutral_chars += n
                        continue
                    cname = _classify_rgb_color((r, g, b))
                    if cname in ("绿色", "紫色"):
                        is_bold = bool(int(span.get("flags") or 0) & 16) or "bold" in str(span.get("font") or "").lower()
                        label = f"加粗{cname}字体" if is_bold else f"{cname}字体"
                        accent_runs.setdefault(label, []).append(txt)
                        accent_chars[label] = accent_chars.get(label, 0) + n
        if total_chars >= 40 and neutral_chars / total_chars >= 0.78:
            for label, parts in accent_runs.items():
                if accent_chars.get(label, 0) / total_chars > 0.22:
                    continue
                joined = " ".join(parts).strip()
                if len(joined) < 10:
                    continue
                key = (label, joined[:80])
                if key in seen:
                    continue
                seen.add(key)
                accent_notes.append((label, f"- [{label}] {joined[:400]}"))

    return notes, accent_notes


_PDF_LIGATURE_TABLE = str.maketrans({
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
})
_PDF_SOFT_HYPHEN_WRAP = re.compile(r"([A-Za-z]{2,})-\n([a-z]{2,})")


def _normalize_pdf_text(text: str) -> str:
    """规范化 PDF 文本：拆分连字（ﬁ/ﬂ/ﬀ 等）并合并英文行尾软连字符断词（organ-\\nising）。"""
    cleaned = (text or "").replace("\x00", "").translate(_PDF_LIGATURE_TABLE)
    return _PDF_SOFT_HYPHEN_WRAP.sub(r"\1\2", cleaned)


def _extract_pdf_page_elements(page) -> tuple[list[tuple[float, float, float, float, str]], list[str], list[tuple[str, str]]]:
    """提取单页非水印文本块、表格块与 PDF 标注：自动过滤斜向水印与边缘竖向印记，保留坐标供 XY-Cut 排序。"""
    text_elements: list[tuple[float, float, float, float, str]] = []
    page_w = float(getattr(page.rect, "width", 0.0) or 1.0)
    try:
        page_dict = page.get_text("dict")
    except Exception:
        raw_text = _normalize_pdf_text(page.get_text("text") or "")
        notes, accents = _extract_pdf_annotations(page, None)
        return ([(0.0, 0.0, 1.0, 1.0, raw_text)] if raw_text.strip() else []), notes, accents

    for block in page_dict.get("blocks") or []:
        if block.get("type") != 0:
            continue
        block_lines: list[str] = []
        lx0 = ly0 = float("inf")
        lx1 = ly1 = float("-inf")
        for line in block.get("lines") or []:
            direction = line.get("dir") or (1.0, 0.0)
            dx, dy = float(direction[0]), float(direction[1])
            # 过滤斜向旋转水印（如 15°–75° 铺满页面的「内部资料 请勿外传」「严格保密」）
            if abs(dx) > 0.15 and abs(dy) > 0.15:
                continue
            lb = line.get("bbox")
            # 过滤页面最左/最右边缘的 90° 旋转竖排印记（如 arXiv 左侧边距戳 `arXiv:1803.00010v2`），
            # 否则它会纵贯整页高度、阻断双栏论文标题/摘要下方的水平 XY-Cut 切分导致双栏乱序。
            if abs(dy) > 0.85 and lb and len(lb) == 4:
                bx0, bx1 = float(lb[0]), float(lb[2])
                if (bx1 - bx0) <= page_w * 0.08 and (bx1 <= page_w * 0.08 or bx0 >= page_w * 0.92):
                    continue
            line_text = "".join(
                (span.get("text") or "").replace("\x00", "")
                for span in (line.get("spans") or [])
            ).strip()
            if not line_text:
                continue
            block_lines.append(line_text)
            if lb and len(lb) == 4:
                lx0 = min(lx0, float(lb[0]))
                ly0 = min(ly0, float(lb[1]))
                lx1 = max(lx1, float(lb[2]))
                ly1 = max(ly1, float(lb[3]))
        if not block_lines:
            continue
        if lx0 == float("inf"):
            bb = block.get("bbox") or (0.0, 0.0, 1.0, 1.0)
            lx0, ly0, lx1, ly1 = float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])
        text_elements.append((lx0, ly0, lx1, ly1, _normalize_pdf_text("\n".join(block_lines))))

    page_notes, page_accents = _extract_pdf_annotations(page, page_dict)

    # 结合表格检测：仅当表格保留字数 >= 被覆盖原始文本块的 65% 时才替换，防止漏字
    tables = _extract_pdf_tables(page, text_elements)
    if not tables:
        return text_elements, page_notes, page_accents

    accepted_tables: list[tuple[float, float, float, float, str]] = []
    covered_indices: set[int] = set()
    for t_bbox, md_text in tables:
        overlapping = [
            idx for idx, el in enumerate(text_elements)
            if _rect_overlap_ratio((el[0], el[1], el[2], el[3]), t_bbox) >= 0.45
        ]
        raw_chars = sum(
            len(re.sub(r"\s+", "", text_elements[idx][4]))
            for idx in overlapping
        )
        table_chars = len(re.sub(r"[\s|\-]+", "", md_text))
        if raw_chars > 0 and table_chars < raw_chars * 0.65:
            continue
        accepted_tables.append((t_bbox[0], t_bbox[1], t_bbox[2], t_bbox[3], md_text))
        covered_indices.update(overlapping)

    merged = [el for idx, el in enumerate(text_elements) if idx not in covered_indices]
    merged.extend(accepted_tables)
    return merged, page_notes, page_accents


def _read_pdf_pypdf(path: Path) -> list[Section]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise ExtractError("PDF 已加密，无法提取文本层")
    sections = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = (page.extract_text() or "").replace("\x00", "")
        except Exception as exc:  # pypdf 对个别畸形页会抛各种异常
            raise ExtractError(f"第 {index} 页解析失败：{exc}") from exc
        sections.append(Section(text=text if _usable_pdf_text(text) else "", page=index))
    return sections


def _read_pdf(path: Path) -> list[Section]:
    """优先用 PyMuPDF 提取文本（含表格还原、斜向水印剥离与 XY-Cut 栏序）；不可用页留空由 OCR 补齐。"""
    try:
        import fitz
    except ImportError:
        return _read_pdf_pypdf(path)
    try:
        document = fitz.open(str(path))
    except Exception:
        return _read_pdf_pypdf(path)
    try:
        if document.needs_pass:
            raise ExtractError("PDF 已加密，无法提取文本层")
        raw_pages: list[tuple[int, float, list[tuple[float, float, float, float, str]], list[str], list[tuple[str, str]]]] = []
        accent_page_counts: dict[str, int] = {}
        for index, page in enumerate(document, start=1):
            page_h = float(page.rect.height or 1.0)
            elements, page_notes, page_accents = _extract_pdf_page_elements(page)
            for label in {lbl for lbl, _ in page_accents}:
                accent_page_counts[label] = accent_page_counts.get(label, 0) + 1
            raw_pages.append((index, page_h, elements, page_notes, page_accents))

        # 多页 PDF：若某彩色字体出现在 >= 35% 页面，说明是模板主题配色而非局部重点标注
        total_pdf_pages = len(raw_pages)
        rare_accent_labels = {
            lbl for lbl, cnt in accent_page_counts.items()
            if total_pdf_pages < 4 or (cnt / total_pdf_pages) <= 0.35
        }

        # 多页 PDF（>=5 页）：过滤在页眉/页脚边缘高频重复的固定页眉/水印残片
        repeated_margins: set[str] = set()
        if total_pdf_pages >= 5:
            margin_page_hits: dict[str, int] = {}
            for _, page_h, elements, _, _ in raw_pages:
                seen_on_page: set[str] = set()
                for x0, y0, x1, y1, txt in elements:
                    norm = re.sub(r"\s+", " ", txt).strip()
                    if not norm or len(norm) > 80:
                        continue
                    if y1 <= page_h * 0.08 or y0 >= page_h * 0.92:
                        # 忽略纯数字页码以外的重复页眉/页脚文本
                        key = re.sub(r"\d+", "#", norm)
                        seen_on_page.add(key)
                for key in seen_on_page:
                    margin_page_hits[key] = margin_page_hits.get(key, 0) + 1
            threshold = max(3, int(total_pdf_pages * 0.6))
            repeated_margins = {k for k, cnt in margin_page_hits.items() if cnt >= threshold}

        sections = []
        for index, page_h, elements, page_notes, page_accents in raw_pages:
            if repeated_margins:
                filtered = []
                for el in elements:
                    x0, y0, x1, y1, txt = el
                    norm = re.sub(r"\s+", " ", txt).strip()
                    if norm and len(norm) <= 80 and (y1 <= page_h * 0.08 or y0 >= page_h * 0.92):
                        key = re.sub(r"\d+", "#", norm)
                        if key in repeated_margins:
                            continue
                    filtered.append(el)
                elements = filtered
            ordered = _xy_cut_elements(elements)
            text = "\n\n".join(el[4] for el in ordered if el[4].strip())
            combined_notes = list(page_notes) + [
                line for lbl, line in page_accents if lbl in rare_accent_labels
            ]
            if text and _usable_pdf_text(text) and combined_notes:
                text = text + "\n\n【PDF 标注】\n" + "\n".join(combined_notes)
            sections.append(Section(text=text if _usable_pdf_text(text) else "", page=index))
        return sections
    except ExtractError:
        raise
    except Exception:
        # 个别 PDF 的字体 / 结构会让 MuPDF 打开成功但抽取失败，退回 pypdf 再试一次。
        return _read_pdf_pypdf(path)
    finally:
        document.close()


def _paragraph_lines(paragraphs) -> list[str]:
    return [
        paragraph.text.strip()
        for paragraph in paragraphs
        if paragraph.text and paragraph.text.strip()
    ]


def _md_cell(value) -> str:
    """单元格文本：压平换行与制表符，转义竖线，避免破坏 markdown 表格列。"""
    text = " ".join(str(value or "").split())
    return text.replace("|", "\\|")


def _md_table(rows) -> list[str]:
    """把二维单元格转成 GitHub 风格 markdown 表格：首行为表头，补分隔行与空列。"""
    normalized = []
    for row in rows:
        cells: list[str] = []
        for cell in row:
            # 常见情况：整行带制表符的表格被粘进一个单元格，按制表符还原成多列。
            cells.extend(str(cell or "").split("\t"))
        cells = [_md_cell(cell) for cell in cells]
        if any(cells):
            normalized.append(cells)
    if not normalized:
        return []
    width = max(len(row) for row in normalized)
    normalized = [row + [""] * (width - len(row)) for row in normalized]
    header, *body = normalized
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in body)
    return lines


def _table_lines(tables) -> list[str]:
    """多个表格之间留空行，每个表格都带表头与分隔行，便于 md 渲染与预览。"""
    lines: list[str] = []
    for table in tables:
        block = _md_table([[cell.text for cell in row.cells] for row in table.rows])
        if not block:
            continue
        if lines:
            lines.append("")
        lines.extend(block)
    return lines


def _read_docx(path: Path) -> list[Section]:
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(str(path))
    # 按正文顺序读取段落与表格，避免把所有表格堆到文末、彼此首尾相接。
    lines: list[str] = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            text = Paragraph(child, document).text
            if text.strip():
                lines.append(text)
        elif child.tag == qn("w:tbl"):
            block = _table_lines([Table(child, document)])
            if block:
                if lines:
                    lines.append("")
                lines.extend(block)
                lines.append("")

    for section in document.sections:
        for part in (section.header, section.footer):
            if part.is_linked_to_previous:
                continue
            lines.extend(_paragraph_lines(part.paragraphs))
            lines.extend(_table_lines(part.tables))

    for comment in document.comments:
        text = (comment.text or "").strip()
        if not text:
            continue
        author = (comment.author or "").strip()
        lines.append(f"[批注{' ' + author if author else ''}] {text.replace(chr(10), ' ')}")

    return [Section(text="\n".join(lines))]


def _shape_lines(shape) -> list[str]:
    """按文档流顺序取形状内文字：组合形状递归，表格按行拼接。"""
    if getattr(shape, "has_text_frame", False):
        lines = _paragraph_lines(shape.text_frame.paragraphs)
        if lines:
            return lines
    if getattr(shape, "has_table", False):
        return _table_lines([shape.table])
    if hasattr(shape, "shapes"):  # 组合形状
        lines = []
        for child in shape.shapes:
            lines.extend(_shape_lines(child))
        return lines
    return []


def _read_pptx(path: Path) -> list[Section]:
    from pptx import Presentation

    presentation = Presentation(str(path))
    sections = []
    for index, slide in enumerate(presentation.slides, start=1):
        # 每个形状自成一个块、块之间空行：表格不会被前后文字挤在一起。
        blocks: list[str] = []
        for shape in slide.shapes:
            chunk = "\n".join(_shape_lines(shape)).strip()
            if chunk and chunk not in blocks:
                blocks.append(chunk)
        if slide.has_notes_slide:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()
            if notes:
                blocks.append(f"[备注] {notes.replace(chr(10), ' ')}")
        sections.append(Section(text="\n\n".join(blocks), page=index))
    return sections


_OCR_IMAGE_EXTS = {"png", "jpg", "jpeg", "bmp", "tif", "tiff", "webp"}


def _iter_picture_shapes(shapes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _iter_picture_shapes(shape.shapes)
        elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
            yield shape


def pptx_image_count(path: str | Path) -> int:
    """统计可交给 OCR 的内嵌位图数量；打不开时返回 0，不影响 L1 结果。"""
    try:
        from pptx import Presentation

        presentation = Presentation(str(path))
    except Exception:
        return 0
    count = 0
    for slide in presentation.slides:
        for shape in _iter_picture_shapes(slide.shapes):
            try:
                ext = (shape.image.ext or "").lower()
            except Exception:
                continue
            if ext in _OCR_IMAGE_EXTS:
                count += 1
    return count


def soffice_path() -> str | None:
    """定位 LibreOffice 命令行入口；支持 SHIYUAN_SOFFICE 覆盖。"""
    override = os.environ.get("SHIYUAN_SOFFICE")
    if override:
        candidate = Path(override)
        if candidate.exists():
            return str(candidate)
    for name in ("soffice.com", "soffice"):
        found = shutil.which(name)
        if found:
            return found
    if os.name == "nt":
        try:
            import winreg
        except ImportError:
            pass
        else:
            views = (
                winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
                winreg.KEY_READ | getattr(winreg, "KEY_WOW64_32KEY", 0),
            )
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for view in views:
                    try:
                        with winreg.OpenKey(
                            hive, r"SOFTWARE\LibreOffice\UNO\InstallPath", 0, view
                        ) as key:
                            folder = winreg.QueryValueEx(key, "")[0]
                    except OSError:
                        continue
                    for name in ("soffice.com", "soffice.exe"):
                        candidate = Path(folder) / name
                        if candidate.exists():
                            return str(candidate)
    for base in (r"C:\Program Files\LibreOffice\program",
                 r"C:\Program Files (x86)\LibreOffice\program"):
        for name in ("soffice.com", "soffice.exe"):
            candidate = Path(base) / name
            if candidate.exists():
                return str(candidate)
    return None


def _soffice_profile_uri() -> str:
    """独立的一次性用户配置目录，避免与用户正在使用的 LibreOffice 抢锁。"""
    global _SOFFICE_PROFILE
    if _SOFFICE_PROFILE is None:
        _SOFFICE_PROFILE = tempfile.mkdtemp(prefix="shiyuan-lo-profile-")
    return Path(_SOFFICE_PROFILE).as_uri()


def convert_legacy(path: Path, target_ext: str, outdir: Path) -> Path:
    """用 LibreOffice 把旧版 Office 文件转成 OOXML；只读取原件，输出写到 outdir。"""
    executable = soffice_path()
    if executable is None:
        raise ExtractError("未检测到 LibreOffice，无法解析旧版 Office 文件")
    command = [
        executable,
        "--headless", "--norestore", "--invisible", "--nologo",
        f"-env:UserInstallation={_soffice_profile_uri()}",
        "--convert-to", target_ext,
        "--outdir", str(outdir),
        str(path),
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    timeout_seconds = 90
    stdout = ""
    stderr = ""
    try:
        with _SOFFICE_LOCK:
            process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                creationflags=creationflags,
            )
            try:
                stdout, stderr = process.communicate(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                        capture_output=True, creationflags=creationflags,
                    )
                else:
                    process.kill()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                raise ExtractError(
                    f"LibreOffice 转换超时（超过 {timeout_seconds} 秒），已终止转换进程"
                )
    except OSError as exc:
        raise ExtractError(f"无法启动 LibreOffice：{exc}") from exc
    output = Path(outdir) / f"{path.stem}.{target_ext}"
    if not output.exists():
        matches = sorted(Path(outdir).glob(f"*.{target_ext}"))
        if matches:
            output = matches[0]
    if process.returncode != 0 or not output.exists():
        detail = (stderr or stdout or "").strip()
        raise ExtractError(f"LibreOffice 转换失败：{detail[:300] or '未生成输出文件'}")
    return output


def _read_xls(path: Path) -> list[Section]:
    """旧版 XLS 的备用解析器；LibreOffice 不可用或转换失败时直接读单元格。"""
    import xlrd

    try:
        book = xlrd.open_workbook(str(path))
    except Exception as exc:
        raise ExtractError(f"XLS 备用解析失败：{exc}") from exc
    sections = []
    for sheet in book.sheets():
        rows = []
        for row_index in range(sheet.nrows):
            cells = [
                _cell_text(sheet.cell_value(row_index, col))
                for col in range(sheet.ncols)
            ]
            if any(cells):
                rows.append(cells)
        sections.append(Section(text="\n".join(_md_table(rows)), sheet=sheet.name))
    return sections


def _read_legacy(path: Path, target_ext: str) -> list[Section]:
    try:
        with tempfile.TemporaryDirectory(prefix="shiyuan-office-") as outdir:
            output = convert_legacy(path, target_ext, Path(outdir))
            if target_ext == "docx":
                return _read_docx(output)
            if target_ext == "pptx":
                return _read_pptx(output)
            return _read_sheet(output)
    except ExtractError as exc:
        if target_ext != "xlsx":
            raise
        try:
            return _read_xls(path)
        except Exception as fallback_exc:
            raise ExtractError(
                f"LibreOffice 转换失败（{exc}），备用解析也失败：{fallback_exc}"
            ) from fallback_exc


def _safe_member_name(name: str) -> str:
    normalized = name.replace("\\", "/").lstrip("/")
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        return ""
    return "/".join(parts)


def _collect_zip(path: Path) -> tuple[list[tuple[str, bytes]], list[str]]:
    with zipfile.ZipFile(path) as archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise ExtractError(f"压缩包条目超过 {MAX_ARCHIVE_ENTRIES}，已拒绝解析")
        members: list[tuple[str, bytes]] = []
        skipped: list[str] = []
        total = 0
        for info in infos:
            name = _safe_member_name(info.filename)
            if not name:
                continue
            if info.flag_bits & 0x1:
                raise ExtractError("压缩包已加密，无法解压")
            if info.file_size > MAX_ARCHIVE_FILE_BYTES:
                skipped.append(name)
                continue
            with archive.open(info) as handle:
                data = handle.read(MAX_ARCHIVE_FILE_BYTES + 1)
            if len(data) > MAX_ARCHIVE_FILE_BYTES:
                skipped.append(name)
                continue
            total += len(data)
            if total > MAX_ARCHIVE_TOTAL_BYTES:
                raise ExtractError(
                    f"压缩包解压后超过 {MAX_ARCHIVE_TOTAL_BYTES // (1024 * 1024)}MB，已停止解析"
                )
            members.append((name, data))
    return members, skipped


def _collect_7z(path: Path) -> tuple[list[tuple[str, bytes]], list[str]]:
    import py7zr

    try:
        with py7zr.SevenZipFile(path, mode="r") as archive:
            if archive.needs_password():
                raise ExtractError("压缩包已加密，无法解压")
            infos = [info for info in archive.list() if not info.is_directory]
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise ExtractError(f"压缩包条目超过 {MAX_ARCHIVE_ENTRIES}，已拒绝解析")
            selected: list[tuple[str, str]] = []
            skipped: list[str] = []
            declared_total = 0
            for info in infos:
                name = _safe_member_name(info.filename)
                if not name or info.is_symlink:
                    continue
                if (info.uncompressed or 0) > MAX_ARCHIVE_FILE_BYTES:
                    skipped.append(name)
                    continue
                declared_total += info.uncompressed or 0
                if declared_total > MAX_ARCHIVE_TOTAL_BYTES:
                    raise ExtractError(
                        f"压缩包解压后超过 {MAX_ARCHIVE_TOTAL_BYTES // (1024 * 1024)}MB，已停止解析"
                    )
                selected.append((info.filename, name))
            with tempfile.TemporaryDirectory(prefix="shiyuan-7z-") as tmpdir:
                if selected:
                    archive.extract(path=tmpdir, targets=[raw for raw, _ in selected])
                root = Path(tmpdir).resolve()
                members: list[tuple[str, bytes]] = []
                total = 0
                for raw, name in selected:
                    target = (root / raw).resolve()
                    if target != root and root not in target.parents:
                        continue
                    if not target.is_file():
                        continue
                    if target.stat().st_size > MAX_ARCHIVE_FILE_BYTES:
                        skipped.append(name)
                        continue
                    data = target.read_bytes()
                    total += len(data)
                    if total > MAX_ARCHIVE_TOTAL_BYTES:
                        raise ExtractError(
                            f"压缩包解压后超过 {MAX_ARCHIVE_TOTAL_BYTES // (1024 * 1024)}MB，已停止解析"
                        )
                    members.append((name, data))
            return members, skipped
    except ExtractError:
        raise
    except Exception as exc:
        raise ExtractError(f"7Z 解析失败：{exc}") from exc


def _collect_rar(path: Path) -> tuple[list[tuple[str, bytes]], list[str]]:
    import rarfile

    tool = shutil.which("bsdtar") or shutil.which("tar")
    if tool:
        rarfile.BSDTAR_TOOL = tool
        rarfile.CURRENT_SETUP = None
    try:
        with rarfile.RarFile(str(path)) as archive:
            if archive.needs_password():
                raise ExtractError("压缩包已加密，无法解压")
            infos = [info for info in archive.infolist() if not info.is_dir()]
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise ExtractError(f"压缩包条目超过 {MAX_ARCHIVE_ENTRIES}，已拒绝解析")
            members: list[tuple[str, bytes]] = []
            skipped: list[str] = []
            total = 0
            for info in infos:
                name = _safe_member_name(info.filename)
                if not name:
                    continue
                if info.file_size > MAX_ARCHIVE_FILE_BYTES:
                    skipped.append(name)
                    continue
                with archive.open(info) as handle:
                    data = handle.read(MAX_ARCHIVE_FILE_BYTES + 1)
                if len(data) > MAX_ARCHIVE_FILE_BYTES:
                    skipped.append(name)
                    continue
                total += len(data)
                if total > MAX_ARCHIVE_TOTAL_BYTES:
                    raise ExtractError(
                        f"压缩包解压后超过 {MAX_ARCHIVE_TOTAL_BYTES // (1024 * 1024)}MB，已停止解析"
                    )
                members.append((name, data))
            return members, skipped
    except ExtractError:
        raise
    except rarfile.RarCannotExec as exc:
        raise ExtractError("未找到可用的 RAR 解压工具（需要 unrar 或 bsdtar）") from exc
    except Exception as exc:
        raise ExtractError(f"RAR 解析失败：{exc}") from exc


def _extract_blob(name: str, data: bytes, tempdir: Path, *, depth: int,
                  prefix: str, seen: set[str]) -> list[Section]:
    """解析压缩包/邮件里的一段字节；返回带来源标记的 Section。"""
    suffix = Path(name).suffix.lower().lstrip(".")
    if not suffix:
        return []
    if suffix in ARCHIVE_EXTS:
        if depth >= MAX_ARCHIVE_DEPTH:
            return [Section(text=f"[未解析] {prefix}{name}：嵌套超过 {MAX_ARCHIVE_DEPTH} 层")]
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            return []
        seen.add(digest)
        nested = tempdir / f"nested_{digest}.{suffix}"
        nested.write_bytes(data)
        return _read_archive(nested, suffix, depth=depth + 1,
                             prefix=f"{prefix}{name}/", seen=seen)
    if suffix not in SUPPORTED_EXTS:
        return []
    digest = hashlib.sha256(data).hexdigest()
    if digest in seen:
        return []
    seen.add(digest)
    item = tempdir / f"item_{digest}.{suffix}"
    item.write_bytes(data)
    try:
        sections = extract(item, suffix)
    except UnsupportedType:
        return []
    except Exception as exc:
        return [Section(text=f"[未解析] {prefix}{name}：{exc}")]
    return [
        Section(text=f"【{prefix}{name}】\n{section.text}", page=section.page,
                sheet=section.sheet)
        for section in sections
    ]


def _read_archive(path: str | Path, ext: str, depth: int = 0,
                  prefix: str = "", seen: set[str] | None = None) -> list[Section]:
    seen = seen if seen is not None else set()
    suffix = ext.lower().lstrip(".")
    if suffix == "zip":
        members, skipped = _collect_zip(Path(path))
    elif suffix == "7z":
        members, skipped = _collect_7z(Path(path))
    elif suffix == "rar":
        members, skipped = _collect_rar(Path(path))
    else:
        raise UnsupportedType(suffix)

    sections: list[Section] = [
        Section(text=f"[未解析] {prefix}{name}：超过单文件大小上限") for name in skipped
    ]
    parsed = 0
    with tempfile.TemporaryDirectory(prefix="shiyuan-archive-") as tmpdir:
        for name, data in members:
            inner_ext = Path(name).suffix.lower().lstrip(".")
            if inner_ext not in SUPPORTED_EXTS and inner_ext not in ARCHIVE_EXTS:
                continue
            if inner_ext not in ARCHIVE_EXTS:
                if parsed >= MAX_ARCHIVE_PARSE_ENTRIES:
                    sections.append(Section(
                        text=f"[未解析] {prefix}{name}：单包最多解析 {MAX_ARCHIVE_PARSE_ENTRIES} 个文件"
                    ))
                    continue
                parsed += 1
            sections.extend(_extract_blob(
                name, data, Path(tmpdir), depth=depth, prefix=prefix, seen=seen
            ))
    return sections


class _HtmlText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.skipping += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.skipping:
            self.skipping -= 1

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)


def _html_to_text(value: str) -> str:
    parser = _HtmlText()
    parser.feed(value)
    return " ".join(" ".join(parser.parts).split())


def _part_text(part) -> str:
    try:
        content = part.get_content()
    except Exception:
        content = _decode(part.get_payload(decode=True) or b"")
    if not isinstance(content, str):
        return ""
    if part.get_content_type() == "text/html":
        return _html_to_text(content)
    return content


def _mail_attachment_sections(part, tempdir: Path, *, prefix: str,
                              seen: set[str]) -> list[Section]:
    filename = part.get_filename() or "附件"
    data = part.get_payload(decode=True) or b""
    if len(data) > MAX_ARCHIVE_FILE_BYTES:
        return [Section(text=f"{prefix}[未解析] 附件 {filename}：超过 64MB")]
    return _extract_blob(
        f"附件/{filename}", data, tempdir, depth=0, prefix="", seen=seen
    )


def _email_sections(message, tempdir: Path, *, depth: int,
                    prefix: str, seen: set[str]) -> list[Section]:
    sections: list[Section] = []
    headers = []
    for label, key in (("主题", "Subject"), ("发件人", "From"),
                       ("收件人", "To"), ("抄送", "Cc"), ("时间", "Date")):
        value = message.get(key)
        if value:
            headers.append(f"{label}：{value}")
    plain: list[str] = []
    html: list[str] = []
    attachments = []
    nested = []

    def walk(part) -> None:
        content_type = part.get_content_type()
        if content_type == "message/rfc822":
            payload = part.get_payload()
            if isinstance(payload, list):
                payload = payload[0] if payload else None
            if payload is not None:
                nested.append(payload)
            return
        if part.is_multipart():
            for child in part.iter_parts():
                walk(child)
            return
        filename = part.get_filename()
        if part.get_content_disposition() == "attachment" or filename:
            attachments.append(part)
            return
        if content_type == "text/plain":
            plain.append(_part_text(part))
        elif content_type == "text/html":
            html.append(_part_text(part))

    walk(message)
    body = "\n".join(text for text in plain if text.strip())
    if not body.strip():
        body = "\n".join(text for text in html if text.strip())
    head = "\n".join(headers)
    text = "\n".join(part for part in (head, body.strip()) if part.strip())
    if text.strip():
        sections.append(Section(text=f"{prefix}{text}"))

    for part in attachments[:MAX_MAIL_ATTACHMENTS]:
        sections.extend(_mail_attachment_sections(part, tempdir, prefix=prefix, seen=seen))
    if len(attachments) > MAX_MAIL_ATTACHMENTS:
        sections.append(Section(text=f"{prefix}[未解析] 其余 {len(attachments) - MAX_MAIL_ATTACHMENTS} 个附件未处理"))

    for item in nested:
        if depth >= MAX_MAIL_DEPTH:
            sections.append(Section(text=f"{prefix}[未解析] 嵌套邮件超过 {MAX_MAIL_DEPTH} 层"))
            continue
        sections.extend(_email_sections(
            item, tempdir, depth=depth + 1,
            prefix=f"{prefix}[嵌套邮件] ", seen=seen,
        ))
    return sections


def _read_eml(path: Path) -> list[Section]:
    message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    with tempfile.TemporaryDirectory(prefix="shiyuan-mail-") as tmpdir:
        return _email_sections(message, Path(tmpdir), depth=0, prefix="", seen=set())


def _msg_sections(message, tempdir: Path, *, depth: int,
                  prefix: str, seen: set[str]) -> list[Section]:
    sections: list[Section] = []
    headers = []
    for label, key in (("主题", "subject"), ("发件人", "sender"),
                       ("收件人", "to"), ("抄送", "cc"), ("时间", "date")):
        value = getattr(message, key, None)
        if value:
            headers.append(f"{label}：{value}")
    body = getattr(message, "body", "") or ""
    if not str(body).strip():
        html = getattr(message, "htmlBody", None)
        if isinstance(html, bytes):
            html = _decode(html)
        if html:
            body = _html_to_text(str(html))
    head = "\n".join(headers)
    text = "\n".join(part for part in (head, str(body).strip()) if part.strip())
    if text.strip():
        sections.append(Section(text=f"{prefix}{text}"))

    attachments = list(getattr(message, "attachments", None) or [])
    for attachment in attachments[:MAX_MAIL_ATTACHMENTS]:
        filename = (getattr(attachment, "longFilename", None)
                    or getattr(attachment, "shortFilename", None) or "附件")
        try:
            data = attachment.data
        except Exception:
            continue
        if hasattr(data, "subject"):  # 内嵌邮件
            if depth >= MAX_MAIL_DEPTH:
                sections.append(Section(text=f"{prefix}[未解析] 嵌套邮件超过 {MAX_MAIL_DEPTH} 层"))
                continue
            sections.extend(_msg_sections(
                data, tempdir, depth=depth + 1,
                prefix=f"{prefix}[嵌套邮件] ", seen=seen,
            ))
        elif isinstance(data, bytes):
            if len(data) > MAX_ARCHIVE_FILE_BYTES:
                sections.append(Section(text=f"{prefix}[未解析] 附件 {filename}：超过 64MB"))
                continue
            sections.extend(_extract_blob(
                f"附件/{filename}", data, tempdir, depth=0, prefix="", seen=seen
            ))
    if len(attachments) > MAX_MAIL_ATTACHMENTS:
        sections.append(Section(
            text=f"{prefix}[未解析] 其余 {len(attachments) - MAX_MAIL_ATTACHMENTS} 个附件未处理"
        ))
    return sections


def _read_msg(path: Path) -> list[Section]:
    import extract_msg

    message = extract_msg.openMsg(str(path))
    try:
        with tempfile.TemporaryDirectory(prefix="shiyuan-msg-") as tmpdir:
            return _msg_sections(message, Path(tmpdir), depth=0, prefix="", seen=set())
    finally:
        try:
            message.close()
        except Exception:
            pass


def _dxf_entity_lines(entities, prefix: str) -> list[str]:
    lines: list[str] = []
    for entity in entities:
        try:
            kind = entity.dxftype()
            layer = entity.dxf.get("layer", "0")
            if kind == "TEXT":
                text = entity.dxf.get("text", "")
            elif kind == "MTEXT":
                text = entity.plain_text()
            elif kind == "ATTRIB":
                text = f"{entity.dxf.get('tag', '')} {entity.dxf.get('text', '')}"
            elif kind == "DIMENSION":
                text = entity.dxf.get("text", "")
                if text == "<>":
                    text = ""
            elif kind == "INSERT":
                for attrib in entity.attribs:
                    value = attrib.dxf.get("text", "").strip()
                    if value:
                        lines.append(
                            f"{prefix}[{layer}] {attrib.dxf.get('tag', '')} {value}"
                        )
                continue
            else:
                continue
        except Exception:
            continue
        if text and text.strip():
            lines.append(f"{prefix}[{layer}] {text.strip()}")
    return lines


def _read_dxf(path: Path) -> list[Section]:
    import ezdxf

    try:
        document = ezdxf.readfile(str(path))
    except Exception as exc:
        raise ExtractError(f"DXF 解析失败：{exc}") from exc
    lines: list[str] = []
    version = document.header.get("$ACADVER", "")
    if version:
        lines.append(f"版本：{version}")
    lines.extend(_dxf_entity_lines(document.modelspace(), "[模型] "))
    for layout in document.layouts:
        if layout.name.lower() == "model":
            continue
        lines.extend(_dxf_entity_lines(layout, f"[布局 {layout.name}] "))
    for block in document.blocks:
        if block.name.startswith("*"):
            continue
        lines.extend(_dxf_entity_lines(block, f"[块 {block.name}] "))
    unique = list(dict.fromkeys(line for line in lines if line.strip()))
    return [Section(text="\n".join(unique))] if unique else []


def _read_dwg(path: Path) -> list[Section]:
    converter = os.environ.get("SHIYUAN_ODA_CONVERTER")
    if not converter or not Path(converter).exists():
        converter = next(
            (candidate for candidate in (
                r"C:\Program Files\ODA\ODAFileConverter\ODAFileConverter.exe",
                r"C:\Program Files (x86)\ODA\ODAFileConverter\ODAFileConverter.exe",
            ) if Path(candidate).exists()),
            None,
        )
    if not converter:
        raise ExtractError(
            "DWG 需要 ODA File Converter；安装后设置 SHIYUAN_ODA_CONVERTER 即可自动转换"
        )
    with tempfile.TemporaryDirectory(prefix="shiyuan-dwg-") as tmpdir:
        input_dir = Path(tmpdir) / "in"
        output_dir = Path(tmpdir) / "out"
        input_dir.mkdir()
        output_dir.mkdir()
        shutil.copy2(path, input_dir / path.name)
        command = [
            converter, str(input_dir), str(output_dir),
            "ACAD2018", "DXF", "0", "1", "*.dwg",
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=180, creationflags=creationflags,
            )
        except subprocess.TimeoutExpired as exc:
            raise ExtractError("DWG 转换超时（超过 180 秒）") from exc
        output = output_dir / f"{path.stem}.dxf"
        if completed.returncode != 0 or not output.exists():
            detail = (completed.stderr or completed.stdout or "").strip()
            raise ExtractError(f"DWG 转换失败：{detail[:300] or '未生成 DXF'}")
        return _read_dxf(output)


TAG_LABELS = {
    "title": "标题", "artist": "作者", "author": "作者", "album": "专辑",
    "date": "日期", "comment": "备注", "genre": "类型", "tracknumber": "音轨",
}


def _read_media(path: Path) -> list[Section]:
    from mutagen import File as MutagenFile

    try:
        media = MutagenFile(str(path), easy=True)
    except Exception as exc:
        raise ExtractError(f"无法读取音视频元数据：{exc}") from exc
    if media is None:
        raise ExtractError("暂不支持该音视频容器")
    lines = [f"格式：{type(media).__name__}"]
    info = getattr(media, "info", None)
    if info is not None:
        length = getattr(info, "length", None)
        if length:
            lines.append(f"时长：{length:.1f} 秒")
        bitrate = getattr(info, "bitrate", None)
        if bitrate:
            lines.append(f"码率：{bitrate // 1000} kbps")
        sample_rate = getattr(info, "sample_rate", None)
        if sample_rate:
            lines.append(f"采样率：{sample_rate} Hz")
        width = getattr(info, "width", None)
        height = getattr(info, "height", None)
        if width and height:
            lines.append(f"分辨率：{width}x{height}")
    tags = getattr(media, "tags", None)
    if tags:
        for key in sorted(tags.keys(), key=str):
            label = TAG_LABELS.get(str(key).lower(), str(key))
            value = tags[key]
            text = "；".join(str(item) for item in value) if isinstance(
                value, (list, tuple)
            ) else str(value)
            if text.strip():
                lines.append(f"{label}：{text.strip()}")
    return [Section(text="\n".join(lines))]


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip().replace("\n", " ")


def _protected_sheet_names(path: Path) -> set[str]:
    """从 xlsx 的 sheet XML 读取受保护工作表；read_only 模式下 openpyxl 不暴露 protection。"""
    from xml.etree import ElementTree as ET

    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    try:
        with zipfile.ZipFile(path) as archive:
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            targets = {
                rel.attrib.get("Id"): rel.attrib.get("Target")
                for rel in rels
            }
            protected: set[str] = set()
            for sheet in workbook.findall(f"{main_ns}sheets/{main_ns}sheet"):
                rid = sheet.attrib.get(rel_ns)
                target = targets.get(rid)
                if not target:
                    continue
                target = target.lstrip("/")
                if not target.startswith("xl/"):
                    target = f"xl/{target}"
                try:
                    payload = archive.read(target)
                except KeyError:
                    continue
                if b"<sheetProtection" in payload:
                    name = sheet.attrib.get("name")
                    if name:
                        protected.add(name)
            return protected
    except (OSError, KeyError, ET.ParseError, zipfile.BadZipFile):
        return set()


def _read_sheet(path: Path) -> list[Section]:
    """同时读取计算值与公式原文；公式单元格输出为“值〔公式：...〕”。"""
    import openpyxl

    protected = _protected_sheet_names(path)
    workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        try:
            formulas = openpyxl.load_workbook(str(path), read_only=True, data_only=False)
        except Exception:
            formulas = None
        try:
            sections = []
            for sheet in workbook.worksheets:
                formula_sheet = None
                if formulas is not None:
                    try:
                        formula_sheet = formulas[sheet.title]
                    except KeyError:
                        formula_sheet = None
                formula_rows = (
                    formula_sheet.iter_rows(values_only=True) if formula_sheet is not None
                    else iter(())
                )
                lines = []
                if sheet.title in protected:
                    lines.append("[工作表受保护，当前仅建立只读索引]")
                rows = []
                for row in sheet.iter_rows(values_only=True):
                    formula_row = next(formula_rows, ())
                    cells = []
                    for index, value in enumerate(row):
                        text = _cell_text(value)
                        formula = _cell_text(
                            formula_row[index] if index < len(formula_row) else None
                        )
                        if formula.startswith("="):
                            if text and text != formula:
                                text = f"{text}〔公式：{formula}〕"
                            else:
                                text = f"〔公式：{formula}〕"
                        cells.append(text)
                    if any(cells):
                        rows.append(cells)
                if rows:
                    if lines:
                        lines.append("")
                    lines.extend(_md_table(rows))
                sections.append(Section(text="\n".join(lines), sheet=sheet.title))
            return sections
        finally:
            if formulas is not None:
                formulas.close()
    finally:
        workbook.close()


def pdf_page_count(path: str | Path) -> int:
    """PDF 总页数；用于判断哪些页缺少文本层。打开失败时返回 0。"""
    try:
        import fitz

        with fitz.open(str(path)) as document:
            return document.page_count
    except Exception:
        pass
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(path)).pages)
    except Exception:
        return 0


class _StructuredHTMLParser(HTMLParser):
    """将 HTML 文档清洗为结构化 Markdown：剔除 script/style/svg，还原标题、列表与 Markdown 表格。"""

    _SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}
    _BLOCK_TAGS = {"p", "div", "section", "article", "header", "footer", "main", "aside", "blockquote", "pre", "hr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._heading_level = 0
        self._heading_parts: list[str] = []
        self._in_table = 0
        self._table_rows: list[list[str]] = []
        self._cur_row: list[str] | None = None
        self._cur_cell: list[str] | None = None
        self._buf: list[str] = []
        self._blocks: list[str] = []

    def _flush_buf(self) -> None:
        text = " ".join("".join(self._buf).split()).strip()
        self._buf.clear()
        if text:
            self._blocks.append(text)

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
            return
        if t == "table":
            self._flush_buf()
            self._in_table += 1
            if self._in_table == 1:
                self._table_rows = []
            return
        if self._in_table == 1:
            if t == "tr":
                self._cur_row = []
            elif t in ("td", "th"):
                self._cur_cell = []
            elif t == "br" and self._cur_cell is not None:
                self._cur_cell.append(" ")
            return
        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush_buf()
            self._heading_level = int(t[1])
            self._heading_parts = []
        elif t == "li":
            self._flush_buf()
            self._buf.append("- ")
        elif t == "br":
            self._buf.append("\n")
        elif t in self._BLOCK_TAGS:
            self._flush_buf()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
            return
        if t == "table" and self._in_table > 0:
            if self._in_table == 1:
                if self._cur_cell is not None and self._cur_row is not None:
                    self._cur_row.append(" ".join("".join(self._cur_cell).split()))
                    self._cur_cell = None
                if self._cur_row:
                    self._table_rows.append(self._cur_row)
                    self._cur_row = None
                md_lines = _md_table(self._table_rows)
                if md_lines:
                    self._blocks.append("\n".join(md_lines))
                self._table_rows = []
            self._in_table -= 1
            return
        if self._in_table == 1:
            if t in ("td", "th") and self._cur_cell is not None and self._cur_row is not None:
                self._cur_row.append(" ".join("".join(self._cur_cell).split()))
                self._cur_cell = None
            elif t == "tr" and self._cur_row is not None:
                if any(c.strip() for c in self._cur_row):
                    self._table_rows.append(self._cur_row)
                self._cur_row = None
            return
        if t in ("h1", "h2", "h3", "h4", "h5", "h6") and self._heading_level:
            htext = " ".join("".join(self._heading_parts).split()).strip()
            if htext:
                self._blocks.append(f"{'#' * self._heading_level} {htext}")
            self._heading_level = 0
            self._heading_parts = []
        elif t in self._BLOCK_TAGS or t == "li":
            self._flush_buf()

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._in_table == 1:
            if self._cur_cell is not None:
                self._cur_cell.append(data)
            return
        if self._heading_level:
            self._heading_parts.append(data)
            return
        self._buf.append(data)

    def to_markdown(self) -> str:
        self._flush_buf()
        blocks = list(self._blocks)
        title = " ".join("".join(self._title_parts).split()).strip()
        if title:
            first_plain = blocks[0].lstrip("#").strip().lower() if blocks else ""
            if title.lower() not in first_plain:
                blocks.insert(0, f"# {title}")
        return "\n\n".join(blocks)


def _read_html(path: Path) -> list[Section]:
    """解析 HTML/HTM：去除脚本与样式噪声，保留标题层级、列表与 Markdown 表格。"""
    raw = _read_text(path)
    if not raw or not raw[0].text.strip():
        return []
    parser = _StructuredHTMLParser()
    try:
        parser.feed(raw[0].text)
        parser.close()
        md = parser.to_markdown()
    except Exception:
        md = re.sub(r"<[^>]+>", " ", raw[0].text)
        md = " ".join(md.split())
    return [Section(text=md)] if md.strip() else []


def extract(path: str | Path, ext: str) -> list[Section]:
    """返回按页 / 工作表切分的文本；空文本表示"无文本层"而非"无内容"。"""
    target = Path(path)
    suffix = ext.lower().lstrip(".")
    if suffix not in SUPPORTED_EXTS:
        raise UnsupportedType(suffix)
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise ExtractError(f"无法读取文件：{exc}") from exc
    if suffix in MEDIA_EXTS:
        if size > MAX_MEDIA_BYTES:
            raise ExtractError(f"音视频超过 {MAX_MEDIA_BYTES // (1024 ** 3)}GB，跳过解析")
    elif size > MAX_FILE_BYTES and suffix not in TEXT_EXTS:
        raise ExtractError(f"文件超过 {MAX_FILE_BYTES // (1024 * 1024)}MB，首版跳过解析")

    if suffix in TEXT_EXTS:
        sections = _read_text(target)
    elif suffix in HTML_EXTS:
        sections = _read_html(target)
    elif suffix in PDF_EXTS:
        sections = _read_pdf(target)
    elif suffix in DOCX_EXTS:
        sections = _read_docx(target)
    elif suffix in PPTX_EXTS:
        sections = _read_pptx(target)
    elif suffix in LEGACY_EXTS:
        sections = _read_legacy(target, LEGACY_EXTS[suffix])
    elif suffix in ARCHIVE_EXTS:
        sections = _read_archive(target, suffix)
    elif suffix in EMAIL_EXTS:
        # mbox 是 RFC 822 文本归档，与 eml 同一套解析；只有 msg 走 Outlook 容器。
        sections = _read_eml(target) if suffix in {"eml", "mbox"} else _read_msg(target)
    elif suffix in CAD_EXTS:
        sections = _read_dxf(target) if suffix == "dxf" else _read_dwg(target)
    elif suffix in MEDIA_EXTS:
        sections = _read_media(target)
    else:
        sections = _read_sheet(target)

    total = 0
    limited = []
    for section in sections:
        text = section.text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            continue
        remaining = MAX_CHARS - total
        if remaining <= 0:
            break
        if len(text) > remaining:
            text = text[:remaining]
        total += len(text)
        limited.append(Section(text=text, page=section.page, sheet=section.sheet))
    return limited


def quality_of(sections: list[Section]) -> str:
    text = "".join(section.text for section in sections)
    if not text.strip():
        return "empty"
    # 乱码页常常替换字符占比很高；这只是启发式，后续应由用户反馈进一步校准。
    if text.count("\ufffd") > max(20, len(text) * 0.05):
        return "low"
    return "good"
