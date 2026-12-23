"""M4.3 Studio 结构化成品交付物：对比矩阵 XLSX / Markdown / 自包含 HTML 核查简报。"""

from __future__ import annotations

import base64
import html
import io
import json
from datetime import datetime
from typing import Any

from .. import store
from .models import PaError

ARTIFACT_FORMATS = ("comparison_xlsx", "comparison_md", "timeline_md", "brief_html")

_STATE_LABELS = {
    "current": "现行有效",
    "pending": "待核实",
    "changed": "版本已变",
    "unavailable": "不可用",
    "draft": "讨论稿",
    "draft_or_unconfirmed": "讨论稿",
    "revoked": "已撤销",
}
_STATE_FILLS = {
    "现行有效": "C6EFCE",
    "讨论稿": "FFEB9C",
    "待核实": "FFD8A8",
    "已撤销": "FFC7CE",
}


def _load_message(conn, conversation_id: str, message_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM pa_messages WHERE conversation_id = ? AND message_id = ?",
        (conversation_id, message_id),
    ).fetchone()
    if row is None:
        raise PaError(404, "message_not_found", "未找到要导出的回答")
    cites = conn.execute(
        "SELECT * FROM pa_message_citations WHERE message_id = ? ORDER BY n ASC",
        (message_id,),
    ).fetchall()
    trace = conn.execute(
        "SELECT verification_json FROM pa_turn_traces WHERE message_id = ?"
        " ORDER BY created_at DESC LIMIT 1",
        (message_id,),
    ).fetchone()
    blocks = []
    try:
        parsed = json.loads(row["blocks_json"]) if isinstance(row["blocks_json"], str) else (row["blocks_json"] or [])
        if isinstance(parsed, list):
            blocks = [b for b in parsed if isinstance(b, dict)]
    except ValueError:
        blocks = []
    gaps = []
    try:
        parsed_gaps = json.loads(row["gaps_json"]) if isinstance(row["gaps_json"], str) else (row["gaps_json"] or [])
        if isinstance(parsed_gaps, list):
            gaps = [str(g) for g in parsed_gaps if str(g or "").strip()]
    except ValueError:
        gaps = []
    verification: dict[str, Any] = {}
    if trace is not None:
        try:
            verification = json.loads(trace["verification_json"] or "{}")
        except ValueError:
            verification = {}
    citations = [
        {
            "n": int(c["n"]),
            "name": str(c["doc_name"] or "未命名资料"),
            "state": str(c["state"] or "current"),
            "state_label": _STATE_LABELS.get(str(c["state"] or "current"), str(c["state"] or "待核实")),
            "page": c["page"],
            "sheet": c["sheet"],
            "excerpt": str(c["excerpt"] or ""),
            "source_label": str(c["source_label"] or ""),
            "ext": str(c["ext"] or ""),
        }
        for c in cites
    ]
    return {
        "message": row,
        "citations": citations,
        "blocks": blocks,
        "gaps": gaps,
        "verification": verification if isinstance(verification, dict) else {},
    }


def _location_text(c: dict[str, Any]) -> str:
    if c.get("page"):
        return f"第 {c['page']} 页"
    if c.get("sheet"):
        return f"工作表 {c['sheet']}"
    return "片段"


def _summary_blocks(blocks: list[dict[str, Any]], content: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for b in blocks:
        label = str(b.get("label") or "结论")
        text = str(b.get("content") or "").strip()
        if text:
            out.append((label, text))
    if not out and str(content or "").strip():
        out.append(("核心结论", str(content).strip()))
    return out


def _build_comparison_xlsx(data: dict[str, Any], generated_at: str) -> bytes:
    from openpyxl import Workbook  # type: ignore
    from openpyxl.styles import Alignment, Font, PatternFill  # type: ignore
    from openpyxl.utils import get_column_letter  # type: ignore

    wb = Workbook()
    ws = wb.active
    ws.title = "对比矩阵"
    headers = ["序号", "文件", "状态", "位置", "原文摘录", "引用编号", "知识库"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DCE6F2")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for c in data["citations"]:
        ws.append([
            c["n"], c["name"], c["state_label"], _location_text(c),
            c["excerpt"], f"E{c['n']}", c["source_label"],
        ])
        row_idx = ws.max_row
        fill_color = _STATE_FILLS.get(c["state_label"])
        if fill_color:
            ws.cell(row=row_idx, column=3).fill = PatternFill("solid", fgColor=fill_color)
        for col in range(1, len(headers) + 1):
            ws.cell(row=row_idx, column=col).alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    widths = [6, 26, 12, 14, 60, 10, 14]
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width

    summary = wb.create_sheet("生成摘要")
    summary.append(["字段", "值"])
    for cell in summary[1]:
        cell.font = Font(bold=True)
    summary.append(["生成时间", generated_at])
    summary.append(["消息编号", str(data["message"]["message_id"])])
    summary.append(["会话编号", str(data["message"]["conversation_id"])])
    summary.append(["引用条数", len(data["citations"])])
    summary.append(["未决缺口数", len(data["gaps"])])
    ver = data.get("verification") or {}
    summary.append(["核验通过", int(ver.get("passed") or 0)])
    summary.append(["核验拦截", int(ver.get("blocked") or 0)])
    for label, text in _summary_blocks(data["blocks"], data["message"]["content"]):
        summary.append([label, text])
    for i, gap in enumerate(data["gaps"], start=1):
        summary.append([f"缺口{i}", gap])
    summary.column_dimensions["A"].width = 16
    summary.column_dimensions["B"].width = 80

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _md_escape(text: Any) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def _build_comparison_md(data: dict[str, Any], generated_at: str) -> str:
    lines = [
        "# 结构化对比矩阵",
        "",
        f"> 生成时间：{generated_at} · 消息：`{data['message']['message_id']}`",
        "",
        "## 核心结论",
        "",
    ]
    blocks = _summary_blocks(data["blocks"], data["message"]["content"])
    if not blocks:
        lines.append("- （暂无结论）")
    for label, text in blocks:
        lines.append(f"- **{_md_escape(label)}**：{_md_escape(text)}")
    lines += [
        "",
        "## 版本适用范围与出处对照",
        "",
        "| 引用 | 文件 | 状态 | 位置 | 原文摘录 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for c in data["citations"]:
        lines.append(
            f"| E{c['n']} | {_md_escape(c['name'])} | {_md_escape(c['state_label'])} | "
            f"{_md_escape(_location_text(c))} | {_md_escape(c['excerpt'])} |"
        )
    if not data["citations"]:
        lines.append("| — | （无引用） | — | — | — |")
    if data["gaps"]:
        lines += ["", "## 未决缺口", ""]
        lines += [f"- {_md_escape(g)}" for g in data["gaps"]]
    return "\n".join(lines).strip() + "\n"


def _build_timeline_md(data: dict[str, Any], generated_at: str) -> str:
    created = str(data["message"]["created_at"] or generated_at)
    lines = [
        "# 决策演进时间线",
        "",
        f"> 生成时间：{generated_at} · 消息创建时间：{created}",
        "",
        "| 时间 | 事件 | 状态 | 出处 |",
        "| --- | --- | --- | --- |",
        f"| {_md_escape(created)} | 回答生成 | 已完成 | `{data['message']['message_id']}` |",
    ]
    for c in data["citations"]:
        lines.append(
            f"| {_md_escape(created)} | 引用《{_md_escape(c['name'])}》 | "
            f"{_md_escape(c['state_label'])} | E{c['n']} · {_md_escape(_location_text(c))} |"
        )
    if data["gaps"]:
        for gap in data["gaps"]:
            lines.append(f"| {_md_escape(created)} | 待补依据：{_md_escape(gap)} | 待核实 | — |")
    lines += ["", "## 结论摘录", ""]
    for label, text in _summary_blocks(data["blocks"], data["message"]["content"]):
        lines.append(f"- **{_md_escape(label)}**：{_md_escape(text)}")
    return "\n".join(lines).strip() + "\n"


def _html_text(text: Any) -> str:
    escaped = html.escape(str(text or ""), quote=True)
    # 防止正文中夹带外链被误当作资源加载
    return escaped.replace("http://", "http&#58;//").replace("https://", "https&#58;//")


def _build_brief_html(data: dict[str, Any], generated_at: str) -> str:
    title = "核查简报"
    conclusion_rows = []
    for label, text in _summary_blocks(data["blocks"], data["message"]["content"]):
        conclusion_rows.append(
            f"<tr><th>{_html_text(label)}</th><td>{_html_text(text)}</td></tr>"
        )
    if not conclusion_rows:
        conclusion_rows.append("<tr><td colspan=\"2\">（暂无结论）</td></tr>")
    cite_rows = []
    detail_items = []
    for c in data["citations"]:
        cite_rows.append(
            "<tr>"
            f"<td>E{c['n']}</td>"
            f"<td>{_html_text(c['name'])}</td>"
            f"<td>{_html_text(c['state_label'])}</td>"
            f"<td>{_html_text(_location_text(c))}</td>"
            f"<td>{_html_text(c['excerpt'])}</td>"
            "</tr>"
        )
        detail_items.append(
            "<details class=\"cite\">"
            f"<summary>E{c['n']} · {_html_text(c['name'])} · {_html_text(_location_text(c))}</summary>"
            f"<p>{_html_text(c['excerpt'])}</p>"
            "</details>"
        )
    if not cite_rows:
        cite_rows.append("<tr><td colspan=\"5\">（无引用）</td></tr>")
    gap_items = "".join(f"<li>{_html_text(g)}</li>" for g in data["gaps"]) or "<li>无未决缺口</li>"
    ver = data.get("verification") or {}
    html_doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_html_text(title)}</title>
<style>
body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; margin: 0; padding: 28px; color: #1f2d3d; background: #f6f8fb; }}
main {{ max-width: 960px; margin: 0 auto; background: #fff; padding: 28px 32px; border-radius: 14px; box-shadow: 0 4px 18px rgba(20,40,70,.08); }}
h1 {{ margin: 0 0 6px; font-size: 24px; }}
h2 {{ margin: 24px 0 10px; font-size: 17px; border-left: 4px solid #3b82c4; padding-left: 10px; }}
.meta {{ color: #6b7c91; font-size: 12px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th, td {{ border: 1px solid #dce6f2; padding: 8px 10px; text-align: left; vertical-align: top; }}
th {{ background: #eef4fb; width: 140px; }}
details.cite {{ margin: 6px 0; padding: 8px 10px; border: 1px solid #dce6f2; border-radius: 8px; background: #f8fafd; }}
details.cite summary {{ cursor: pointer; font-weight: 600; }}
.gap {{ color: #a15c00; }}
footer {{ margin-top: 24px; color: #6b7c91; font-size: 12px; }}
</style>
</head>
<body>
<main>
<h1>{_html_text(title)}</h1>
<p class="meta">生成时间：{_html_text(generated_at)} · 消息：{_html_text(data['message']['message_id'])} · 核验通过 {int(ver.get('passed') or 0)} 条 / 拦截 {int(ver.get('blocked') or 0)} 条</p>
<h2>核心结论</h2>
<table>{''.join(conclusion_rows)}</table>
<h2>版本适用范围表</h2>
<table>
<thead><tr><th>引用</th><th>文件</th><th>状态</th><th>位置</th><th>原文摘录</th></tr></thead>
<tbody>{''.join(cite_rows)}</tbody>
</table>
<h2>未决缺口</h2>
<ul class="gap">{gap_items}</ul>
<h2>原文引用与页码索引</h2>
{''.join(detail_items) or '<p>（无引用）</p>'}
<footer>本简报由拾源本地核心生成，所有内容均经确定性核验与 HTML 转义，无外部脚本或资源引用。</footer>
</main>
</body>
</html>
"""
    return html_doc


def export_artifact(
    conn,
    conversation_id: str,
    message_id: str,
    fmt: str,
) -> dict[str, Any]:
    fmt = str(fmt or "").strip().lower()
    if fmt not in ARTIFACT_FORMATS:
        raise PaError(400, "invalid_artifact_format", f"不支持的导出格式：{fmt}")
    data = _load_message(conn, conversation_id, message_id)
    generated_at = store.now_iso()
    base_name = f"shiyuan_{message_id}"
    result: dict[str, Any] = {
        "format": fmt,
        "generated_at": generated_at,
        "conversation_id": conversation_id,
        "message_id": message_id,
        "summary": {
            "citations": len(data["citations"]),
            "gaps": len(data["gaps"]),
            "verification": data.get("verification") or {},
        },
    }
    if fmt == "comparison_xlsx":
        raw = _build_comparison_xlsx(data, generated_at)
        result.update({
            "filename": f"{base_name}_comparison.xlsx",
            "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "encoding": "base64",
            "content_base64": base64.b64encode(raw).decode("ascii"),
        })
    elif fmt == "comparison_md":
        result.update({
            "filename": f"{base_name}_comparison.md",
            "media_type": "text/markdown; charset=utf-8",
            "encoding": "utf-8",
            "content_text": _build_comparison_md(data, generated_at),
        })
    elif fmt == "timeline_md":
        result.update({
            "filename": f"{base_name}_timeline.md",
            "media_type": "text/markdown; charset=utf-8",
            "encoding": "utf-8",
            "content_text": _build_timeline_md(data, generated_at),
        })
    else:
        result.update({
            "filename": f"{base_name}_brief.html",
            "media_type": "text/html; charset=utf-8",
            "encoding": "utf-8",
            "content_text": _build_brief_html(data, generated_at),
        })
    return result
