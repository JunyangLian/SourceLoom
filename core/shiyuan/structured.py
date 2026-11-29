"""结构化查询：Excel / CSV / TSV 的字段定位、过滤、计数、排名与集合交集（Task 19）。

查询时只读原始文件的表格内容（不修改原件），并限制行数与字段数；
返回结果必须带覆盖范围（工作表、读取行数、是否截断），避免把局部结果
说成全库总数。
"""

from __future__ import annotations

import csv
import io
import sqlite3
from pathlib import Path

MAX_ROWS = 5000
MAX_FILE_BYTES = 80 * 1024 * 1024
TABLE_EXTS = {"xlsx", "xls", "xlsm", "csv", "tsv"}


class StructuredError(RuntimeError):
    """表格无法读取或查询参数不合法，可原样返回给调用方。"""


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _resolve(conn: sqlite3.Connection, location_id: str | None,
             path: str | None) -> sqlite3.Row:
    if location_id:
        row = conn.execute(
            "SELECT l.location_id, l.asset_id, l.path, l.ext, l.availability"
            " FROM asset_locations l WHERE l.location_id = ?",
            (location_id,)).fetchone()
    elif path:
        row = conn.execute(
            "SELECT l.location_id, l.asset_id, l.path, l.ext, l.availability"
            " FROM asset_locations l WHERE l.path = ?", (path,)).fetchone()
    else:
        raise StructuredError("缺少 location_id 或 path")
    if row is None:
        raise StructuredError("未找到该文件")
    if row["availability"] != "AVAILABLE":
        raise StructuredError("文件当前不可用")
    ext = (row["ext"] or "").lower()
    if ext not in TABLE_EXTS:
        raise StructuredError(f"不支持结构化查询的文件类型：{ext or '未知'}")
    return row


def _read_delimited(path: Path) -> list[list[str]]:
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise StructuredError("文件过大，暂不支持结构化查询")
    text = _decode(path.read_bytes())
    sample = text[:4096]
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    if path.suffix.lower() == ".csv":
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
        except csv.Error:
            delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[list[str]] = []
    for index, row in enumerate(reader):
        if index >= MAX_ROWS:
            break
        rows.append([str(value) for value in row])
    return rows


def _read_excel(path: Path, sheet: str | None) -> tuple[str, list[list[str]]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确提示
        raise StructuredError("当前环境缺少 openpyxl，无法读取 Excel") from exc
    if path.stat().st_size > MAX_FILE_BYTES:
        raise StructuredError("文件过大，暂不支持结构化查询")
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise StructuredError(f"Excel 打开失败：{exc}") from exc
    try:
        if sheet:
            if sheet not in workbook.sheetnames:
                raise StructuredError(f"工作表不存在：{sheet}")
            worksheet = workbook[sheet]
        else:
            worksheet = workbook[workbook.sheetnames[0]]
        rows: list[list[str]] = []
        for index, row in enumerate(worksheet.iter_rows(values_only=True)):
            if index >= MAX_ROWS:
                break
            rows.append(["" if value is None else str(value) for value in row])
        return worksheet.title, rows
    finally:
        workbook.close()


def load_table(conn: sqlite3.Connection, *, location_id: str | None = None,
               path: str | None = None, sheet: str | None = None
               ) -> tuple[dict, list[list[str]], bool]:
    location = _resolve(conn, location_id, path)
    file_path = Path(location["path"])
    if not file_path.exists():
        raise StructuredError("原始文件已不在原位置，无法读取表格")
    ext = (location["ext"] or "").lower()
    if ext in {"csv", "tsv"}:
        if sheet:
            raise StructuredError("CSV/TSV 没有工作表，请去掉 sheet 参数")
        rows = _read_delimited(file_path)
        sheet_name = ""
    else:
        sheet_name, rows = _read_excel(file_path, sheet)
    truncated = len(rows) >= MAX_ROWS
    return {
        "location_id": location["location_id"],
        "asset_id": location["asset_id"],
        "name": file_path.name,
        "path": location["path"],
        "ext": ext,
        "sheet": sheet_name,
    }, rows, truncated


def _headers(rows: list[list[str]]) -> tuple[list[str], list[list[str]]]:
    if not rows:
        return [], []
    header = [value.strip() for value in rows[0]]
    seen: dict[str, int] = {}
    unique: list[str] = []
    for index, name in enumerate(header):
        label = name or f"列{index + 1}"
        if label in seen:
            seen[label] += 1
            label = f"{label}_{seen[label]}"
        else:
            seen[label] = 1
        unique.append(label)
    return unique, rows[1:]


def _as_number(value: str) -> float | None:
    text = (value or "").strip().replace(",", "")
    if text.endswith("%"):
        text = text[:-1]
        try:
            return float(text) / 100
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def _matches(value: str, op: str, expected) -> bool:
    op = (op or "eq").lower()
    if op == "contains":
        return str(expected).lower() in (value or "").lower()
    if op in {"gt", "ge", "lt", "le"}:
        left, right = _as_number(value), _as_number(str(expected))
        if left is None or right is None:
            raise StructuredError(f"字段值不是数字，无法比较：{value}")
        return {"gt": left > right, "ge": left >= right,
                "lt": left < right, "le": left <= right}[op]
    if op == "ne":
        return (value or "").strip() != str(expected).strip()
    if op == "in":
        values = expected if isinstance(expected, list) else [expected]
        return (value or "").strip() in {str(item).strip() for item in values}
    return (value or "").strip() == str(expected).strip()


def _row_dict(headers: list[str], row: list[str]) -> dict[str, str]:
    return {name: (row[index] if index < len(row) else "")
            for index, name in enumerate(headers)}


def query_table(conn: sqlite3.Connection, *, location_id: str | None = None,
                path: str | None = None, sheet: str | None = None,
                select: list[str] | None = None,
                filters: list[dict] | None = None,
                group_by: str | None = None,
                aggregate: str | None = None,
                order_by: str | None = None, order: str = "desc",
                limit: int = 100) -> dict:
    info, raw_rows, truncated = load_table(
        conn, location_id=location_id, path=path, sheet=sheet)
    headers, data_rows = _headers(raw_rows)
    if not headers:
        raise StructuredError("表格为空或没有表头")
    unknown = [name for name in (select or []) if name not in headers]
    filters = filters or []
    for item in filters:
        if item.get("field") not in headers:
            unknown.append(str(item.get("field")))
    if group_by and group_by not in headers:
        unknown.append(group_by)
    generated = {"group", "count"} if group_by else set()
    for field in select or []:
        generated.update({f"{field}_sum", f"{field}_avg"})
    if order_by and order_by not in headers and order_by not in generated:
        unknown.append(order_by)
    if unknown:
        raise StructuredError(
            f"字段不存在：{', '.join(sorted(set(unknown)))}；可用字段：{', '.join(headers)}")

    matched = []
    for row in data_rows:
        record = _row_dict(headers, row)
        if all(_matches(record.get(item["field"], ""), item.get("op", "eq"),
                        item.get("value")) for item in filters):
            matched.append(record)

    limit = max(1, min(int(limit), 1000))
    group_by = group_by or None
    aggregate = (aggregate or ("count" if group_by else "")).lower()
    if group_by:
        groups: dict[str, list[dict]] = {}
        for record in matched:
            groups.setdefault(record.get(group_by, ""), []).append(record)
        rows = []
        for key, records in groups.items():
            rows.append({"group": key, "count": len(records),
                         **_aggregate_fields(records, aggregate, select)})
        if order_by == group_by:
            order_by = "group"
        rows = _sort(rows, order_by or "count", order)
        rows = rows[:limit]
        columns = list(rows[0].keys()) if rows else ["group", "count"]
    elif aggregate and aggregate != "count":
        value = _aggregate_value(matched, aggregate, order_by)
        rows = [{"aggregate": aggregate, "value": value,
                 "matched_rows": len(matched)}]
        columns = ["aggregate", "value"]
    elif aggregate == "count":
        rows = [{"count": len(matched)}]
        columns = ["count"]
    else:
        projected = matched
        if order_by:
            projected = _sort(projected, order_by, order)
        rows = projected[:limit]
        columns = select or headers
        rows = [{name: record.get(name, "") for name in columns} for record in rows]

    return {
        "table": info,
        "columns": columns,
        "headers": headers,
        "rows": rows,
        "row_count": len(raw_rows) - (1 if raw_rows else 0),
        "matched_rows": len(matched),
        "returned_rows": len(rows),
        "truncated": truncated or (
            not aggregate and len(matched) > len(rows)),
        "coverage": {
            "sheet": info["sheet"] or None,
            "rows_scanned": len(data_rows),
            "row_limit": MAX_ROWS,
            "statement": "只覆盖本次读取的工作表与行数，不代表整个文件或全库总数。",
        },
    }


def _aggregate_value(records: list[dict], aggregate: str,
                     field: str | None) -> float | int | None:
    if aggregate == "count_distinct":
        if not field:
            raise StructuredError("count_distinct 需要 order_by 指定字段")
        return len({record.get(field, "") for record in records})
    if not field:
        raise StructuredError(f"{aggregate} 需要 order_by 指定数值字段")
    numbers = [_as_number(record.get(field, "")) for record in records]
    values = [value for value in numbers if value is not None]
    if not values:
        return None
    if aggregate == "sum":
        return round(sum(values), 6)
    if aggregate == "avg":
        return round(sum(values) / len(values), 6)
    if aggregate == "min":
        return min(values)
    if aggregate == "max":
        return max(values)
    raise StructuredError(f"不支持的聚合方式：{aggregate}")


def _aggregate_fields(records: list[dict], aggregate: str,
                      select: list[str] | None) -> dict:
    result = {}
    for field in select or []:
        values = [record.get(field, "") for record in records]
        numeric = [_as_number(value) for value in values]
        numbers = [value for value in numeric if value is not None]
        if numbers and len(numbers) == len(values):
            result[f"{field}_sum"] = round(sum(numbers), 6)
            result[f"{field}_avg"] = round(sum(numbers) / len(numbers), 6)
    return result


def _sort(rows: list[dict], field: str, order: str) -> list[dict]:
    reverse = (order or "desc").lower() != "asc"

    def key(row: dict):
        value = row.get(field, "")
        number = _as_number(str(value))
        return (1, number, "") if number is not None else (0, 0.0, str(value))

    return sorted(rows, key=key, reverse=reverse)


def intersect_tables(conn: sqlite3.Connection, *, location_a: str,
                     field_a: str, location_b: str, field_b: str,
                     limit: int = 100, sheet_a: str | None = None,
                     sheet_b: str | None = None) -> dict:
    info_a, raw_a, truncated_a = load_table(
        conn, location_id=location_a, sheet=sheet_a)
    info_b, raw_b, truncated_b = load_table(
        conn, location_id=location_b, sheet=sheet_b)
    headers_a, rows_a = _headers(raw_a)
    headers_b, rows_b = _headers(raw_b)
    if field_a not in headers_a:
        raise StructuredError(f"字段不存在：{field_a}；可用字段：{', '.join(headers_a)}")
    if field_b not in headers_b:
        raise StructuredError(f"字段不存在：{field_b}；可用字段：{', '.join(headers_b)}")
    values_a = {row[headers_a.index(field_a)].strip()
                for row in rows_a if len(row) > headers_a.index(field_a)}
    values_b = {row[headers_b.index(field_b)].strip()
                for row in rows_b if len(row) > headers_b.index(field_b)}
    values_a.discard("")
    values_b.discard("")
    common = sorted(values_a & values_b)
    return {
        "a": info_a,
        "b": info_b,
        "field_a": field_a,
        "field_b": field_b,
        "a_distinct": len(values_a),
        "b_distinct": len(values_b),
        "intersection_count": len(common),
        "intersection": common[: max(1, min(int(limit), 1000))],
        "truncated": truncated_a or truncated_b or len(common) > limit,
        "coverage": {
            "sheets": [info_a["sheet"] or None, info_b["sheet"] or None],
            "row_limit": MAX_ROWS,
            "statement": "按读取到的工作表与行数计算交集，不代表全库集合大小。",
        },
    }
