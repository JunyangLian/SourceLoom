"""M4.2 零重依赖本地表格计算（仅标准库与已内置 openpyxl；无动态代码执行、无网络、无子进程）。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from .models import PaError

ALLOWED_OPS = ("sum", "avg", "min", "max", "count", "median", "diff", "ratio")
MAX_ROWS = 200_000
MAX_FILE_BYTES = 50 * 1024 * 1024
DEFAULT_TIMEOUT_S = 10.0
_FILTER_OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "contains"}


def _resolve_asset(conn, asset_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT al.asset_id, al.path, al.rel_path, al.ext, al.source_id"
        " FROM asset_locations al WHERE al.asset_id = ?"
        " ORDER BY al.last_seen_at DESC LIMIT 1",
        (asset_id,),
    ).fetchone()
    if row is None:
        raise PaError(404, "asset_not_found", "未找到对应表格资产")
    path = Path(str(row["path"] or ""))
    ext = str(row["ext"] or path.suffix.lstrip(".") or "").lower().lstrip(".")
    return {
        "asset_id": asset_id,
        "path": path,
        "ext": ext,
        "doc_name": path.name,
        "source_id": row["source_id"],
    }


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value).strip()


def _read_csv_rows(path: Path, *, deadline: float) -> list[list[str]]:
    raw = path.read_bytes()
    if len(raw) > MAX_FILE_BYTES:
        raise PaError(400, "table_too_large", "表格文件超过体积上限，已拒绝读取")
    text = None
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise PaError(400, "table_decode_failed", "无法解码表格文本")
    rows: list[list[str]] = []
    for row in csv.reader(io.StringIO(text)):
        if time.perf_counter() > deadline:
            raise PaError(400, "table_timeout", "表格计算超过 10 秒上限，已中止")
        rows.append([str(c or "").strip() for c in row])
        if len(rows) > MAX_ROWS + 1:
            raise PaError(400, "table_too_large", "表格行数超过上限，已拒绝读取")
    return rows


def _read_xlsx_rows(path: Path, sheet: str | None, *, deadline: float) -> tuple[list[list[Any]], str]:
    try:
        import openpyxl  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise PaError(400, "openpyxl_unavailable", "当前环境缺少 openpyxl，无法读取 Excel") from exc
    if path.stat().st_size > MAX_FILE_BYTES:
        raise PaError(400, "table_too_large", "表格文件超过体积上限，已拒绝读取")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_name = sheet if sheet and sheet in wb.sheetnames else wb.sheetnames[0]
        ws = wb[sheet_name]
        rows: list[list[Any]] = []
        for row in ws.iter_rows(values_only=True):
            if time.perf_counter() > deadline:
                raise PaError(400, "table_timeout", "表格计算超过 10 秒上限，已中止")
            rows.append(list(row))
            if len(rows) > MAX_ROWS + 1:
                raise PaError(400, "table_too_large", "表格行数超过上限，已拒绝读取")
        return rows, sheet_name
    finally:
        wb.close()


def _load_table(
    conn,
    asset_id: str,
    sheet: str | None,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    if timeout_s <= 0:
        raise PaError(400, "table_timeout", "表格计算超过 10 秒上限，已中止")
    deadline = time.perf_counter() + float(timeout_s)
    asset = _resolve_asset(conn, asset_id)
    path: Path = asset["path"]
    if not path.exists():
        raise PaError(404, "table_file_missing", "表格源文件当前不可用")
    ext = asset["ext"]
    sheet_name = sheet
    if ext in {"xlsx", "xlsm"}:
        raw_rows, sheet_name = _read_xlsx_rows(path, sheet, deadline=deadline)
    elif ext in {"csv", "tsv"}:
        raw_rows = _read_csv_rows(path, deadline=deadline)
    else:
        raise PaError(400, "unsupported_table_format", "仅支持 CSV / XLSX 表格计算")
    if not raw_rows:
        raise PaError(400, "empty_table", "表格为空")
    headers = [_cell_text(c) or f"列{i + 1}" for i, c in enumerate(raw_rows[0])]
    data_rows: list[list[Any]] = []
    for row in raw_rows[1:]:
        if time.perf_counter() > deadline:
            raise PaError(400, "table_timeout", "表格计算超过 10 秒上限，已中止")
        if all(_cell_text(c) == "" for c in row):
            continue
        padded = list(row) + [""] * max(0, len(headers) - len(row))
        data_rows.append(padded[: len(headers)])
    return {
        "asset": asset,
        "sheet": sheet_name,
        "headers": headers,
        "rows": data_rows,
        "total_rows": len(data_rows),
    }


def _parse_decimal(value: Any) -> Decimal | None:
    text = _cell_text(value).replace(",", "").replace("¥", "").replace("￥", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _infer_type(values: list[Any]) -> str:
    non_empty = [v for v in values if _cell_text(v) != ""]
    if not non_empty:
        return "text"
    numeric = sum(1 for v in non_empty if _parse_decimal(v) is not None)
    return "number" if numeric == len(non_empty) else "text"


def inspect_table(
    conn,
    asset_id: str,
    sheet: str | None = None,
    limit_rows: int = 20,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    table = _load_table(conn, asset_id, sheet, timeout_s=timeout_s)
    headers = table["headers"]
    rows = table["rows"]
    limit = max(1, min(int(limit_rows or 20), 100))
    columns = []
    for idx, name in enumerate(headers):
        col_values = [r[idx] if idx < len(r) else "" for r in rows[: min(len(rows), 200)]]
        columns.append({"name": name, "inferred_type": _infer_type(col_values)})
    sample = [
        {headers[i]: _cell_text(r[i]) for i in range(len(headers))}
        for r in rows[:limit]
    ]
    return {
        "asset_id": asset_id,
        "doc_name": table["asset"]["doc_name"],
        "sheet": table["sheet"],
        "headers": headers,
        "columns": columns,
        "total_rows": table["total_rows"],
        "row_range": f"1-{table['total_rows'] + 1}",
        "sample_rows": sample,
    }


def _match_filters(row: list[Any], headers: list[str], filters: Any) -> bool:
    if not filters:
        return True
    if isinstance(filters, dict):
        filters = [{"column": k, "op": "eq", "value": v} for k, v in filters.items()]
    if not isinstance(filters, list):
        raise PaError(400, "invalid_filters", "filters 格式非法")
    for item in filters:
        if not isinstance(item, dict):
            raise PaError(400, "invalid_filters", "filters 格式非法")
        col = str(item.get("column") or "")
        if col not in headers:
            raise PaError(400, "unknown_filter_column", f"过滤列不存在：{col}")
        op = str(item.get("op") or "eq")
        if op not in _FILTER_OPS:
            raise PaError(400, "invalid_filter_op", f"不支持的过滤操作：{op}")
        actual = _cell_text(row[headers.index(col)])
        expected = _cell_text(item.get("value"))
        if op == "eq" and actual != expected:
            return False
        if op == "ne" and actual == expected:
            return False
        if op == "contains" and expected not in actual:
            return False
        if op in {"gt", "gte", "lt", "lte"}:
            a, b = _parse_decimal(actual), _parse_decimal(expected)
            if a is None or b is None:
                return False
            if op == "gt" and not (a > b):
                return False
            if op == "gte" and not (a >= b):
                return False
            if op == "lt" and not (a < b):
                return False
            if op == "lte" and not (a <= b):
                return False
    return True


def _compute_op(op: str, values: list[Decimal]) -> Decimal:
    if op == "count":
        return Decimal(len(values))
    if not values:
        raise PaError(400, "empty_column_values", "目标列没有可计算数值")
    if op == "sum":
        return sum(values, Decimal("0"))
    if op == "avg":
        return sum(values, Decimal("0")) / Decimal(len(values))
    if op == "min":
        return min(values)
    if op == "max":
        return max(values)
    if op == "median":
        ordered = sorted(values)
        mid = len(ordered) // 2
        if len(ordered) % 2 == 1:
            return ordered[mid]
        return (ordered[mid - 1] + ordered[mid]) / Decimal("2")
    if op == "diff":
        if len(values) < 2:
            raise PaError(400, "diff_requires_two_values", "diff 至少需要两个数值")
        return values[0] - values[1]
    if op == "ratio":
        if len(values) < 2 or values[1] == 0:
            raise PaError(400, "ratio_requires_nonzero_denominator", "ratio 需要两个数值且分母非零")
        return values[0] / values[1]
    raise PaError(400, "invalid_op", f"不支持的计算操作：{op}")


def _dec_str(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _dec_round_str(value: Decimal, places: int = 2) -> str:
    """按固定小数位四舍五入后去除尾零；整数结果与原值字符串保持一致。"""
    quantum = Decimal("1").scaleb(-max(0, int(places)))
    rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    return _dec_str(rounded)


def aggregate_table(
    conn,
    asset_id: str,
    sheet: str | None = None,
    op: str = "sum",
    column: str = "",
    group_by: str | None = None,
    filters: Any = None,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    started = time.perf_counter()
    op = str(op or "").strip().lower()
    if op not in ALLOWED_OPS:
        raise PaError(400, "invalid_op", f"不支持的计算操作：{op}")
    table = _load_table(conn, asset_id, sheet, timeout_s=timeout_s)
    headers = table["headers"]
    if column not in headers:
        raise PaError(400, "unknown_column", f"目标列不存在：{column}")
    if group_by and group_by not in headers:
        raise PaError(400, "unknown_group_column", f"分组列不存在：{group_by}")
    col_idx = headers.index(column)
    filtered: list[list[Any]] = []
    for row in table["rows"]:
        if time.perf_counter() > started + float(timeout_s):
            raise PaError(400, "table_timeout", "表格计算超过 10 秒上限，已中止")
        if _match_filters(row, headers, filters):
            filtered.append(row)
    expr = f"{op}({column})"
    if group_by:
        expr += f" GROUP BY {group_by}"
    if filters:
        expr += f" FILTER {json.dumps(filters, ensure_ascii=False, sort_keys=True)}"
    digest = hashlib.sha256(
        f"{asset_id}|{table['sheet'] or ''}|{expr}|{len(filtered)}".encode("utf-8")
    ).hexdigest()[:32]

    def _values(rows: list[list[Any]]) -> list[Decimal]:
        vals: list[Decimal] = []
        for row in rows:
            if time.perf_counter() > started + float(timeout_s):
                raise PaError(400, "table_timeout", "表格计算超过 10 秒上限，已中止")
            if op == "count" and _cell_text(row[col_idx]) == "":
                continue
            num = _parse_decimal(row[col_idx])
            if num is None:
                if _cell_text(row[col_idx]) == "":
                    continue
                raise PaError(400, "non_numeric_column", f"列 {column} 含非数值内容，拒绝计算")
            vals.append(num)
        return vals

    result: dict[str, Any] = {
        "asset_id": asset_id,
        "doc_name": table["asset"]["doc_name"],
        "sheet": table["sheet"],
        "row_range": f"2-{table['total_rows'] + 1}" if table["total_rows"] else "无数据行",
        "expression": expr,
        "expression_hash": digest,
        "op": op,
        "column": column,
        "group_by": group_by or None,
        "filters": filters or None,
        "matched_rows": len(filtered),
    }
    if group_by:
        g_idx = headers.index(group_by)
        grouped: dict[str, list[list[Any]]] = {}
        for row in filtered:
            key = _cell_text(row[g_idx])
            grouped.setdefault(key, []).append(row)
        groups = []
        for key in sorted(grouped):
            vals = _values(grouped[key])
            if not vals and op != "count":
                continue
            computed = _compute_op(op, vals)
            groups.append({
                "key": key,
                "count": len(vals),
                "value": _dec_str(computed),
                "value_rounded": _dec_round_str(computed),
            })
        result["value"] = None
        result["value_rounded"] = None
        result["groups"] = groups
    else:
        vals = _values(filtered)
        computed = _compute_op(op, vals)
        result["value"] = _dec_str(computed)
        result["value_rounded"] = _dec_round_str(computed)
        result["groups"] = []
    result["sample_rows"] = [
        {headers[i]: _cell_text(r[i]) for i in range(len(headers))}
        for r in filtered[:5]
    ]
    result["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
    result["truncated"] = False
    return result
