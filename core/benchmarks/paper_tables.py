"""论文表格感知抽取：把 Table N 的标题、表头、行标签与数值绑定。

PDF 文本层会把表格压成数字串（`erman 7.40 8.22 ...`），既难检索也难读数。
这里用 PyMuPDF 的 `find_tables` 恢复单元格，产出可序列化的表格对象：

- caption：表格上方最近的 `Table N` 标题；
- columns：第一行非纯数字单元格；
- rows：数据行（保留行标签）；
- text：线性化文本，供检索/引用；
- cells：原始单元格，供按指标列 + 行标签取值。

只做抽取与取值，不改产品表结构；结果写入 `tables.json` 供评测复用。
"""

from __future__ import annotations

import re
from pathlib import Path

METRIC_WORDS = ("accuracy", "f1", "bleu", "rouge", "precision", "recall",
                "auc", "wer", "cer", "score", "exact match", "em")
_CAPTION = re.compile(r"\bTable\s+(\d+[A-Za-z]?)\b", re.IGNORECASE)
_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?%?$")


def _clean_cell(value) -> str:
    text = "" if value is None else str(value)
    return " ".join(text.split())[:120]


def _clean_rows(rows: list[list]) -> list[list[str]]:
    cleaned = [[_clean_cell(cell) for cell in row] for row in rows]
    cleaned = [row for row in cleaned if any(cell for cell in row)]
    if not cleaned:
        return []
    width = max(len(row) for row in cleaned)
    return [row + [""] * (width - len(row)) for row in cleaned]


def _is_number(cell: str) -> bool:
    return bool(_NUMBER.match(cell.replace(",", "").strip()))


def header_index(rows: list[list[str]]) -> int:
    """第一行非纯数字、且至少两个非空单元格的行当表头。"""
    for index, row in enumerate(rows[:3]):
        filled = [cell for cell in row if cell]
        if len(filled) >= 2 and sum(1 for cell in filled if not _is_number(cell)) >= 2:
            return index
    return 0


def columns_of(rows: list[list[str]]) -> list[str]:
    if not rows:
        return []
    header = rows[header_index(rows)]
    return [cell or f"col{i}" for i, cell in enumerate(header)]


def linearize(caption: str, rows: list[list[str]], page: int) -> str:
    head = f"Table {caption}" if caption else "Table"
    columns = columns_of(rows)
    lines = [f"{head} (page {page}); columns: " + " | ".join(columns)]
    for row in rows[header_index(rows) + 1:]:
        lines.append("row: " + " | ".join(row))
    return "\n".join(lines)


def _caption_for(page, bbox) -> str:
    """表格上方 80pt 内的文本里找最近的 Table N。"""
    try:
        height = bbox[1]
        clip = (0, max(0, height - 90), page.rect.width, height - 2)
        text = page.get_text("text", clip=clip) or ""
    except Exception:  # noqa: BLE001
        return ""
    matches = _CAPTION.findall(text)
    return matches[-1] if matches else ""


def extract_pdf(path: str | Path, max_tables: int = 25) -> list[dict]:
    """返回该 PDF 的表格；每篇最多 max_tables 张，避免异常文档拖垮整批。"""
    import fitz

    tables: list[dict] = []
    try:
        document = fitz.open(str(path))
    except Exception:  # noqa: BLE001
        return tables
    try:
        for page_index, page in enumerate(document, start=1):
            try:
                raw = page.get_text("text") or ""
            except Exception:  # noqa: BLE001
                continue
            # 先按文本预筛：没有 Table 字样、数字也很少的页不可能有数据表。
            if "table" not in raw.lower() and sum(
                    char.isdigit() for char in raw) < 40:
                continue
            try:
                found = page.find_tables()
            except Exception:  # noqa: BLE001
                continue
            for index, table in enumerate(found.tables):
                try:
                    rows = _clean_rows(table.extract())
                except Exception:  # noqa: BLE001
                    continue
                if len(rows) < 2 or len(rows[0]) < 2:
                    continue
                caption = _caption_for(page, table.bbox)
                tables.append({
                    "table_id": f"{Path(path).stem}_p{page_index}_t{index}",
                    "page": page_index,
                    "caption": caption,
                    "rows": rows,
                    "columns": columns_of(rows),
                    "text": linearize(caption, rows, page_index),
                })
                if len(tables) >= max_tables:
                    break
            if len(tables) >= max_tables:
                break
    finally:
        document.close()
    return tables


def metric_column(table: dict, metric: str) -> int | None:
    target = (metric or "").lower().strip()
    if not target:
        return None
    for index, column in enumerate(table.get("columns") or []):
        low = column.lower()
        if target in low or (target == "f1" and "f1" in low):
            return index
    return None


def lookup(table: dict, *, metric: str, model: str = "",
           dataset: str = "") -> dict | None:
    """按“指标列 + 行标签（模型/数据集）”取单元格；取不到返回 None。"""
    column = metric_column(table, metric)
    if column is None:
        return None
    rows = table.get("rows") or []
    start = header_index(rows) + 1
    wanted = [value.lower() for value in (model, dataset) if value]
    for row in rows[start:]:
        label = " ".join(row[:column] or row).lower()
        if wanted and not any(value in label for value in wanted):
            continue
        if column < len(row) and row[column]:
            return {"value": row[column], "row_label": row[0],
                    "column": table["columns"][column] if column < len(table["columns"]) else str(column)}
    return None


def covers_value(table: dict, value: str) -> bool:
    """表格里是否出现该答案数值（用于统计表格题覆盖，不做评测匹配）。"""
    target = (value or "").replace(",", "").strip()
    if not target:
        return False
    for row in table.get("rows") or []:
        for cell in row:
            if cell.replace(",", "").strip() == target:
                return True
    return False
