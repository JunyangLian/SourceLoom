"""Personal Agent 受控 tools-in-a-loop（M1.3）。

设计约束：
- 纯 Python，无新增第三方依赖；
- 最多 4 轮、默认只暴露 5 个精简只读工具；
- 采用通用 JSON-Action 协议，兼容任意 OpenAI-compatible / Ollama / Mock Provider；
- 工具越界、模型异常、JSON 非法、预算耗尽均优雅降级，绝不绕过 verification.py 与 local_only；
- 固定保留用户本轮硬约束，避免多轮工具输出造成 Context Rot。
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import intelligence, model_settings, privacy_gate, usage_ledger
from . import compare, conversation_retrieval as retrieval, evidence, grounding, memories, resume_model, table_calc, verification

MAX_TURNS = 4
MAX_EVIDENCE = 8
TOOL_NAMES = (
    "search_kb",
    "read_chunk_window",
    "compare_versions",
    "recall_memory",
    "verify_draft_claims",
)
TABLE_TOOL_NAMES = ("inspect_table", "aggregate_table")
_TABLE_EXTS = {"csv", "tsv", "xlsx", "xlsm"}
_TABLE_CONTEXT_RE = re.compile(r"(?i)(csv|xlsx|xlsm|表格|汇总|均值|平均|求和|同比|环比|合计|计算|统计)")
_TABLE_TOOL_GUIDE = (
    "\n\n表格计算工具（仅当问题涉及 CSV/XLSX 或计算/汇总/均值/同比时可用）：\n"
    "- {\"action_type\":\"tool\",\"tool\":\"inspect_table\",\"args\":{\"asset_id\":\"...\",\"sheet\":null,\"limit_rows\":20}}\n"
    "- {\"action_type\":\"tool\",\"tool\":\"aggregate_table\",\"args\":{\"asset_id\":\"...\",\"sheet\":null,"
    "\"op\":\"sum|avg|min|max|count|median|diff|ratio\",\"column\":\"列名\",\"group_by\":null,\"filters\":null}}\n"
    "计算结果必须原样引用返回的 value（或 value_rounded），禁止篡改数字。\n"
    "引用表格计算结果时：必须绑定对应表格证据的 E#，并把返回的 verified_quote 原样作为 supporting_quote；"
    "不要自行改写或编造计算结果。\n"
    "若表格列名或单元格原文未写明货币单位（如元/万元），回答中的数字不要擅自添加原文未出现的单位词"
    "（例如直接写“合计 200000、平均约 66666.67”，勿擅自加“元”）。\n"
)
_LOOP_ENV = "SHIYUAN_PA_AGENT_LOOP"

_TOOL_GUIDE = (
    "可用只读工具（仅允许以下 5 个，不允许调用外部或写操作）：\n"
    "1. search_kb{\"query\":\"短检索词\",\"source_id\":null,\"ext\":null,\"top_k\":6}\n"
    "2. read_chunk_window{\"chunk_id\":\"chunk_id\",\"before_chars\":400,\"after_chars\":400}\n"
    "3. compare_versions{\"asset_ids\":[\"asset_a\",\"asset_b\"],\"focus\":\"对比指标\"}\n"
    "4. recall_memory{\"query\":\"主题\",\"layer\":null,\"limit\":5}\n"
    "5. verify_draft_claims{\"claims\":[{\"claim_text\":\"\",\"kind\":\"fact|decision|inference|gap\","
    "\"source_ids\":[\"E1\"],\"memory_ids\":[],"
    "\"supporting_quote\":\"从对应 E# 原文逐字复制的连续片段（至少4字）\"}]}\n"
    "每轮只输出一个 JSON 动作：\n"
    "{\"action_type\":\"tool\",\"tool\":\"search_kb\",\"args\":{...}}\n"
    "或最终答复：\n"
    "{\"action_type\":\"final\",\"selected_ids\":[\"E1\"],\"used_memory_ids\":[],"
    "\"action\":\"事实与下一步\",\"inference\":\"可选逻辑推断\",\"basis\":\"依据说明\","
    "\"insufficient_evidence\":false,\"gaps\":[],\"claims\":[{\"claim_text\":\"\",\"kind\":\"fact\","
    "\"source_ids\":[\"E1\"],\"memory_ids\":[],"
    "\"supporting_quote\":\"从对应 E# 原文逐字复制的连续片段（至少4字）\"}]}\n"
    "硬规则：\n"
    "- action 简洁直接（不超过 360 字）并带行内引用如 [E1]；\n"
    "- 每条 fact 主张必须绑定 source_ids，且 supporting_quote 必须逐字来自所引 E# 原文；\n"
    "- 涉及两份不同文档（如正式规定与讨论稿）的数值或规则时，拆成两条独立 claim 分别绑定各自 E#，"
    "勿把 E2 的数字写进只绑 E1 的主张；\n"
    "- 讨论稿/未批准文件只能表述为“尚未批准/讨论稿/不能作为现行规定”，绝不表述为现行规定。\n"
    "严格规则：只能使用给定 E#/M# 编号；事实与推断分开；没有依据就说明缺口；"
    "不得输出磁盘路径、SQL、代码、工具名以外的写指令；中文回答，简洁直接。"
)

_PINNED_PATTERNS = (
    re.compile(r"[^。！？\n]*(?:只看|仅看|只查|仅查|只在|仅在|只从|仅从|限定在|限看)[^。！？\n]*"),
    re.compile(r"[^。！？\n]*(?:只查现行|仅查现行|只看现行|不要历史|不附历史|不要旧版|只给原文|只要原文|不要推断|不要扩展)[^。！？\n]*"),
    re.compile(r"[^。！？\n]*(?:第一批|第二批|第三批|第[一二三四五六七八九十]+轮|本轮|上一轮)[^。！？\n]*"),
    re.compile(r"[^。！？\n]*(?:按.{0,16}格式|用表格|输出为|整理成|分.{0,4}点)[^。！？\n]*"),
)


def loop_env_mode() -> str:
    value = (os.environ.get(_LOOP_ENV) or "auto").strip().lower()
    return value if value in {"auto", "on", "off"} else "auto"


def loop_active(req: Any) -> bool:
    """auto 模式下先保持旧链路，显式 direct/plan_first 或 env=on 时启用新回路。"""
    mode = loop_env_mode()
    if mode == "off":
        return False
    if mode == "on":
        return True
    return str(getattr(req, "execution_mode", "auto") or "auto") in {"direct", "plan_first"}


def make_budget() -> resume_model.ResumeBudget:
    return resume_model.ResumeBudget(
        total_s=60.0,
        cutoff_s=54.0,
        per_call_max_s=20.0,
        max_model_calls=MAX_TURNS + 2,
        max_retrieval_calls=8,
    )


def extract_pinned_constraints(message: str, *, scope_label: str = "",
                               task_constraints: list[str] | None = None) -> list[str]:
    """抽取并固定用户本轮显式范围、负向约束、批次/轮次与输出格式要求。"""
    items: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        clean = " ".join((raw or "").split()).strip("，,。.；;：: ")
        if not clean or len(clean) > 120:
            return
        key = clean.casefold()
        if key not in seen:
            seen.add(key)
            items.append(clean)

    if scope_label and scope_label != "全部知识库":
        _add(f"仅限知识库：{scope_label}")
    for text in [message, *(task_constraints or [])]:
        for pattern in _PINNED_PATTERNS:
            for match in pattern.finditer(str(text or "")):
                _add(match.group(0))
    if any(word in (message or "") for word in ("只查现行", "仅查现行", "只看现行", "不要历史")):
        _add("只采用现行有效依据，不把草案/讨论稿/历史决定表述为现行规则")
    return items[:8]


@dataclass
class LoopState:
    conn: Any
    message: str
    scope_label: str
    turn_source_id: str | None
    task_id: str | None
    auth: dict[str, Any]
    budget: resume_model.ResumeBudget
    evidence_pool: list[dict[str, Any]] = field(default_factory=list)
    recalled_memories: list[dict[str, Any]] = field(default_factory=list)
    pinned_constraints: list[str] = field(default_factory=list)
    allowed_chunks: set[str] = field(default_factory=set)
    chunk_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    excluded_sources: list[dict[str, Any]] = field(default_factory=list)
    active_skills: list[dict[str, Any]] = field(default_factory=list)
    repair_attempted: bool = False
    verification_summary: dict[str, Any] = field(default_factory=lambda: {
        "passed": 0, "blocked": 0, "issues": [], "repair_attempted": False,
    })

    def __post_init__(self) -> None:
        for item in self.evidence_pool:
            if item.get("ref", {}).get("chunk_id"):
                self.allowed_chunks.add(str(item["ref"]["chunk_id"]))
        self.evidence_pool = self._renumber(self.evidence_pool)

    @staticmethod
    def _renumber(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(items[:MAX_EVIDENCE], start=1):
            out.append({**item, "id": f"E{idx}", "n": idx})
        return out

    def _add_excluded(self, name: Any, reason: str, status: str = "blocked") -> None:
        """按名称+原因去重记录排除项（不包含磁盘路径或正文摘录）。"""
        clean_name = " ".join(str(name or "受限资料").split())[:120] or "受限资料"
        for item in self.excluded_sources:
            if item.get("name") == clean_name and item.get("reason") == reason:
                return
        self.excluded_sources.append({
            "name": clean_name,
            "reason": reason,
            "state": status,
        })

    def _record_step(self, *, kind: str, tool: str, status: str,
                     summary: str, elapsed_ms: int, hits: int = 0,
                     detail: dict[str, Any] | None = None) -> None:
        self.steps.append({
            "kind": kind,
            "tool": tool,
            "status": status,
            "summary": summary[:180],
            "hits": int(hits),
            "elapsed_ms": max(0, int(elapsed_ms)),
            **(detail or {}),
        })

    def _verification_windows(self) -> list[verification.EvidenceWindow]:
        windows: list[verification.EvidenceWindow] = []
        for item in self.evidence_pool:
            text = str(item.get("window_text") or item.get("snippet") or "")
            windows.append(verification.EvidenceWindow(
                n=str(item.get("id") or ""),
                text=text,
                name=str(item.get("name") or ""),
                source_id=item.get("source_id") or item.get("ref", {}).get("source_id"),
                page=item.get("page"),
                sheet=item.get("sheet"),
                doc_status=item.get("doc_status"),
            ))
        return windows

    def _grounding_pool(self) -> list[dict[str, Any]]:
        return [
            {**item, "snippet": str(item.get("window_text") or item.get("snippet") or "")}
            for item in self.evidence_pool
        ]

    def _json_evidence(self) -> list[dict[str, Any]]:
        rows = []
        for item in self.evidence_pool:
            loc = (f"第{item['page']}页" if item.get("page") else
                   f"工作表{item['sheet']}" if item.get("sheet") else "片段")
            rows.append({
                "id": item["id"],
                "chunk_id": item.get("ref", {}).get("chunk_id"),
                "asset_id": item.get("ref", {}).get("asset_id"),
                "name": item.get("name"),
                "loc": loc,
                "snippet": str(item.get("snippet") or "")[:280],
            })
        return rows

    def _memory_index(self) -> list[dict[str, Any]]:
        """渐进披露：只注入紧凑索引，完整正文由 recall_memory 按需拉取。"""
        return [
            {
                "id": m.get("id"),
                "memory_id": m.get("memory_id"),
                "category": m.get("category"),
                "memory_layer": m.get("memory_layer") or "project_memory",
                "title": m.get("title"),
                "scope": m.get("scope_label"),
                "index": memories.compact_memory_line(m),
            }
            for m in self.recalled_memories
        ]


def _parse_args(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        return None
    return raw


def _tool_search_kb(state: LoopState, args: dict[str, Any]) -> tuple[dict[str, Any], int, str]:
    query = " ".join(str(args.get("query") or "").split())[:120]
    if len(query) < 2:
        return {"error": "query_too_short"}, 0, "检索词过短"
    source_id = args.get("source_id")
    if state.turn_source_id and source_id and str(source_id) != state.turn_source_id:
        return {"error": "scope_escape_denied"}, 0, "拒绝越出当前会话限定范围"
    effective_source = state.turn_source_id or (str(source_id) if source_id else None)
    external = state.auth.get("provider") == intelligence.EXTERNAL
    if external and effective_source and privacy_gate.source_has_local_only_project(state.conn, effective_source):
        state._add_excluded("受限资料", "local_only_blocked")
        return {"error": "local_only_blocked"}, 0, "拒绝向云端外发仅本地资料"
    ext = str(args.get("ext") or "").strip().lower().lstrip(".")
    top_k = max(1, min(int(args.get("top_k") or 6), 8))
    anchors = resume_model.extract_anchor_profile([state.message, query])
    subject_tokens = retrieval._subject_tokens(query, extra_stop=set())  # noqa: SLF001
    saved_idents = {evidence.ref_identity(it["ref"]) for it in state.evidence_pool}
    items, _, missed = retrieval._retrieve_cross_library(  # noqa: SLF001
        state.conn,
        queries=[query],
        turn_source_id=effective_source,
        relevance_anchors=anchors,
        subject_tokens=subject_tokens,
        saved_identities=saved_idents,
        budget=state.budget,
        max_calls=1,
        related_terms=[],
    )
    if ext:
        items = [it for it in items if str(it.get("ext") or "").lower().lstrip(".") == ext]
    if external and items:
        asset_ids = [str(it.get("ref", {}).get("asset_id") or "") for it in items]
        blocked_assets = privacy_gate.local_only_asset_ids(state.conn, asset_ids)
        if blocked_assets:
            kept: list[dict[str, Any]] = []
            for it in items:
                if str(it.get("ref", {}).get("asset_id") or "") in blocked_assets:
                    state._add_excluded(it.get("name") or "受限资料", "local_only_blocked")
                    continue
                kept.append(it)
            items = kept
    added: list[dict[str, Any]] = []
    for it in items[:top_k]:
        if len(state.evidence_pool) >= MAX_EVIDENCE:
            # 池满时不静默替换旧证据，仍把新候选作为工具结果返回供模型判断
            added.append({**it, "id": None})
            continue
        new_id = len(state.evidence_pool) + 1
        entry = {**it, "id": f"E{new_id}", "n": new_id}
        state.evidence_pool.append(entry)
        state.allowed_chunks.add(str(entry.get("ref", {}).get("chunk_id") or ""))
        added.append(entry)
    payload = {
        "query": query,
        "hits": len(added),
        "missed": bool(missed and not added),
        "items": [
            {
                "id": it.get("id"),
                "chunk_id": it.get("ref", {}).get("chunk_id"),
                "asset_id": it.get("ref", {}).get("asset_id"),
                "name": it.get("name"),
                "ext": it.get("ext"),
                "page": it.get("page"),
                "sheet": it.get("sheet"),
                "snippet": str(it.get("snippet") or "")[:280],
            }
            for it in added
        ],
    }
    return payload, len(added), f"检索「{query}」命中 {len(added)} 条"


def _tool_read_chunk_window(state: LoopState, args: dict[str, Any]) -> tuple[dict[str, Any], int, str]:
    chunk_id = str(args.get("chunk_id") or "").strip()
    if not chunk_id or chunk_id not in state.allowed_chunks:
        return {"error": "chunk_not_authorized"}, 0, "拒绝读取未授权片段"
    if len(chunk_id) > 128:
        return {"error": "invalid_chunk_id"}, 0, "片段编号非法"
    before = max(0, min(int(args.get("before_chars") or 400), 1200))
    after = max(0, min(int(args.get("after_chars") or 400), 1200))
    row = state.conn.execute(
        "SELECT c.chunk_id, c.asset_id, c.version_id, c.text, c.page, c.sheet,"
        " v.is_current, v.asset_id AS v_asset"
        " FROM chunks c JOIN content_versions v ON v.version_id = c.version_id"
        " WHERE c.chunk_id = ?",
        (chunk_id,),
    ).fetchone()
    if row is None or not bool(row["is_current"]):
        return {"error": "chunk_unavailable"}, 0, "片段已变化或不可用"
    item = next((it for it in state.evidence_pool
                 if str(it.get("ref", {}).get("chunk_id")) == chunk_id), None)
    if item is None:
        return {"error": "chunk_not_in_pool"}, 0, "片段不在本轮证据池"
    ref = item.get("ref") or {}
    if state.turn_source_id and ref.get("source_id") != state.turn_source_id:
        return {"error": "scope_escape_denied"}, 0, "拒绝越权读取范围外片段"
    text = str(row["text"] or "")
    snippet = str(item.get("snippet") or "")
    pos = text.find(snippet)
    if pos < 0:
        pos = max(0, int(ref.get("start") or 0))
        anchor_len = len(snippet)
    else:
        anchor_len = len(snippet)
    start = max(0, pos - before)
    end = min(len(text), pos + anchor_len + after)
    window = text[start:end]
    item["window_text"] = window
    item["window_start"] = start
    item["window_end"] = end
    state.chunk_cache[chunk_id] = {"start": start, "end": end, "length": len(window)}
    payload = {
        "id": item.get("id"),
        "chunk_id": chunk_id,
        "name": item.get("name"),
        "start": start,
        "end": end,
        "truncated_before": start > 0,
        "truncated_after": end < len(text),
        "text": window,
    }
    return payload, 1, f"读取 {item.get('id')} 原文窗口 {len(window)} 字"


def _tool_compare_versions(state: LoopState, args: dict[str, Any]) -> tuple[dict[str, Any], int, str]:
    raw_ids = args.get("asset_ids")
    if not isinstance(raw_ids, list):
        return {"error": "asset_ids_required"}, 0, "需要提供两个资产编号"
    ids = [str(x) for x in raw_ids if str(x or "").strip()]
    if len(ids) < 2:
        return {"error": "need_two_assets"}, 0, "至少需要两个资产"
    focus = " ".join(str(args.get("focus") or "").split())[:80] or "关键数值与条款"
    pool_by_asset: dict[str, dict[str, Any]] = {}
    for it in state.evidence_pool:
        aid = str(it.get("ref", {}).get("asset_id") or "")
        if aid and aid not in pool_by_asset:
            pool_by_asset[aid] = it
    left = pool_by_asset.get(ids[0])
    right = pool_by_asset.get(ids[1])
    if left is None or right is None:
        return {"error": "asset_not_in_evidence_pool"}, 0, "资产不在本轮证据池"
    if state.turn_source_id and any(
        str(it.get("ref", {}).get("source_id")) != state.turn_source_id
        for it in (left, right)
    ):
        return {"error": "scope_escape_denied"}, 0, "拒绝越权对比范围外资产"
    try:
        result = compare.analyze_excerpts(
            {**left, "snippet": str(left.get("window_text") or left.get("snippet") or "")},
            {**right, "snippet": str(right.get("window_text") or right.get("snippet") or "")},
            focus=focus,
        )
    except Exception as exc:  # noqa: BLE001
        return {"error": f"compare_failed:{type(exc).__name__}"}, 0, "对照未完成"
    assessment = result.get("assessment") or {}
    payload = {
        "focus": focus,
        "left": {"id": left.get("id"), "name": left.get("name"), "asset_id": ids[0]},
        "right": {"id": right.get("id"), "name": right.get("name"), "asset_id": ids[1]},
        "status": assessment.get("status"),
        "reason_code": assessment.get("reason_code"),
        "summary": assessment.get("summary"),
        "observations": assessment.get("observations"),
        "uncertainties": assessment.get("uncertainties"),
        "next_action": assessment.get("next_action"),
    }
    return payload, 1, f"对照 {left.get('name')} 与 {right.get('name')}"


def _memory_touches_local_only(state: LoopState, mem: dict[str, Any]) -> bool:
    """判断记忆（含 pa_memory_sources 来源绑定）是否关联活跃 local_only 项目或资产。"""
    if bool(mem.get("local_only")):
        return True
    asset_ids: set[str] = set()
    source_ids: set[str] = set()

    def _collect(obj: Any) -> None:
        if not isinstance(obj, dict):
            return
        if obj.get("asset_id"):
            asset_ids.add(str(obj["asset_id"]))
        if obj.get("source_id"):
            source_ids.add(str(obj["source_id"]))
        ref = obj.get("ref")
        if isinstance(ref, dict):
            if ref.get("asset_id"):
                asset_ids.add(str(ref["asset_id"]))
            if ref.get("source_id"):
                source_ids.add(str(ref["source_id"]))

    for src in mem.get("sources") or []:
        _collect(src)
    mid = str(mem.get("memory_id") or "")
    if mid:
        try:
            rows = state.conn.execute(
                "SELECT asset_id, source_id, ref_json, local_only FROM pa_memory_sources WHERE memory_id = ?",
                (mid,),
            ).fetchall()
        except Exception:  # noqa: BLE001
            rows = []
        for row in rows:
            if bool(row["local_only"]):
                return True
            if row["asset_id"]:
                asset_ids.add(str(row["asset_id"]))
            if row["source_id"]:
                source_ids.add(str(row["source_id"]))
            try:
                ref = json.loads(row["ref_json"]) if row["ref_json"] else {}
            except (TypeError, ValueError):
                ref = {}
            _collect(ref if isinstance(ref, dict) else {})
    if asset_ids and privacy_gate.local_only_asset_ids(state.conn, asset_ids):
        return True
    return any(privacy_gate.source_has_local_only_project(state.conn, sid) for sid in source_ids)


def _tool_recall_memory(state: LoopState, args: dict[str, Any]) -> tuple[dict[str, Any], int, str]:
    query = " ".join(str(args.get("query") or state.message).split())[:160]
    layer = str(args.get("layer") or "").strip() or None
    limit = max(1, min(int(args.get("limit") or 5), 5))
    try:
        res = memories.recall_memories(
            state.conn,
            query=query,
            task_id=state.task_id,
            max_items=limit,
            max_chars=1200,
            source_id=state.turn_source_id,
        )
    except Exception as exc:  # noqa: BLE001
        return {"error": f"memory_unavailable:{type(exc).__name__}"}, 0, "记忆召回暂不可用"
    items = res.get("items") or []
    if layer:
        items = [m for m in items if str(m.get("memory_layer") or "project_memory") == layer]
    external = state.auth.get("provider") == intelligence.EXTERNAL
    if external and items:
        kept_items: list[dict[str, Any]] = []
        for mem in items:
            if _memory_touches_local_only(state, mem):
                state._add_excluded(mem.get("title") or "受限记忆", "local_only_blocked")
                continue
            kept_items.append(mem)
        items = kept_items
    existing_ids = {str(m.get("memory_id")) for m in state.recalled_memories}
    added: list[dict[str, Any]] = []
    for mem in items:
        if str(mem.get("memory_id")) in existing_ids:
            added.append(mem)
            continue
        if len(state.recalled_memories) >= 5:
            continue
        new_code = f"M{len(state.recalled_memories) + 1}"
        entry = {**mem, "id": new_code}
        state.recalled_memories.append(entry)
        existing_ids.add(str(mem.get("memory_id")))
        added.append(entry)
    return {
        "query": query,
        "items": [
            {
                "id": m.get("id"), "title": m.get("title"), "category": m.get("category"),
                "scope": m.get("scope_label"), "content": str(m.get("content") or "")[:400],
                "user_confirmed": bool(m.get("user_confirmed")),
            }
            for m in added[:limit]
        ],
    }, len(added), f"召回记忆 {len(added)} 条"


def _tool_verify_claims(state: LoopState, args: dict[str, Any]) -> tuple[dict[str, Any], int, str]:
    parsed, err = verification.parse_structured_claims(args.get("claims"))
    if err is not None or parsed is None:
        return {"error": "invalid_claims", "detail": err or "claims 格式非法"}, 0, "声明格式非法"
    res = verification.verify_structured_claims(
        parsed, state._verification_windows(), state.recalled_memories)
    issues = [
        {"kind": i.kind, "detail": i.detail, "clause": i.clause[:120]}
        for i in res["issues"]
    ]
    if issues:
        state.verification_summary["blocked"] = max(
            state.verification_summary.get("blocked", 0), len(issues))
        state.verification_summary["issues"] = issues[:8]
    else:
        state.verification_summary["passed"] = max(
            state.verification_summary.get("passed", 0), len(res["accepted"]))
    return {
        "passed": len(res["accepted"]),
        "rejected": len(res["rejected"]),
        "issues": issues,
        "accepted_claim_texts": [c.claim_text for c in res["accepted"]],
    }, len(res["accepted"]), f"核验通过 {len(res['accepted'])} 条，拦截 {len(res['rejected'])} 条"


def _tool_inspect_table(state: LoopState, args: dict[str, Any]) -> tuple[dict[str, Any], int, str]:
    asset_id = str(args.get("asset_id") or "").strip()
    allowed_assets = {str(it.get("ref", {}).get("asset_id")) for it in state.evidence_pool}
    if not asset_id or asset_id not in allowed_assets:
        return {"error": "asset_not_authorized"}, 0, "拒绝读取本轮证据池外的表格"
    try:
        res = table_calc.inspect_table(
            state.conn, asset_id, sheet=args.get("sheet"),
            limit_rows=int(args.get("limit_rows") or 20),
        )
    except Exception as exc:  # noqa: BLE001
        return {"error": f"inspect_failed:{type(exc).__name__}"}, 0, "表格检查未完成"
    return res, 1, f"检查表格《{res.get('doc_name')}》共 {res.get('total_rows')} 行"


def _tool_aggregate_table(state: LoopState, args: dict[str, Any]) -> tuple[dict[str, Any], int, str]:
    asset_id = str(args.get("asset_id") or "").strip()
    allowed_assets = {str(it.get("ref", {}).get("asset_id")) for it in state.evidence_pool}
    if not asset_id or asset_id not in allowed_assets:
        return {"error": "asset_not_authorized"}, 0, "拒绝计算本轮证据池外的表格"
    try:
        res = table_calc.aggregate_table(
            state.conn, asset_id, sheet=args.get("sheet"),
            op=str(args.get("op") or "sum"), column=str(args.get("column") or ""),
            group_by=args.get("group_by"), filters=args.get("filters"),
        )
    except Exception as exc:  # noqa: BLE001
        return {"error": f"aggregate_failed:{type(exc).__name__}"}, 0, "表格计算未完成"
    # 仅将本地确定性计算结果登记为可核验窗口，不改变原始 snippet/原文片段
    if res.get("groups"):
        parts = []
        for group in res.get("groups") or []:
            value = group.get("value")
            rounded = group.get("value_rounded")
            label = f"{group.get('key')}: {value}"
            if rounded and rounded != value:
                label += f"（约 {rounded}）"
            parts.append(label)
        calc_line = (
            f"[已核验表格计算] {res.get('expression')} => {'；'.join(parts)}"
            f"（行 {res.get('row_range')}，hash={res.get('expression_hash')}）"
        )
    else:
        value = res.get("value")
        rounded = res.get("value_rounded")
        approx = f"（约 {rounded}）" if rounded and rounded != value else ""
        calc_line = (
            f"[已核验表格计算] {res.get('expression')} = {value}{approx}"
            f"（行 {res.get('row_range')}，hash={res.get('expression_hash')}）"
        )
    target_item = next(
        (
            item for item in state.evidence_pool
            if str(item.get("ref", {}).get("asset_id") or "") == asset_id
        ),
        None,
    )
    if target_item is not None:
        previous = str(target_item.get("window_text") or target_item.get("snippet") or "")
        if calc_line not in previous:
            target_item["window_text"] = (
                f"{previous}\n{calc_line}" if previous else calc_line
            )
        res["verified_quote"] = calc_line
        res["evidence_id"] = target_item.get("id")
    return res, 1, f"计算 {res.get('expression')} = {res.get('value')}"


_TOOLS: dict[str, Callable[[LoopState, dict[str, Any]], tuple[dict[str, Any], int, str]]] = {
    "search_kb": _tool_search_kb,
    "read_chunk_window": _tool_read_chunk_window,
    "compare_versions": _tool_compare_versions,
    "recall_memory": _tool_recall_memory,
    "verify_draft_claims": _tool_verify_claims,
    "inspect_table": _tool_inspect_table,
    "aggregate_table": _tool_aggregate_table,
}


def _validate_final(state: LoopState, data: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None, list[verification.VerificationIssue]]:
    valid_ids = {str(it.get("id")) for it in state.evidence_pool}
    mem_by_code = {str(m.get("id")): m for m in state.recalled_memories}
    raw_sel = data.get("selected_ids") or []
    if not isinstance(raw_sel, list):
        return None, "selected_ids_format", []
    selected_ids: list[str] = []
    for sid in raw_sel:
        clean = str(sid or "").strip()
        if clean not in valid_ids:
            return None, "invalid_citation_id", []
        if clean not in selected_ids:
            selected_ids.append(clean)
    raw_used = data.get("used_memory_ids") or []
    if not isinstance(raw_used, list):
        return None, "used_memory_ids_format", []
    used_memory_ids: list[str] = []
    for mid in raw_used:
        clean = str(mid or "").strip()
        if clean not in mem_by_code:
            return None, "invalid_memory_id", []
        if clean not in used_memory_ids:
            used_memory_ids.append(clean)

    action = " ".join(re.sub(r"[\r\n\t]+", " ", str(data.get("action") or "")).split())
    inference = " ".join(re.sub(r"[\r\n\t]+", " ", str(data.get("inference") or "")).split())
    basis = " ".join(re.sub(r"[\r\n\t]+", " ", str(data.get("basis") or "")).split())
    if len(action) < 4 or len(action) > 360:
        return None, "action_length", []
    if not resume_model._is_safe_text(action):  # noqa: SLF001
        return None, "unsafe_model_output", []
    if inference and not resume_model._is_safe_text(inference):  # noqa: SLF001
        return None, "unsafe_model_output", []
    if basis and not resume_model._is_safe_text(basis):  # noqa: SLF001
        return None, "unsafe_model_output", []

    gaps: list[str] = []
    raw_gaps = data.get("gaps")
    if isinstance(raw_gaps, list):
        for g in raw_gaps[:4]:
            clean_g = " ".join(str(g or "").split())[:120]
            if clean_g and resume_model._is_safe_text(clean_g):  # noqa: SLF001
                gaps.append(clean_g)

    claims_raw = data.get("claims")
    if claims_raw is None:
        if bool(data.get("insufficient_evidence")) and not selected_ids:
            claims_raw = []
        else:
            return None, "missing_claims", []
    parsed, parse_err = verification.parse_structured_claims(claims_raw)
    if parse_err is not None or parsed is None:
        return None, "invalid_claims", []
    vres = verification.verify_structured_claims(
        parsed, state._verification_windows(), state.recalled_memories)
    rejected_non_gap = [r for r in vres["rejected"] if r["claim"].kind != "gap"]
    if rejected_non_gap:
        issues = list(vres["issues"])
        state.verification_summary["blocked"] += len(rejected_non_gap)
        state.verification_summary["issues"] = [
            {"kind": i.kind, "detail": i.detail, "clause": i.clause[:120]}
            for i in issues[:8]
        ]
        return None, "verification_failed", issues
    # 只采用核验通过的主张；任何被拦截的主张内容不得回灌到答案或记忆采用列表
    accepted = list(vres["accepted"])
    for sid in vres["selected_ids"]:
        if sid not in selected_ids and sid in valid_ids:
            selected_ids.append(sid)
    for mid in vres["used_memory_ids"]:
        if mid not in used_memory_ids and mid in mem_by_code:
            used_memory_ids.append(mid)
    for cl in accepted:
        if cl.kind == "gap" and cl.claim_text not in gaps and len(gaps) < 6:
            gaps.append(cl.claim_text[:120])
    if not action:
        action = " ".join(c.claim_text for c in accepted if c.kind in {"fact", "decision"})[:360]
    if not inference:
        inference = " ".join(c.claim_text for c in accepted if c.kind == "inference")[:360]
    if len(action) < 4:
        return None, "empty_action", []
    if not selected_ids and not used_memory_ids and not bool(data.get("insufficient_evidence")):
        return None, "unsupported_final", []

    state.verification_summary["passed"] = len(accepted)
    state.verification_summary["blocked"] = len(rejected_non_gap)
    state.verification_summary["issues"] = [
        {"kind": i.kind, "detail": i.detail, "clause": i.clause[:120]}
        for i in vres["issues"][:8]
    ]
    result = {
        "selected_ids": selected_ids,
        "used_memory_ids": used_memory_ids,
        "action": action,
        "inference": inference,
        "basis": basis,
        "insufficient_evidence": bool(data.get("insufficient_evidence")),
        "gaps": gaps,
        "verified_claims": [c.to_dict() for c in accepted],
    }
    return result, None, list(vres["issues"])


def run(
    conn,
    *,
    auth: dict[str, Any],
    budget: resume_model.ResumeBudget,
    message: str,
    scope_label: str,
    turn_source_id: str | None,
    task_id: str | None,
    evidence_pool: list[dict[str, Any]],
    recalled_memories: list[dict[str, Any]] | None = None,
    task_constraints: list[str] | None = None,
    excluded_sources: list[dict[str, Any]] | None = None,
    max_turns: int = MAX_TURNS,
) -> dict[str, Any]:
    """运行有界只读工具循环；失败时返回 ok=False 供调用方回退本地确定性交付。"""
    state = LoopState(
        conn=conn,
        message=message,
        scope_label=scope_label,
        turn_source_id=turn_source_id,
        task_id=task_id,
        auth=auth,
        budget=budget,
        evidence_pool=list(evidence_pool or []),
        recalled_memories=list(recalled_memories or []),
        pinned_constraints=extract_pinned_constraints(
            message, scope_label=scope_label, task_constraints=task_constraints),
        excluded_sources=list(excluded_sources or []),
    )
    # M3：按需懒加载最多 2 个启用中的 Skill（显式 /slug 或关键词匹配），绝不拼接全部 Skill
    try:
        from . import skills as skills_mod
        state.active_skills = skills_mod.activate_skills(
            conn, message, max_active=2, task_id=task_id)
    except Exception:  # noqa: BLE001 - Skill 激活失败不影响主流程
        state.active_skills = []
    for sk in state.active_skills:
        state._record_step(
            kind="skill", tool="skill", status="ok",
            summary=f"激活技能：{sk.get('name')}（{sk.get('activation_reason') or 'matched'}）",
            elapsed_ms=0,
        )

    table_mode = bool(_TABLE_CONTEXT_RE.search(str(message or ""))) or any(
        str(it.get("ext") or "").lower().lstrip(".") in _TABLE_EXTS
        for it in state.evidence_pool
    )
    initial_evidence_empty = len(state.evidence_pool) == 0
    allowed_tool_names = set(_TOOLS) if table_mode else set(TOOL_NAMES)
    system_guide = _TOOL_GUIDE + (_TABLE_TOOL_GUIDE if table_mode else "")

    for turn in range(max(1, min(int(max_turns), MAX_TURNS))):
        if not budget.can_call_model():
            state._record_step(kind="loop", tool="", status="fallback",
                               summary="模型预算耗尽，回退本地交付", elapsed_ms=0)
            return {
                "ok": False, "reason": "budget_exhausted", "steps": state.steps,
                "verification": state.verification_summary, "excluded_sources": state.excluded_sources,
            }
        context_block = {
            "turn": turn + 1,
            "initial_evidence_empty": initial_evidence_empty,
            "hint": (
                "初始证据池为空：请先调用 search_kb 换关键词检索，或调用 recall_memory 查证；"
                "若仍无依据请如实声明 insufficient_evidence=true"
                if initial_evidence_empty and not state.evidence_pool else None
            ),
            "evidence": state._json_evidence(),
            "memories": state._memory_index(),
            "active_skills": [
                {"name": sk.get("name"), "slug": sk.get("slug"), "allowed_tools": sk.get("allowed_tools")}
                for sk in state.active_skills
            ],
            "recent_tool_results": state.transcript[-4:],
        }
        skill_block = "\n\n".join(
            f"[Skill:{sk.get('name')}] {sk.get('prompt_template')}"
            for sk in state.active_skills
        ) or "无激活技能"
        data, err_code, _err_reason = resume_model._invoke_json_model(  # noqa: SLF001
            conn,
            auth=auth,
            budget=budget,
            system_prompt=system_guide,
            untrusted_blocks=[
                ("pinned_constraints", "\n".join(state.pinned_constraints) or "无额外固定约束"),
                ("active_skills", skill_block),
                ("loop_context", json.dumps(context_block, ensure_ascii=False)),
            ],
            max_tokens=max(2400, min(int((auth.get("settings") or {}).get("max_tokens") or 2400), 4000)),
        )
        if data is None:
            state._record_step(kind="loop", tool="", status="fallback",
                               summary=f"模型调用/解析失败（{err_code}）", elapsed_ms=0)
            return {
                "ok": False, "reason": err_code or "model_error", "steps": state.steps,
                "verification": state.verification_summary, "excluded_sources": state.excluded_sources,
            }

        action_type = str(data.get("action_type") or "").strip().lower()
        if action_type == "tool":
            tool = str(data.get("tool") or "").strip()
            args = _parse_args(data.get("args"))
            if tool not in allowed_tool_names or args is None:
                state._record_step(kind="tool", tool=tool or "unknown", status="blocked",
                                   summary="工具不在白名单或参数格式非法", elapsed_ms=0)
                return {
                    "ok": False, "reason": "tool_not_allowed", "steps": state.steps,
                    "verification": state.verification_summary, "excluded_sources": state.excluded_sources,
                }
            started = time.perf_counter()
            try:
                payload, hits, summary = _TOOLS[tool](state, args)
            except Exception as exc:  # noqa: BLE001
                payload, hits, summary = {"error": f"tool_failed:{type(exc).__name__}"}, 0, "工具执行失败"
            elapsed = round((time.perf_counter() - started) * 1000)
            tool_status = "blocked" if isinstance(payload, dict) and payload.get("error") else "ok"
            step_detail: dict[str, Any] = {}
            if isinstance(payload, dict):
                if payload.get("query"):
                    step_detail["query"] = str(payload["query"])[:120]
                if payload.get("name"):
                    step_detail["docs"] = [str(payload["name"])]
                elif isinstance(payload.get("items"), list):
                    docs = [
                        str(it.get("name")) for it in payload["items"]
                        if isinstance(it, dict) and it.get("name")
                    ]
                    if docs:
                        step_detail["docs"] = docs[:8]
            state._record_step(kind="tool", tool=tool, status=tool_status,
                               summary=summary, elapsed_ms=elapsed, hits=hits,
                               detail=step_detail)
            state.transcript.append({
                "turn": turn + 1,
                "tool": tool,
                "args": {k: (v[:120] if isinstance(v, str) else v) for k, v in args.items()
                         if k in {"query", "chunk_id", "asset_ids", "focus", "layer", "limit", "source_id", "ext",
                                  "asset_id", "sheet", "op", "column", "group_by", "filters", "limit_rows"}},
                "result": payload,
            })
            continue

        if action_type == "final":
            verdict, reason, issues = _validate_final(state, data)
            if verdict is not None:
                # 复用既有 grounding 做最终一致性复核
                grounded = grounding.verify_claims(
                    action=verdict["action"],
                    inference=verdict["inference"],
                    basis=verdict["basis"] or "依据本轮编号证据",
                    gaps=verdict["gaps"],
                    selected_ids=verdict["selected_ids"],
                    used_memory_ids=verdict["used_memory_ids"],
                    evidence_pool=state._grounding_pool(),
                    recalled_memories=state.recalled_memories,
                    message=message,
                    task_summary="",
                    insufficient_evidence=verdict["insufficient_evidence"],
                )
                if grounded.get("fallback_reason"):
                    grounding_issues = [
                        {
                            "field": str(item.get("field") or ""),
                            "kind": str(item.get("kind") or "grounding"),
                            "detail": str(item.get("detail") or "")[:160],
                        }
                        for item in (grounded.get("issues") or [])[:6]
                        if isinstance(item, dict)
                    ]
                    if grounding_issues:
                        state.verification_summary["issues"] = grounding_issues
                        state.verification_summary["blocked"] = max(
                            int(state.verification_summary.get("blocked") or 0), 1)
                    if not state.repair_attempted and turn + 1 < max_turns:
                        state.repair_attempted = True
                        state.verification_summary["repair_attempted"] = True
                        issue_kinds = {str(item.get("kind") or "") for item in grounding_issues}
                        targeted_hints: list[str] = []
                        if "number_or_unit" in issue_kinds:
                            targeted_hints.append(
                                "检测到 number_or_unit：请去掉原文未出现的单位词（如“元”），"
                                "或核对数字是否与 verified_quote/原文逐字一致"
                            )
                        if "unsupported_claim" in issue_kinds:
                            targeted_hints.append(
                                "检测到 unsupported_claim：请用已通过核验的 claims 原句组织 action，"
                                "确保每句严格绑定对应 E#"
                            )
                        issue_detail = json.dumps(grounding_issues, ensure_ascii=False)
                        fix_instruction = (
                            f"上一轮最终答复未通过本地核验（{grounded['fallback_reason']}）。"
                            "请只输出修正后的最终 JSON：action 控制在 360 字内并带行内 [E#]；"
                            "每条 fact 绑定正确 source_ids，supporting_quote 必须逐字复制自所引 E# 原文的连续片段（至少4字）；"
                            "涉及两份不同文档（如正式规定与讨论稿）的数值或规则时，拆成两条独立 claim 分别绑定各自 E#；"
                            "讨论稿/未批准文件只能表述为尚未批准/讨论稿/不能作为现行规定；"
                            "没有依据时如实声明 insufficient_evidence=true 与 gaps。"
                            + (" " + "；".join(targeted_hints) + "。" if targeted_hints else "")
                            + " 具体问题：" + issue_detail
                        )
                        state.transcript.append({
                            "turn": turn + 1,
                            "verification_error": grounded["fallback_reason"],
                            "issues": grounding_issues,
                            "fix_instruction": fix_instruction,
                        })
                        continue
                    state._record_step(kind="verification", tool="grounding", status="blocked",
                                       summary=f"核验未通过：{grounded['fallback_reason']}", elapsed_ms=0)
                    return {
                        "ok": False, "reason": grounded["fallback_reason"], "steps": state.steps,
                        "verification": state.verification_summary, "excluded_sources": state.excluded_sources,
                    }
                verdict["action"] = grounded["action"]
                verdict["inference"] = grounded["inference"]
                verdict["basis"] = grounded["basis"]
                verdict["gaps"] = list(grounded.get("gaps") or verdict["gaps"])
                verdict["used_memory_ids"] = list(grounded.get("used_memory_ids") or verdict["used_memory_ids"])
                state._record_step(kind="verification", tool="verification", status="passed",
                                   summary=f"核验通过 {state.verification_summary.get('passed', 0)} 条", elapsed_ms=0)
                used_codes = set(verdict.get("used_memory_ids") or [])
                for mem in state.recalled_memories:
                    code = str(mem.get("id") or "")
                    if not code:
                        continue
                    state._record_step(
                        kind="memory", tool="recall_memory", status="ok",
                        summary=str(mem.get("title") or mem.get("content") or "个人记忆")[:80],
                        elapsed_ms=0, hits=1,
                        detail={
                            "memory_code": code,
                            "memory_state": "used" if code in used_codes else "recalled",
                        },
                    )
                return {
                    "ok": True,
                    "final": verdict,
                    "steps": state.steps,
                    "excluded_sources": state.excluded_sources,
                    "verification": state.verification_summary,
                    "evidence_pool": state.evidence_pool,
                    "recalled_memories": state.recalled_memories,
                    "usage_summary": budget.usage_summary(),
                }

            # 结构/引用/核验失败：允许当轮自修一次，把精确失败原因与可执行修正指令回传模型
            repairable_reasons = {
                "verification_failed", "action_length", "invalid_claims",
                "missing_claims", "invalid_citation_id",
            }
            if reason in repairable_reasons and not state.repair_attempted and turn + 1 < max_turns:
                state.repair_attempted = True
                state.verification_summary["repair_attempted"] = True
                issue_rows = [
                    {"kind": i.kind, "detail": i.detail, "clause": i.clause[:100]}
                    for i in (issues or [])[:6]
                ]
                if not issue_rows:
                    issue_rows = [{
                        "kind": reason or "verification_failed",
                        "detail": "最终 JSON 未通过结构、引用或核验校验",
                    }]
                fix_instruction = (
                    f"上一轮最终 JSON 未通过校验（{reason}）。请只输出修正后的最终 JSON："
                    "action 4-360 字且带行内 [E#]；每条 fact 绑定正确 source_ids，"
                    "supporting_quote 必须逐字复制自所引 E# 原文的连续片段（至少4字）；"
                    "涉及两份不同文档（如正式规定与讨论稿）的数值或规则时，拆成两条独立 claim 分别绑定各自 E#；"
                    "讨论稿/未批准文件只能表述为尚未批准/讨论稿/不能作为现行规定；"
                    "没有依据时如实声明 insufficient_evidence=true 与 gaps。"
                )
                state.transcript.append({
                    "turn": turn + 1,
                    "verification_failed": True,
                    "reason": reason,
                    "issues": issue_rows,
                    "fix_instruction": fix_instruction,
                })
                continue
            state._record_step(kind="verification", tool="verification", status="blocked",
                               summary=f"最终答复未通过核验（{reason}）", elapsed_ms=0)
            return {
                "ok": False, "reason": reason or "verification_failed", "steps": state.steps,
                "verification": state.verification_summary, "excluded_sources": state.excluded_sources,
            }

        state._record_step(kind="loop", tool="", status="blocked",
                           summary=f"未知动作类型：{action_type or '(empty)'}", elapsed_ms=0)
        return {
            "ok": False, "reason": "invalid_action_type", "steps": state.steps,
            "verification": state.verification_summary, "excluded_sources": state.excluded_sources,
        }

    return {
        "ok": False, "reason": "max_turns_reached", "steps": state.steps,
        "verification": state.verification_summary, "excluded_sources": state.excluded_sources,
    }


def build_plan_preview(
    conn,
    *,
    message: str,
    scope_label: str,
    turn_source_id: str | None,
    request_id: str,
) -> dict[str, Any]:
    """生成待确认计划预览（只读，不发起模型请求）。"""
    with evidence.readonly_snapshot(conn):
        auth = resume_model.authorize_resume_model(
            conn, source_id=turn_source_id, asset_ids=[], tier="main")
    uses_cloud = bool(auth.get("allowed") and auth.get("provider") == intelligence.EXTERNAL)
    expected_calls = 2 if auth.get("allowed") else 0
    return {
        "plan_id": f"plan_{request_id}",
        "request_id": request_id,
        "message": message,
        "scope_label": scope_label,
        "steps": [
            f"在“{scope_label}”范围内检索与问题直接相关的现行有效原文",
            "按需读取更完整的原文窗口，核对条款前提与批次/版本范围",
            "对关键数值、单位与文档状态执行确定性核验",
            "基于编号证据给出结论、依据与缺口",
        ],
        "pinned_constraints": extract_pinned_constraints(message, scope_label=scope_label),
        "expected_model_calls": expected_calls,
        "uses_cloud": uses_cloud,
        "status": "awaiting_confirmation",
    }
