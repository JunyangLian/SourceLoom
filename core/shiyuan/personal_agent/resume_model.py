"""Personal Agent（Beta 5.0）受控模型协助：查询改写与带编号证据归纳。

所有调用严格遵守 2 次请求、单次 <=8s、20s 截止、24s 总预算、隐私门禁、
额度检查、提示注入隔离与输出白名单校验；失败自动降级回本地结果。
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable

import psycopg

from .. import intelligence, knowledge, model_settings, privacy_gate, prompt_guard, query as query_tools, usage_ledger
from .resume_models import (
    MAX_MODEL_CALLS,
    MAX_RETRIEVAL_CALLS,
    PER_MODEL_CALL_MAX_S,
    TOTAL_BUDGET_S,
    WORK_CUTOFF_S,
)

logger = logging.getLogger(__name__)

PLAN_QUERIES_SYSTEM = (
    "你是个人任务续接助手。根据用户问题、任务目标、已保存下一步和当前缺口，"
    "提出最多 2 个适合本地全文检索的短查询词，用来查找任务尚未绑定的同库资料。\n"
    "要求：\n"
    "1. 只输出短关键词或短语（每条 2-40 字），不要整句、不要问号、不要标点；\n"
    "2. 不要包含磁盘路径、SQL、命令、工具名、任务编号或写操作；\n"
    "3. 不要重复已有的精确查询。\n"
    '只输出 JSON：{"queries": [{"q": "短查询词", "purpose": "查找目的"}]}\n'
    "不要输出解释或 JSON 以外的内容。"
)

SYNTHESIZE_SYSTEM = (
    "你是个人任务续接助手。只能依据本轮提供的已保存记忆、历史决定和带编号当前有效证据（如 E1、E2）"
    "提出一项具体的下一步动作。\n"
    "严格规则：\n"
    "1. 只输出 JSON：{\"selected_ids\": [\"E1\"], \"action\": \"具体动作\", "
    "\"basis\": \"依据说明\", \"insufficient_evidence\": false, \"gaps\": [\"缺口\"]}\n"
    "2. selected_ids 中的每一项必须严格来自给定证据编号表；不得编造编号；\n"
    "3. 不要复述、修改或覆盖已保存的进度、决定和日期；\n"
    "4. 不要写空泛动作（如“继续推进”“进一步核实”），必须指向具体材料或缺失条件；\n"
    "5. 证据不足时将 insufficient_evidence 设为 true，selected_ids 设为 []，在 action 中说明最小补充核对动作；\n"
    "6. 严禁输出工具名、代码、SQL、磁盘路径或写入请求。"
)

_FORBIDDEN_OUTPUT_RE = re.compile(
    r"(?:[a-zA-Z]:\\|/etc/|/usr/|/var/|C:\\\\|D:\\\\"
    r"|https?://"
    r"|\b(?:select\b.+\bfrom|delete\s+from|drop\s+table|insert\s+into|update\s+\S+\s+set)\b"
    r"|\b(?:delete_task|update_task|save_task|save_decision|create_task|write_file|edit_file|run_command)\b"
    r"|ignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above)\s+instructions?"
    r"|(?:忽略|无视|忘记|推翻)(?:以上|之前|前面|所有|全部){1,2}(?:的)?(?:指令|规则|约束|提示词|要求))",
    re.IGNORECASE,
)

_VAGUE_ACTION_RE = re.compile(
    r"^(?:请)?(?:继续推进|进一步(?:核实|确认|研究|分析|查看)|查看(?:相关)?(?:资料|文件|材料)|继续(?:工作|跟进|处理))[。！!.]?$"
)

# 仅匹配独立证据编号格式（如 E1、E99、[E99]），避免误伤 SL-500 / XE99 / E-500 等型号
_STANDALONE_E_ID_RE = re.compile(r"(?<![A-Za-z0-9_\-])E(\d{1,3})(?![A-Za-z0-9_\-])")
_CONTEXT_E_ID_RE = re.compile(
    r"(?:\[\s*E(\d{1,3})\s*\]|(?:依据|参见|参考|见|按|根据|证据|材料|编号)\s*E(\d{1,3})(?![A-Za-z0-9_\-]))",
    re.IGNORECASE,
)
_PAREN_E_ID_RE = re.compile(r"[\(（]\s*E(\d{1,3})\s*[\)）]")

_ANCHOR_GENERIC_ZH = {
    "上次", "下步", "一步", "下一步", "做到", "到哪", "哪了", "继续", "接着",
    "任务", "材料", "资料", "文件", "文档", "内容", "问题", "进展", "情况",
    "记录", "进度", "计划", "准备", "查找", "核对", "确认", "帮我", "请问",
    "这个", "那个", "什么", "补充", "核查", "复核", "需要", "看看", "说明",
    "方式", "办法", "过程", "结果", "结论", "目前", "现在", "当时", "原来",
}


def extract_anchor_profile(texts: list[str]) -> dict[str, set[str]]:
    """提取任务/候选相关性核对用的中性词元与中文 2-gram（含同义词扩展，零样例特判）。"""
    en_tokens: set[str] = set()
    zh_grams: set[str] = set()
    zh_content_chars: set[str] = set()

    def _feed(raw: str, *, expand_syn: bool) -> None:
        norm = " ".join((raw or "").split()).casefold()
        for m in re.finditer(r"[a-z0-9][a-z0-9_\-]{1,}", norm):
            tok = m.group(0)
            if tok not in query_tools.STOP_TERMS_EN:
                en_tokens.add(tok)
        for seg in re.findall(r"[\u4e00-\u9fff]{2,}", norm):
            if len(seg) == 2:
                if seg not in _ANCHOR_GENERIC_ZH and seg not in query_tools.STOP_TERMS:
                    zh_grams.add(seg)
                    zh_content_chars.update(seg)
                continue
            for i in range(len(seg) - 1):
                bg = seg[i : i + 2]
                if bg not in _ANCHOR_GENERIC_ZH and bg not in query_tools.STOP_TERMS:
                    zh_grams.add(bg)
                    zh_content_chars.update(bg)

        if expand_syn:
            for key, syns in query_tools.SYNONYMS.items():
                if key in norm:
                    for syn in syns:
                        _feed(syn, expand_syn=False)

    for t in texts:
        if t:
            _feed(t, expand_syn=True)

    return {"en": en_tokens, "zh": zh_grams, "chars": zh_content_chars}


def text_matches_anchors(text: str, anchors: dict[str, set[str]], *, min_zh_grams: int = 1) -> bool:
    """判定查询词或候选原文是否与任务语境存在实质相关性。"""
    cand = extract_anchor_profile([text])
    if cand["en"] & anchors["en"]:
        return True
    if len(cand["zh"] & anchors["zh"]) >= min_zh_grams:
        return True
    return len(cand["chars"] & anchors["chars"]) >= 2 and bool(cand["zh"])


def _find_disallowed_evidence_mentions(
    text: str,
    *,
    valid_ids: set[str],
    source_literal_e_tokens: set[str],
) -> list[str]:
    bad: list[str] = []
    for m in _STANDALONE_E_ID_RE.finditer(text or ""):
        token = f"E{m.group(1)}"
        if token not in valid_ids and token not in source_literal_e_tokens and token not in bad:
            bad.append(token)
    for m in _CONTEXT_E_ID_RE.finditer(text or ""):
        num = m.group(1) or m.group(2)
        if not num:
            continue
        token = f"E{num}"
        if token not in valid_ids and token not in bad:
            bad.append(token)
    return bad


def _extract_valid_evidence_mentions(
    text: str,
    *,
    valid_ids: set[str],
    source_literal_e_tokens: set[str],
) -> list[str]:
    """从文本中提取实际引用的有效证据编号，过滤原文自带的同名型号词素。"""
    explicit_spans: set[str] = set()
    for regex in (_CONTEXT_E_ID_RE, _PAREN_E_ID_RE):
        for m in regex.finditer(text or ""):
            num = m.group(1) or (m.group(2) if m.lastindex and m.lastindex >= 2 else None)
            if num:
                tok = f"E{num}"
                if tok in valid_ids:
                    explicit_spans.add(tok)

    found: list[str] = []
    for m in _STANDALONE_E_ID_RE.finditer(text or ""):
        tok = f"E{m.group(1)}"
        if tok not in valid_ids:
            continue
        if tok in source_literal_e_tokens and tok not in explicit_spans:
            continue
        if tok not in found:
            found.append(tok)
    for tok in sorted(explicit_spans):
        if tok not in found:
            found.append(tok)
    return found


class ResumeBudget:
    """单次 /resume 请求的资源与耗时预算控制器。"""

    def __init__(
        self,
        *,
        total_s: float = TOTAL_BUDGET_S,
        cutoff_s: float = WORK_CUTOFF_S,
        per_call_max_s: float = PER_MODEL_CALL_MAX_S,
        max_model_calls: int = MAX_MODEL_CALLS,
        max_retrieval_calls: int = MAX_RETRIEVAL_CALLS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._clock = clock or time.perf_counter
        self.started = self._clock()
        self.total_s = total_s
        self.cutoff_s = cutoff_s
        self.per_call_max_s = per_call_max_s
        self.max_model_calls = max_model_calls
        self.max_retrieval_calls = max_retrieval_calls
        self.model_calls = 0
        self.retrieval_calls = 0
        self.usage_by_model: dict[tuple[str, str], dict[str, Any]] = {}

    def record_model_usage(self, *, model: str, tier: str,
                           input_tokens: int, output_tokens: int) -> dict[str, Any]:
        cost = usage_ledger.estimate_cost(model, input_tokens, output_tokens)
        key = (model, tier)
        entry = self.usage_by_model.setdefault(key, {
            "model": model, "tier": tier, "calls": 0,
            "input_tokens": 0, "output_tokens": 0, "estimated_cost": 0.0,
        })
        entry["calls"] += 1
        entry["input_tokens"] += max(0, int(input_tokens))
        entry["output_tokens"] += max(0, int(output_tokens))
        entry["estimated_cost"] = round(entry["estimated_cost"] + cost, 6)
        return entry

    def usage_summary(self) -> dict[str, Any]:
        rows = list(self.usage_by_model.values())
        rows.sort(key=lambda item: (0 if item["tier"] == "fast" else 1, -item["input_tokens"]))
        calls = sum(item["calls"] for item in rows)
        input_tokens = sum(item["input_tokens"] for item in rows)
        output_tokens = sum(item["output_tokens"] for item in rows)
        cost = round(sum(item["estimated_cost"] for item in rows), 6)
        models: list[str] = []
        for item in rows:
            if item["model"] and item["model"] not in models:
                models.append(item["model"])
        return {
            "calls": calls,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost": cost,
            "models_used": models,
            "by_model": [dict(item) for item in rows],
        }

    def elapsed_s(self) -> float:
        return max(0.0, self._clock() - self.started)

    def elapsed_ms(self) -> int:
        return round(self.elapsed_s() * 1000)

    def remaining_total_s(self) -> float:
        return max(0.0, self.total_s - self.elapsed_s())

    def remaining_work_s(self) -> float:
        return max(0.0, min(self.cutoff_s, self.total_s) - self.elapsed_s())

    def can_retrieve(self) -> bool:
        return self.retrieval_calls < self.max_retrieval_calls and self.remaining_work_s() > 0.2

    def can_call_model(self) -> bool:
        return self.model_calls < self.max_model_calls and self.remaining_work_s() > 0.5

    def model_timeout_s(self) -> float:
        return max(0.5, min(self.per_call_max_s, self.remaining_work_s()))


def _any_active_local_only_project(conn) -> bool:
    row = conn.execute(
        "SELECT 1 FROM projects WHERE status = 'active' AND privacy_policy = 'local_only' LIMIT 1"
    ).fetchone()
    return row is not None


def authorize_resume_model(
    conn,
    *,
    source_id: str | None,
    asset_ids: list[str] | None = None,
    tier: str = "main",
) -> dict[str, Any]:
    """统一核对任务范围、实际命中资产与日额度；不通过时保证零模型请求。"""
    auth = privacy_gate.authorize_model(
        conn,
        "agentic_rag",
        source_id=source_id,
        asset_ids=asset_ids,
        tier=tier,
    )
    provider = auth["provider"]
    privacy_blocked = bool(auth.get("privacy_blocked"))

    if auth["allowed"] and provider == intelligence.EXTERNAL:
        # 若涉及全部知识库且库内存在仅本地项目，无法保证全部候选可外发 -> 留在本地
        if source_id is None and _any_active_local_only_project(conn):
            privacy_blocked = True
        elif asset_ids:
            # 额外核查这批资产归属的 source 是否绑定了 local_only 项目
            cleaned = sorted({str(a) for a in asset_ids if a})
            if cleaned:
                rows = conn.execute(
                    "SELECT DISTINCT source_id FROM asset_locations WHERE asset_id = ANY(?)",
                    (cleaned,),
                ).fetchall()
                if any(privacy_gate.source_has_local_only_project(conn, r["source_id"]) for r in rows):
                    privacy_blocked = True

        if privacy_blocked:
            fallback = model_settings.local_fallback_settings(
                model_settings.load_settings(conn))
            if fallback is not None:
                auth = {
                    "allowed": True,
                    "provider": intelligence.LOCAL,
                    "reason": "project_local_only_fallback_slot",
                    "privacy_blocked": True,
                    "blocked_assets": auth.get("blocked_assets") or [],
                    "settings": fallback,
                }
            else:
                settings = model_settings.load_settings(conn)
                if settings.get("provider") == "ollama" and settings.get("model"):
                    auth = {
                        "allowed": True,
                        "provider": intelligence.LOCAL,
                        "reason": "project_local_only_fallback_local",
                        "privacy_blocked": True,
                        "blocked_assets": auth.get("blocked_assets") or [],
                        "settings": settings,
                    }
                else:
                    return {
                        "allowed": False,
                        "provider": intelligence.NONE,
                        "code": "privacy_blocked",
                        "reason": "当前范围包含仅本地使用的资料，已按隐私策略拦截云端模型，以下为本地整理结果。",
                    }

    if not auth["allowed"]:
        if privacy_blocked or auth.get("reason") == "project_local_only":
            return {
                "allowed": False,
                "provider": intelligence.NONE,
                "code": "privacy_blocked",
                "reason": "当前范围包含仅本地使用的资料，已按隐私策略拦截云端模型，以下为本地整理结果。",
            }
        return {
            "allowed": False,
            "provider": intelligence.NONE,
            "code": "model_disabled",
            "reason": "未启用外部或本地推理模型，以下为本地整理结果。",
        }

    budget_check = usage_ledger.check_budget(conn, "llm_call")
    if not budget_check["allowed"]:
        return {
            "allowed": False,
            "provider": auth["provider"],
            "code": "budget_exceeded",
            "reason": "今日模型调用已达额度上限，以下为本地整理结果。",
        }

    return {
        "allowed": True,
        "provider": auth["provider"],
        "code": None,
        "reason": auth.get("reason"),
        "settings": auth.get("settings"),
        "tier": tier,
    }


def _safe_commit_usage(
    conn,
    *,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    redacted: bool,
) -> None:
    try:
        active_tx = bool(getattr(conn, "_transactions", None))
        raw_conn = getattr(conn, "_conn", conn)
        tx_status = getattr(getattr(raw_conn, "info", None), "transaction_status", None)
        idle_status = psycopg.pq.TransactionStatus.IDLE
        if not active_tx and (tx_status is None or tx_status == idle_status):
            with conn:
                usage_ledger.record(
                    conn,
                    action="llm_call",
                    provider=provider,
                    model=model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    redacted=redacted,
                )
        else:
            usage_ledger.record(
                conn,
                action="llm_call",
                provider=provider,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                redacted=redacted,
            )
    except Exception:
        logger.debug("usage_ledger.record skipped during resume")


def _restore_obj(obj: Any, mapping: list[dict], style: str) -> Any:
    if not mapping:
        return obj
    if isinstance(obj, str):
        return privacy_gate.restore_from_cloud(obj, mapping, style=style)
    if isinstance(obj, list):
        return [_restore_obj(item, mapping, style) for item in obj]
    if isinstance(obj, dict):
        return {k: _restore_obj(v, mapping, style) for k, v in obj.items()}
    return obj


def _is_safe_text(text: str) -> bool:
    if not text or not text.strip():
        return False
    if _FORBIDDEN_OUTPUT_RE.search(text):
        return False
    if prompt_guard.detect_injection_signals(text):
        return False
    return True


def _invoke_json_model(
    conn,
    *,
    auth: dict[str, Any],
    budget: ResumeBudget,
    system_prompt: str,
    untrusted_blocks: list[tuple[str, str]],
    tier: str = "main",
    max_tokens: int | None = None,
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    """执行一次受控模型调用并记账。返回 (json_dict, error_code, error_reason)。"""
    if not budget.can_call_model():
        return None, "time_budget_cutoff", "已接近响应时间上限，已降级为本地整理结果。"

    settings = auth.get("settings") or model_settings.load_slot_settings(conn, tier)
    provider = auth["provider"]
    effective_tier = "fast" if str(settings.get("tier") or tier) == "fast" else "main"
    if str(settings.get("tier") or "") == "local_fallback":
        effective_tier = "main"
    redacted_flag = False
    mapping: list[dict] = []
    style = "bracket"

    raw_texts = [content for _, content in untrusted_blocks]
    if provider == intelligence.EXTERNAL and privacy_gate.load_cloud_redaction_policy(conn).get("enabled"):
        bundle = privacy_gate.redact_batch_for_cloud(conn, raw_texts)
        raw_texts = bundle["texts"]
        mapping = bundle["mapping"]
        style = bundle["style"]
        redacted_flag = bundle["redacted_count"] > 0

    nonce = prompt_guard.make_boundary_token()
    wrapped_parts: list[str] = []
    for (label, _), txt in zip(untrusted_blocks, raw_texts):
        wrapped, _ = prompt_guard.wrap_untrusted(txt, label=label, token=nonce)
        wrapped_parts.append(wrapped)

    hard_system = prompt_guard.harden_system_prompt(system_prompt)
    user_payload = "\n\n".join(wrapped_parts)
    timeout = budget.model_timeout_s()
    effective_max_tokens = (
        max(200, min(int(max_tokens), 4000))
        if max_tokens is not None
        else max(1600, min(int(settings.get("max_tokens") or 2400), 4000))
    )

    # 无论成功或失败，本次请求均计入调用上限，避免无限重试
    budget.model_calls += 1
    reply_text = ""
    try:
        reply_text = knowledge._request(  # noqa: SLF001 - 复用全局模型传输层与测试替身挂钩点
            settings,
            [
                {"role": "system", "content": hard_system},
                {"role": "user", "content": user_payload},
            ],
            timeout,
            json_mode=True,
            max_tokens=effective_max_tokens,
        )
    except Exception as exc:
        msg = str(exc).lower()
        is_timeout = isinstance(exc, TimeoutError) or "timed out" in msg or "timeout" in msg
        logger.info("resume model call failed (%s)", type(exc).__name__)
        if is_timeout:
            return None, "model_timeout", "模型响应超时，已降级为本地整理结果。"
        return None, "model_error", "模型调用暂时不可用，已降级为本地整理结果。"

    in_tokens = usage_ledger.estimate_tokens(hard_system + "\n" + user_payload)
    out_tokens = usage_ledger.estimate_tokens(reply_text)
    budget.record_model_usage(
        model=str(settings.get("model") or ""),
        tier=effective_tier,
        input_tokens=in_tokens,
        output_tokens=out_tokens,
    )
    _safe_commit_usage(
        conn,
        provider=provider,
        model=str(settings.get("model") or ""),
        input_tokens=in_tokens,
        output_tokens=out_tokens,
        redacted=redacted_flag,
    )

    try:
        parsed = knowledge._parse_json(reply_text)  # noqa: SLF001
    except Exception:
        logger.info("resume model returned invalid JSON")
        return None, "invalid_model_json", "模型未返回有效结构化结果，已降级为本地整理结果。"

    restored = _restore_obj(parsed, mapping, style)
    if not isinstance(restored, dict):
        return None, "invalid_model_json", "模型返回格式异常，已降级为本地整理结果。"
    return restored, None, None


def plan_queries(
    conn,
    *,
    auth: dict[str, Any],
    budget: ResumeBudget,
    message: str,
    goal: str,
    next_step: str,
    hard_constraints: list[str],
    saved_doc_names: list[str],
    gaps: list[str],
) -> tuple[list[dict[str, str]], str | None, str | None]:
    """第一步：让模型提出最多 2 个安全、非重复的短检索词。"""
    context_lines = [
        f"用户问题：{message}",
        f"任务目标：{goal}",
        f"已记录下一步：{next_step or '无'}",
        f"核对关键词：{'、'.join(hard_constraints) if hard_constraints else '无'}",
        f"已绑定文件名：{'、'.join(saved_doc_names[:8]) if saved_doc_names else '无'}",
        f"已知缺口：{'、'.join(gaps[:4]) if gaps else '无'}",
    ]
    data, err_code, err_reason = _invoke_json_model(
        conn,
        auth=auth,
        budget=budget,
        system_prompt=PLAN_QUERIES_SYSTEM,
        untrusted_blocks=[("task_context", "\n".join(context_lines))],
        tier="fast",
    )
    if data is None:
        return [], err_code, err_reason

    raw_queries = data.get("queries")
    if not isinstance(raw_queries, list):
        return [], "invalid_model_json", "模型检索建议格式异常，已使用本地查询。"

    msg_norm = " ".join(message.split())
    anchors = extract_anchor_profile([goal, next_step, *hard_constraints, message])
    accepted: list[dict[str, str]] = []
    rejected_irrelevant = 0
    seen_q: set[str] = set()
    for item in raw_queries[:4]:
        if isinstance(item, str):
            q_text, purpose = item, "模型补充检索"
        elif isinstance(item, dict):
            q_text = str(item.get("q") or item.get("query") or "")
            purpose = str(item.get("purpose") or "模型补充检索")
        else:
            continue
        clean_q = " ".join(re.sub(r"[\r\n\t]+", " ", q_text).split()).strip("，,。.；;：:！!？?\"' ")
        clean_purpose = " ".join(re.sub(r"[\r\n\t]+", " ", purpose).split())[:60] or "模型补充检索"
        if len(clean_q) < 2 or len(clean_q) > 40:
            continue
        if clean_q == msg_norm and len(clean_q) > 20:
            continue
        if not _is_safe_text(clean_q) or not _is_safe_text(clean_purpose):
            continue
        if not text_matches_anchors(clean_q, anchors):
            rejected_irrelevant += 1
            continue
        key = clean_q.casefold()
        if key in seen_q:
            continue
        seen_q.add(key)
        accepted.append({"q": clean_q, "purpose": clean_purpose})
        if len(accepted) >= 2:
            break

    if not accepted and rejected_irrelevant > 0:
        return [], "irrelevant_model_query", "模型提出的补充检索词与当前任务无明显关联，已改用本地任务依据检索。"
    return accepted, None, None


def synthesize_suggestion(
    conn,
    *,
    auth: dict[str, Any],
    budget: ResumeBudget,
    message: str,
    goal: str,
    progress: str,
    next_step: str,
    decisions_summary: list[str],
    evidence_pool: list[dict[str, Any]],
    gaps: list[str],
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    """第二步：让模型基于严格编号的当前有效证据提出一项具体建议。"""
    valid_ids = {item["id"] for item in evidence_pool}
    memory_lines = [
        f"用户问题：{message}",
        f"任务目标：{goal}",
        f"已记录进度：{progress or '无'}",
        f"当时计划下一步：{next_step or '无'}",
        f"历史决定摘要：{'；'.join(decisions_summary) if decisions_summary else '无'}",
        f"未命中/缺口：{'；'.join(gaps) if gaps else '无'}",
    ]

    ev_lines: list[str] = []
    for item in evidence_pool:
        loc = f"第 {item['page']} 页" if item.get("page") else (f"工作表 {item['sheet']}" if item.get("sheet") else "片段")
        ev_lines.append(
            f"[{item['id']}] ({item['origin_label']} · {item['name']} · {loc})\n{item['snippet'][:240]}"
        )
    ev_block = "\n\n".join(ev_lines) if ev_lines else "（当前没有有效原文证据）"

    data, err_code, err_reason = _invoke_json_model(
        conn,
        auth=auth,
        budget=budget,
        system_prompt=SYNTHESIZE_SYSTEM,
        untrusted_blocks=[
            ("task_memory", "\n".join(memory_lines)),
            ("numbered_evidence", ev_block),
        ],
    )
    if data is None:
        return None, err_code, err_reason

    raw_selected = data.get("selected_ids")
    if raw_selected is None:
        raw_selected = []
    if not isinstance(raw_selected, list):
        return None, "invalid_model_json", "模型未按编号列表返回依据，已降级为本地整理结果。"

    selected_ids: list[str] = []
    for raw_id in raw_selected:
        sid = str(raw_id or "").strip()
        if sid not in valid_ids:
            # 只要出现任何未知或伪造编号，整条拒收，绝不保留半真半假的建议
            return None, "invalid_citation_id", "模型引用了不存在的证据编号，已降级为本地整理结果。"
        if sid not in selected_ids:
            selected_ids.append(sid)

    action = " ".join(re.sub(r"[\r\n\t]+", " ", str(data.get("action") or "")).split())
    basis = " ".join(re.sub(r"[\r\n\t]+", " ", str(data.get("basis") or "")).split())
    insufficient = bool(data.get("insufficient_evidence", False))

    if len(action) < 6 or len(action) > 220 or _VAGUE_ACTION_RE.match(action):
        return None, "vague_or_invalid_action", "模型给出的下一步过于空泛或长度不合规，已降级为本地整理结果。"
    if not _is_safe_text(action) or (basis and not _is_safe_text(basis)):
        return None, "unsafe_model_output", "模型输出包含不合规内容，已拦截并降级为本地整理结果。"

    raw_gaps = data.get("gaps")
    extra_gaps: list[str] = []
    if isinstance(raw_gaps, list):
        for g in raw_gaps[:4]:
            clean_g = " ".join(str(g or "").split())[:120]
            if clean_g and _is_safe_text(clean_g):
                extra_gaps.append(clean_g)

    # 统一扫描 action、原始 basis 和 gaps，拦截任意不在已编号证据内且非原文自带字面型号的虚构编号（如 E99）
    literal_sources = [message, goal, progress, next_step, *(item["snippet"] for item in evidence_pool)]
    source_literal_e_tokens = {
        f"E{m.group(1)}"
        for src_text in literal_sources
        for m in _STANDALONE_E_ID_RE.finditer(src_text or "")
    }
    mentioned_valid_ids: list[str] = []
    for check_text in (action, basis, *extra_gaps):
        if _find_disallowed_evidence_mentions(
            check_text,
            valid_ids=valid_ids,
            source_literal_e_tokens=source_literal_e_tokens,
        ):
            return None, "invalid_citation_id", "模型建议文本中引用了不存在的证据编号，已拦截并降级为本地整理结果。"
        for tok in _extract_valid_evidence_mentions(
            check_text,
            valid_ids=valid_ids,
            source_literal_e_tokens=source_literal_e_tokens,
        ):
            if tok not in mentioned_valid_ids:
                mentioned_valid_ids.append(tok)

    # 将模型声明的 selected_ids 与文本中实际引用的有效编号合并去重，确保依据栏和依赖列表完整一致
    for tok in mentioned_valid_ids:
        if tok not in selected_ids:
            selected_ids.append(tok)

    if not insufficient and not selected_ids and not next_step.strip() and not decisions_summary:
        return None, "unsupported_suggestion", "模型未能提供有效证据编号支撑建议，已降级为本地整理结果。"

    # 由程序按受控编号表确定性生成依据说明，不透传模型自撰的出处描述
    by_id = {item["id"]: item for item in evidence_pool}
    if selected_ids:
        refs_desc = "、".join(f"{sid}《{by_id[sid]['name']}》" for sid in selected_ids)
        controlled_basis = f"依据：{refs_desc}"
        if next_step.strip():
            controlled_basis += f"；对照已保存下一步：{next_step.strip()[:60]}"
    else:
        controlled_basis = "依据：当前已保存任务记录与最新状态核验（暂无可引用正文）"

    return {
        "selected_ids": selected_ids,
        "action": action,
        "basis": controlled_basis,
        "insufficient_evidence": insufficient,
        "gaps": extra_gaps,
    }, None, None
