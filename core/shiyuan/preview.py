"""Office 原始文件的 HTML 预览：docx / xlsx / pptx，以及纯文本源码。

只服务前端「源文件」面板：把常见办公文档转成安全的静态 HTML，
所有文本都做转义，不执行文档里的任何脚本或外部资源。
"""

from __future__ import annotations

import base64
import html
import re
from pathlib import Path

from .extractors import TEXT_EXTS

MAX_BLOCKS = 1500
MAX_ROWS = 200
MAX_COLS = 30
MAX_SLIDES = 200
MAX_PPTX_DEPTH = 12
MAX_PREVIEW_BYTES = 64 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 12 * 1024 * 1024
IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "svg"}

DOCX_EXTS = {"docx", "docm"}
XLSX_EXTS = {"xlsx", "xlsm", "xltx"}
PPTX_EXTS = {"pptx", "pptm", "ppsx"}
OFFICE_EXTS = DOCX_EXTS | XLSX_EXTS | PPTX_EXTS


def location_preview(conn, location_id: str) -> dict:
    """按文件扩展名生成预览 HTML；不支持的格式抛 ValueError。"""
    row = conn.execute(
        "SELECT path, ext FROM asset_locations WHERE location_id = ?",
        (location_id,),
    ).fetchone()
    if row is None:
        raise KeyError("文件不存在")
    path = Path(row["path"])
    if not path.is_file():
        raise KeyError("文件不在磁盘上")
    ext = (row["ext"] or path.suffix.lstrip(".")).lower().lstrip(".")
    if ext not in OFFICE_EXTS and ext not in TEXT_EXTS:
        raise ValueError("该格式暂不支持网页预览")
    try:
        if path.stat().st_size > MAX_PREVIEW_BYTES:
            raise ValueError(
                f"文件超过 {MAX_PREVIEW_BYTES // (1024 * 1024)}MB，暂不支持预览",
            )
        if ext in DOCX_EXTS:
            body, kind = _docx_html(path), "office"
        elif ext in XLSX_EXTS:
            body, kind = _xlsx_html(path), "office"
        elif ext in PPTX_EXTS:
            body, kind = _pptx_html(path), "office"
        else:
            body, kind = _text_html(path), "text"
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        # 文档结构异常不能让接口直接 500；前端统一显示“无法预览”。
        raise ValueError("该文件结构异常，无法预览") from exc
    return {"kind": kind, "ext": ext, "html": body}


def _text_html(path: Path) -> str:
    """纯文本按原样放进 <pre>；只做转义，不解释任何标记。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ValueError("文件无法读取") from exc
    truncated = len(text) > MAX_TEXT_CHARS
    note = (
        '<p class="office-note">文件较长，仅显示前 20 万字符；完整内容请打开原文件。</p>'
        if truncated else ""
    )
    return f'{note}<pre class="office-text">{html.escape(text[:MAX_TEXT_CHARS])}</pre>'


def _image_data_uri(blob: bytes | None, ext: str, budget: list[int]) -> str | None:
    """把图片二进制转成 data URI；超限或格式不支持时跳过。"""
    if not blob or len(blob) > MAX_IMAGE_BYTES or len(blob) > budget[0]:
        return None
    ext = (ext or "").lower().lstrip(".")
    if ext == "jpeg":
        ext = "jpg"
    if ext not in IMAGE_EXTS:
        return None
    budget[0] -= len(blob)
    mime = "image/jpeg" if ext == "jpg" else f"image/{ext}"
    return f"data:{mime};base64,{base64.b64encode(blob).decode('ascii')}"


def _heading_level(style_name: str | None) -> int:
    name = (style_name or "").strip().lower()
    if not name:
        return 0
    if "heading" not in name and "标题" not in name:
        return 0
    match = re.search(r"([1-6])", name)
    return int(match.group(1)) if match else 1


def _docx_table_html(table) -> str:
    rows = []
    for row in table.rows:
        cells = "".join(
            f"<td>{html.escape((cell.text or '').strip())}</td>" for cell in row.cells
        )
        if cells:
            rows.append(f"<tr>{cells}</tr>")
    return "<table>" + "".join(rows) + "</table>" if rows else ""


def _docx_run_images(run, document, budget: list[int]) -> str:
    """读取段落 run 内嵌的图片（w:drawing → a:blip）。"""
    from docx.oxml.ns import qn

    images: list[str] = []
    for drawing in run._element.iter(qn("w:drawing")):
        for blip in drawing.iter(qn("a:blip")):
            rel_id = blip.get(qn("r:embed"))
            if not rel_id:
                continue
            part = document.part.related_parts.get(rel_id)
            blob = getattr(part, "blob", None)
            if not blob:
                continue
            partname = str(getattr(part, "partname", "") or "")
            ext = partname.rsplit(".", 1)[-1] if "." in partname else "png"
            uri = _image_data_uri(blob, ext, budget)
            if uri:
                images.append(f'<img src="{uri}" alt="" />')
    return "".join(images)


def _docx_runs_html(runs, document, budget: list[int]) -> str:
    """按 run 顺序输出图片与带样式的文字，文本一律转义。"""
    parts: list[str] = []
    for run in runs:
        images = _docx_run_images(run, document, budget)
        if images:
            parts.append(images)
        text = html.escape(run.text or "")
        if not text:
            continue
        if getattr(run, "bold", False):
            text = f"<strong>{text}</strong>"
        if getattr(run, "italic", False):
            text = f"<em>{text}</em>"
        if getattr(run, "underline", False):
            text = f"<u>{text}</u>"
        parts.append(text)
    return "".join(parts)


def _docx_html(path: Path) -> str:
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(str(path))
    budget = [MAX_TOTAL_IMAGE_BYTES]
    parts: list[str] = []
    for child in document.element.body.iterchildren():
        if len(parts) >= MAX_BLOCKS:
            parts.append("<p class=\"office-more\">内容较多，仅展示前一部分。</p>")
            break
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            content = _docx_runs_html(paragraph.runs, document, budget)
            if not content:
                continue
            level = _heading_level(paragraph.style.name if paragraph.style else "")
            if level and (paragraph.text or "").strip():
                parts.append(f"<h{level}>{content}</h{level}>")
            else:
                parts.append(f"<p>{content}</p>")
        elif child.tag == qn("w:tbl"):
            block = _docx_table_html(Table(child, document))
            if block:
                parts.append(block)
        elif child.tag == qn("w:drawing"):
            for blip in child.iter(qn("a:blip")):
                rel_id = blip.get(qn("r:embed"))
                if not rel_id:
                    continue
                part = document.part.related_parts.get(rel_id)
                blob = getattr(part, "blob", None)
                partname = str(getattr(part, "partname", "") or "")
                ext = partname.rsplit(".", 1)[-1] if "." in partname else "png"
                uri = _image_data_uri(blob, ext, budget)
                if uri:
                    parts.append(f'<img src="{uri}" alt="" />')
    return '<article class="office-doc">' + "".join(parts) + "</article>"


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _xlsx_html(path: Path) -> str:
    import openpyxl

    values = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    try:
        formulas = openpyxl.load_workbook(
            str(path), read_only=True, data_only=False,
        )
    except Exception:  # noqa: BLE001
        formulas = None
    sections: list[str] = []
    try:
        for sheet in values.worksheets:
            formula_sheet = (
                formulas[sheet.title]
                if formulas is not None and sheet.title in formulas.sheetnames
                else None
            )
            formula_rows = (
                formula_sheet.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLS)
                if formula_sheet is not None
                else None
            )
            rows: list[str] = []
            for row in sheet.iter_rows(
                max_row=MAX_ROWS, max_col=MAX_COLS, values_only=True,
            ):
                formula_row = next(formula_rows) if formula_rows is not None else None
                cells: list[str] = []
                for index, value in enumerate(row):
                    text = _cell_text(value)
                    formula_cell = (
                        formula_row[index]
                        if formula_row is not None and index < len(formula_row)
                        else None
                    )
                    if (
                        not text
                        and formula_cell is not None
                        and getattr(formula_cell, "data_type", "") == "f"
                        and formula_cell.value
                    ):
                        # 没有缓存值的公式单元格：显示公式原文，避免整格空白。
                        cells.append(
                            '<td class="office-formula">'
                            f"{html.escape(str(formula_cell.value))}</td>"
                        )
                    else:
                        cells.append(f"<td>{html.escape(text)}</td>")
                if "".join(cells).replace("<td></td>", ""):
                    rows.append(f"<tr>{''.join(cells)}</tr>")
            note = ""
            if (sheet.max_row or 0) > MAX_ROWS or (sheet.max_column or 0) > MAX_COLS:
                note = (
                    f'<p class="office-more">工作表较大，仅展示前 {MAX_ROWS} 行、'
                    f"{MAX_COLS} 列。</p>"
                )
            body = f"<table>{''.join(rows)}</table>" if rows else (
                '<p class="muted">这个工作表是空的。</p>'
            )
            sections.append(
                f"<section><h3>{html.escape(sheet.title or '工作表')}</h3>"
                f"{note}{body}</section>"
            )
    finally:
        values.close()
        if formulas is not None:
            formulas.close()
    return '<article class="office-doc">' + "".join(sections) + "</article>"


def _pptx_table_html(table) -> str:
    rows = []
    for row in table.rows:
        cells = "".join(
            f"<td>{html.escape((cell.text or '').strip())}</td>" for cell in row.cells
        )
        if cells:
            rows.append(f"<tr>{cells}</tr>")
    return "<table>" + "".join(rows) + "</table>" if rows else ""


def _pptx_image_uri(shape, budget: list[int]) -> str | None:
    """把幻灯片里的图片转成 data URI；超限的图片直接跳过。"""
    try:
        image = shape.image
        blob = image.blob
        ext = image.ext or "png"
    except Exception:  # noqa: BLE001
        return None
    return _image_data_uri(blob, ext, budget)


def _pptx_shape_parts(
    shape, parts: list[str], budget: list[int], depth: int = 0,
) -> None:
    if depth > MAX_PPTX_DEPTH:
        return
    if getattr(shape, "has_text_frame", False):
        for paragraph in shape.text_frame.paragraphs:
            text = "".join(run.text for run in paragraph.runs).strip()
            if not text:
                continue
            level = min(int(getattr(paragraph, "level", 0) or 0), 4)
            parts.append(f'<p class="office-l{level}">{html.escape(text)}</p>')
        return
    if getattr(shape, "has_table", False):
        block = _pptx_table_html(shape.table)
        if block:
            parts.append(block)
        return
    image_uri = _pptx_image_uri(shape, budget)
    if image_uri:
        parts.append(f'<img src="{image_uri}" alt="" />')
        return
    # 组合形状：递归展开，保持文档流顺序（限制深度，避免畸形文件无限递归）。
    children = getattr(shape, "shapes", None)
    if children is not None:
        for child in children:
            _pptx_shape_parts(child, parts, budget, depth + 1)


def _pptx_html(path: Path) -> str:
    from pptx import Presentation

    presentation = Presentation(str(path))
    budget = [MAX_TOTAL_IMAGE_BYTES]
    sections: list[str] = []
    for index, slide in enumerate(presentation.slides, start=1):
        if index > MAX_SLIDES:
            break
        parts: list[str] = [f"<h3>第 {index} 页</h3>"]
        for shape in slide.shapes:
            _pptx_shape_parts(shape, parts, budget)
        if slide.has_notes_slide:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()
            if notes:
                parts.append(
                    f'<p class="office-notes">备注：{html.escape(notes)}</p>'
                )
        sections.append("<section>" + "".join(parts) + "</section>")
    return '<article class="office-doc">' + "".join(sections) + "</article>"
