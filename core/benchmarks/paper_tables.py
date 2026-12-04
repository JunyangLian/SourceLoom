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


# ---------------------------------------------------------------------------
# 坐标重建：论文 PDF 的表格多是书签式横线（booktabs），find_tables 的 lines
# 策略抽不到，text 策略会把双栏正文混进单元格。这里直接按词框聚行、按表头
# 锚点分列，专门服务表格题评测集；不改动默认索引/检索流程。
# ---------------------------------------------------------------------------

_WORD_GAP = 4.0          # 同一个单元格内相邻词的 x 间隙上限（pt）
_ROW_TOLERANCE = 2.0     # 同一行的 y 容差（pt）
_VALUE = re.compile(
    r"^-?\d+(?:\.\d+)?%?×?$"
    r"|^-?\d+(?:\.\d+)?\s*±\s*\d+(?:\.\d+)?%?$")
_CAPTION = re.compile(r"^Table\s+(\d+[A-Za-z]?)\s*[:：]?")
_YEAR = re.compile(r"^(?:19|20)\d{2}$")


def _word_rows(words) -> list[list[tuple]]:
    """把 PyMuPDF 的 words 按 y 聚成文本行（从左到右）。"""
    ordered = sorted(words, key=lambda item: (item[1], item[0]))
    rows: list[list[tuple]] = []
    current: list[tuple] = []
    last_y = None
    for word in ordered:
        if last_y is None or abs(word[1] - last_y) <= _ROW_TOLERANCE:
            current.append(word)
            last_y = word[1] if last_y is None else (last_y + word[1]) / 2
        else:
            rows.append(sorted(current, key=lambda item: item[0]))
            current = [word]
            last_y = word[1]
    if current:
        rows.append(sorted(current, key=lambda item: item[0]))
    return rows


def _row_cells(row: list[tuple]) -> list[dict]:
    """行内按 x 间隙切单元格；单元格保留 x0/x1/中心点，供列锚点匹配。"""
    groups: list[list[tuple]] = []
    current: list[tuple] = [row[0]]
    for word in row[1:]:
        if word[0] - current[-1][2] <= _WORD_GAP:
            current.append(word)
        else:
            groups.append(current)
            current = [word]
    groups.append(current)
    return [{
        "text": " ".join(item[4] for item in group),
        "x0": group[0][0],
        "y0": group[0][1],
        "x1": group[-1][2],
        "center": (group[0][0] + group[-1][2]) / 2,
        "words": len(group),
    } for group in groups]


def _looks_like_prose(cells: list[dict]) -> bool:
    # 表格单元格最多几个词（"1141.7 ± 880.4" 3 个、"Write & Improve 2024" 4 个）；
    # 正文行按行聚合后往往出现 6 个词以上的长单元格。
    return any(cell["words"] >= 6 for cell in cells)


def _is_value(text: str) -> bool:
    return bool(_VALUE.match((text or "").replace(",", "").strip()))


def _band_rows(page, caption_y: float) -> list[list[dict]]:
    """从标题往上收集表格行；遇到正文段落/标题行即停止。"""
    words = [word for word in page.get_text("words") if word[3] <= caption_y - 1]
    rows = _word_rows(words)
    kept: list[list[dict]] = []
    for row in reversed(rows):
        cells = _row_cells(row)
        if _looks_like_prose(cells):
            break
        if len(cells) < 3 and not any(_is_value(cell["text"]) for cell in cells):
            # 单列短行通常是章节标题/页码，不能当表头。
            break
        kept.append(cells)
    kept.reverse()
    return kept


def _anchor_index(cell: dict, anchors: list[dict]) -> int:
    return min(range(len(anchors)),
               key=lambda index: abs(cell["center"] - anchors[index]["center"]))


def _build_table(rows: list[list[dict]], *, page: int, no: str,
                 caption: str) -> dict | None:
    first_data = None
    for index, cells in enumerate(rows):
        if any(_is_value(cell["text"]) for cell in cells):
            first_data = index
            break
    if first_data is None or first_data < 1:
        return None
    header = rows[:first_data][-3:]
    data = rows[first_data:]
    anchors = list(header[-1])
    if len(anchors) < 2:
        return None
    anchors.sort(key=lambda cell: cell["x0"])
    # 行标签列（如 Model）可能只出现在上一行表头里，需要补成锚点，
    # 否则数据行的标签会被就近塞进第一个数值列而丢失。
    extras = [cell for header_row in header[:-1] for cell in header_row
              if cell["x1"] <= anchors[0]["x0"] - 5]
    if extras:
        anchors = sorted(extras + anchors, key=lambda cell: cell["x0"])
    group_cells = sorted(
        (cell for header_row in header[:-1] for cell in header_row),
        key=lambda cell: cell["center"])
    hierarchical = False

    def prefix_for(anchor: dict) -> str:
        nonlocal hierarchical
        if not group_cells:
            return ""
        # 组标题的边界取相邻组标题中心的中点；第一个组的左边界取
        # “左侧最近的列锚点”与组中心的中点（Gemma4-12B 只覆盖 tokens，
        # 不能扩散到左边的 Chars）。这样同时兼容单列换行表头和多级表头。
        left = None
        for cell in anchors:
            if cell["center"] < group_cells[0]["center"] - 2.0:
                left = cell["center"]
        low = (left + group_cells[0]["center"]) / 2 if left is not None else float("-inf")
        for index, group in enumerate(group_cells):
            high = ((group["center"] + group_cells[index + 1]["center"]) / 2
                    if index + 1 < len(group_cells) else float("inf"))
            if low <= anchor["center"] < high:
                # 统计该组实际覆盖了多少个数值列：覆盖 ≥2 列才算真正的多级表头。
                if sum(1 for cell in anchors
                       if low <= cell["center"] < high) >= 2:
                    hierarchical = True
                return group["text"]
            low = high
        return ""

    numeric = set()
    for cells in data:
        for cell in cells:
            if _is_value(cell["text"]):
                numeric.add(_anchor_index(cell, anchors))
    if len(numeric) < 2:
        return None
    first_value = min(numeric)

    paths: dict[int, str] = {}
    for column in sorted(numeric):
        anchor = anchors[column]
        prefix = prefix_for(anchor)
        if prefix == anchor["text"]:
            prefix = ""
        paths[column] = " ".join(part for part in (prefix, anchor["text"])
                                 if part).strip()
    if len(paths.values()) != len(set(paths.values())):
        return None

    records: list[dict] = []
    last_labels: dict[int, str] = {}
    seen_labels: set[str] = set()
    for cells in data:
        labels: dict[int, str] = {}
        values: dict[int, str] = {}
        for cell in cells:
            column = _anchor_index(cell, anchors)
            if column < first_value:
                labels[column] = cell["text"]
            elif column in paths and _is_value(cell["text"]):
                if column in values:
                    # 一行里两个数值落到同一列锚点：表头把多列合并了
                    # （如 "p@1 p@16"），无法唯一定位单元格，整张表弃用。
                    return None
                values[column] = cell["text"]
        if not values:
            continue
        for column, text in labels.items():
            last_labels[column] = text
        label = " / ".join(last_labels[column] for column in sorted(last_labels)
                           if column < first_value)
        if not label or label in seen_labels:
            continue
        seen_labels.add(label)
        records.append({
            "label": label,
            "values": {paths[column]: value for column, value in values.items()},
        })
    if len(records) < 2:
        return None
    return {
        "page": page,
        "table_no": no,
        "caption": caption,
        "header_depth": 2 if hierarchical else 1,
        "columns": [paths[column] for column in sorted(paths)],
        "rows": records,
    }


def caption_pages(path: str | Path) -> set[int]:
    """页面上以 `Table N:` 开头的标题行所在页（严格口径，不含正文引用）。"""
    import fitz

    pattern = re.compile(r"^Table\s+\d+[A-Za-z]?\s*[:：]")
    pages: set[int] = set()
    try:
        document = fitz.open(str(path))
    except Exception:  # noqa: BLE001
        return pages
    try:
        for page_index, page in enumerate(document, start=1):
            try:
                rows = _word_rows(page.get_text("words"))
            except Exception:  # noqa: BLE001
                continue
            for row in rows:
                cells = _row_cells(row)
                joined = " ".join(cell["text"] for cell in cells[:4])
                if pattern.match(joined):
                    pages.add(page_index)
                    break
    finally:
        document.close()
    return pages


def extract_caption_tables(path: str | Path, max_tables: int = 40) -> list[dict]:
    """按 `Table N` 标题定位表带，用词坐标重建表格。"""
    import fitz

    tables: list[dict] = []
    try:
        document = fitz.open(str(path))
    except Exception:  # noqa: BLE001
        return tables
    try:
        for page_index, page in enumerate(document, start=1):
            try:
                text = page.get_text("text") or ""
            except Exception:  # noqa: BLE001
                continue
            if "table" not in text.lower():
                continue
            rows = _word_rows(page.get_text("words"))
            cells = [_row_cells(row) for row in rows]
            captions = []
            for row_cells in cells:
                joined = " ".join(cell["text"] for cell in row_cells[:4])
                match = _CAPTION.match(joined)
                if match:
                    captions.append({
                        "no": match.group(1),
                        "caption": " ".join(cell["text"] for cell in row_cells)[:300],
                        "y": row_cells[0]["y0"],
                    })
            for caption in captions:
                band = _band_rows(page, caption["y"])
                table = _build_table(band, page=page_index, no=caption["no"],
                                     caption=caption["caption"])
                if table is not None:
                    table["table_id"] = (
                        f"{Path(path).stem}_p{page_index}_t{caption['no']}")
                    tables.append(table)
                    if len(tables) >= max_tables:
                        return tables
    finally:
        document.close()
    return tables


def build_questions(tables_by_paper: dict[str, list[dict]],
                    papers: list[dict],
                    max_questions: int = 30) -> list[dict]:
    """从重建的表格里挑可唯一定位的单元格，生成待人工核对题。"""
    import hashlib

    meta = {paper["name"]: paper for paper in papers}
    pools: dict[str, list[dict]] = {"simple": [], "multi_level": [],
                                    "same_metric": []}
    for name, tables in tables_by_paper.items():
        paper = meta.get(name)
        if paper is None:
            continue
        for table in tables:
            suffix_count: dict[str, int] = {}
            for column in table["columns"]:
                suffix = column.split()[-1].lower()
                suffix_count[suffix] = suffix_count.get(suffix, 0) + 1
            for row in table["rows"]:
                for column, value in row["values"].items():
                    if len(value) > 12 or _YEAR.match(value):
                        continue
                    if value.replace(",", "").replace(".", "") in {"0", "1"}:
                        continue
                    suffix = column.split()[-1].lower()
                    if table["header_depth"] >= 2:
                        category = "multi_level"
                    elif suffix_count.get(suffix, 0) > 1:
                        category = "same_metric"
                    else:
                        category = "simple"
                    pools[category].append({
                        "paper": name,
                        "version_id": paper.get("version_id"),
                        "title": paper.get("title") or name,
                        "table_id": table["table_id"],
                        "table_no": table["table_no"],
                        "page": table["page"],
                        "caption": table["caption"],
                        "row_label": row["label"],
                        "column_path": column,
                        "answer": value,
                        "unit": "%" if value.endswith("%") else ("×" if "×" in value else ""),
                        "category": category,
                        "header_depth": table["header_depth"],
                        "unique_locate": sum(
                            1 for other in table["rows"]
                            if other["label"] == row["label"]
                            and column in other["values"]) == 1,
                    })

    caps = {"simple": max(8, max_questions // 2),
            "multi_level": max(6, max_questions // 3),
            "same_metric": max(6, max_questions // 3)}
    selected: list[dict] = []
    used: set[tuple] = set()
    order = ["simple", "multi_level", "same_metric"]
    round_index = 0
    while len(selected) < max_questions and any(pools.values()):
        progressed = False
        for category in order:
            pool = pools[category]
            if not pool or caps[category] <= 0:
                continue
            # 轮转取题，优先分散到不同论文。
            pool.sort(key=lambda item: (
                sum(1 for chosen in selected if chosen["paper"] == item["paper"]),
                item["paper"], item["page"], item["table_no"],
                item["row_label"], item["column_path"]))
            item = pool.pop(0)
            if not item.get("unique_locate"):
                continue
            key = (item["paper"], item["table_id"], item["row_label"],
                   item["column_path"])
            if key in used:
                continue
            used.add(key)
            caps[category] -= 1
            identifier = hashlib.sha1(
                "|".join(key).encode("utf-8")).hexdigest()[:12]
            item.update({
                "id": f"tq_{identifier}",
                "task": "paper_table",
                "type": "table_lookup",
                "answerable": True,
                "query": (f'In Table {item["table_no"]} of "{item["title"]}", '
                          f'what is the {item["column_path"]} for '
                          f'"{item["row_label"]}"?'),
                "query_zh": (f'论文《{item["title"]}》表 {item["table_no"]}'
                             f'（第 {item["page"]} 页）中，'
                             f'{item["row_label"]} 的 {item["column_path"]} 是多少？'),
                "verification": "machine_checked",
                "reviewer": "",
            })
            selected.append(item)
            progressed = True
            if len(selected) >= max_questions:
                break
        round_index += 1
        if not progressed or round_index > max_questions * 4:
            break
    return selected

