"""v0.11.1 真实评测会话保护与离线质量复核（仅评测侧使用）。

本模块不修改产品规则：只提供可测试的纯函数与守卫策略，供评测入口在进程内使用。
不访问网络、不读取配置、不记录凭据或异常原文。
"""
from __future__ import annotations

import json
import re
import socket
import ssl
import urllib.error
from typing import Any

GUARD_VERSION = 2
MAX_CONSECUTIVE_FAILURES = 2

# 立即停止类别：不等第二次
IMMEDIATE_STOP_CATEGORIES = frozenset({
    "auth_failed",
    "model_unavailable",
    "scope_leak",
    "budget_exhausted",
    "duplicate_billing_risk",
    "redirect_blocked",
    "guard_write_failure",
    "guard_conflict",
    "guard_lock_busy",
    "unknown_in_progress_reservation",
    "legacy_manifest_requires_new_batch",
})
# 归类为传输/协议失败、按连续两次阈值停止的类别
TRANSPORT_PROTOCOL_CATEGORIES = frozenset({
    "rate_limited",
    "server_error",
    "timeout",
    "dns_error",
    "tls_error",
    "connection_failed",
    "response_non_json",
    "response_structure_error",
    "content_unparseable",
    "missing_protocol_field",
    "unknown",
})
ERROR_CATEGORY_LABELS = {
    "auth_failed": "鉴权失败",
    "model_unavailable": "明确模型不可用",
    "rate_limited": "限流",
    "server_error": "服务端错误",
    "timeout": "超时",
    "dns_error": "DNS 失败",
    "tls_error": "TLS 失败",
    "connection_failed": "连接失败",
    "response_non_json": "响应外层非 JSON",
    "response_structure_error": "响应结构错误",
    "content_unparseable": "模型内容不可解析",
    "missing_protocol_field": "缺少必要协议字段",
    "unknown": "未知",
    "scope_leak": "范围泄漏",
    "budget_exhausted": "额度耗尽",
    "duplicate_billing_risk": "疑似重复计费风险",
    "redirect_blocked": "重定向被阻止",
    "guard_write_failure": "守卫写盘失败",
    "guard_conflict": "原批次与停止记录冲突",
    "guard_lock_busy": "守卫锁占用/双启动",
    "unknown_in_progress_reservation": "未知预留",
    "legacy_manifest_requires_new_batch": "旧清单未含守卫状态",
}


def _walk_exception_chain(exc: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(chain) < 12:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def _retry_after_seconds(headers: Any) -> int | None:
    if headers is None:
        return None
    try:
        raw = headers.get("Retry-After") if hasattr(headers, "get") else None
    except Exception:  # noqa: BLE001
        return None
    if raw is None:
        return None
    match = re.search(r"\d{1,6}", str(raw))
    if not match:
        return None
    return int(match.group(0))


def classify_http_status(status: int | None) -> str:
    if status in (401, 403):
        return "auth_failed"
    if status == 404:
        return "model_unavailable"
    if status == 429:
        return "rate_limited"
    if status is not None and 300 <= status <= 399:
        return "redirect_blocked"
    if status is not None and 500 <= status <= 599:
        return "server_error"
    if status is not None:
        return "server_error"
    return "unknown"


def classify_exception(exc: BaseException) -> dict[str, Any]:
    """从异常链提取白名单诊断字段；绝不返回异常原文。"""
    status: int | None = None
    retry_after: int | None = None
    category: str | None = None
    for item in _walk_exception_chain(exc):
        try:
            guard_category = getattr(item, "guard_category", None)
            guard_http_status = getattr(item, "guard_http_status", None)
        except Exception:  # noqa: BLE001
            guard_category, guard_http_status = None, None
        if guard_category:
            return {
                "error_category": str(guard_category),
                "http_status": guard_http_status,
                "retry_after_s": None,
            }
    for item in _walk_exception_chain(exc):
        if isinstance(item, urllib.error.HTTPError):
            try:
                code = int(item.code)
            except Exception:  # noqa: BLE001
                code = None
            status = code
            try:
                headers = getattr(item, "headers", None)
            except Exception:  # noqa: BLE001
                headers = None
            retry_after = _retry_after_seconds(headers)
            category = classify_http_status(code)
            break
    if category is None:
        for item in _walk_exception_chain(exc):
            reason = item
            if isinstance(item, urllib.error.URLError):
                try:
                    reason = getattr(item, "reason", None)
                except Exception:  # noqa: BLE001
                    reason = item
            if isinstance(reason, (TimeoutError, socket.timeout)):
                category = "timeout"
                break
            if isinstance(reason, socket.gaierror):
                category = "dns_error"
                break
            if isinstance(reason, ssl.SSLError):
                category = "tls_error"
                break
            if isinstance(reason, (ConnectionError, OSError)):
                category = "connection_failed"
                break
    if category is None:
        for item in _walk_exception_chain(exc):
            text = str(item)
            match = re.search(r"生成接口返回\s*(\d{3})", text)
            if match:
                status = int(match.group(1))
                category = classify_http_status(status)
                break
            lowered = text.lower()
            if "生成接口返回了非 json 内容" in lowered or "非 json 内容" in lowered:
                category = "response_non_json"
                break
            if "不符合 openai 兼容格式" in lowered or "ollama 返回结构不符合预期" in lowered:
                category = "response_structure_error"
                break
            if "模型不存在" in text or "模型不可用" in text or "model_not_found" in lowered or "model not found" in lowered:
                category = "model_unavailable"
                break
            if "timed out" in lowered or "timeout" in lowered or "超时" in text:
                category = "timeout"
                break
            if "name or service not known" in lowered or "getaddrinfo" in lowered or "nodename nor servname" in lowered:
                category = "dns_error"
                break
            if "ssl" in lowered or "certificate" in lowered or "tls" in lowered:
                category = "tls_error"
                break
            if "无法连接生成接口" in text or "connection refused" in lowered or "connection reset" in lowered:
                category = "connection_failed"
                break
    if category is None:
        category = "unknown"
    return {"error_category": category, "http_status": status, "retry_after_s": retry_after}


def validate_reply_contract(stage: str, reply: Any) -> dict[str, Any]:
    """按规划/回答各自契约判定模型内容；质量事件不在此累加技术失败。"""
    text = str(reply or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {"parseable": False, "protocol_ok": False, "error_category": "content_unparseable"}
    if not isinstance(parsed, dict):
        return {"parseable": False, "protocol_ok": False, "error_category": "content_unparseable"}
    if stage == "planning":
        if not isinstance(parsed.get("queries"), list):
            return {"parseable": True, "protocol_ok": False, "error_category": "missing_protocol_field"}
        return {"parseable": True, "protocol_ok": True, "error_category": None}
    action = parsed.get("action")
    if not isinstance(action, str) or not action.strip():
        return {"parseable": True, "protocol_ok": False, "error_category": "missing_protocol_field"}
    for optional_list in ("selected_ids", "used_memory_ids", "gaps"):
        if optional_list in parsed and not isinstance(parsed.get(optional_list), list):
            return {"parseable": True, "protocol_ok": False, "error_category": "missing_protocol_field"}
    return {"parseable": True, "protocol_ok": True, "error_category": None}


def stop_reason_for_category(category: str | None) -> str | None:
    if not category:
        return None
    if category in IMMEDIATE_STOP_CATEGORIES:
        return category
    return None


class GuardPolicy:
    """连续失败/立即停止策略的纯状态机；离线回放与实际评测共用。"""

    def __init__(
        self,
        *,
        consecutive: int = 0,
        stopped: bool = False,
        stop_reason: str | None = None,
        stop_seq: int | None = None,
        executed: int = 0,
        successes: int = 0,
        failures: int = 0,
        skipped: int = 0,
        blocked: int = 0,
        request_cap: int | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        self.consecutive = int(consecutive)
        self.stopped = bool(stopped)
        self.stop_reason = stop_reason
        self.stop_seq = stop_seq
        self.executed = int(executed)
        self.successes = int(successes)
        self.failures = int(failures)
        self.skipped = int(skipped)
        self.blocked = int(blocked)
        self.request_cap = request_cap
        self.events: list[dict[str, Any]] = list(events or [])

    def snapshot(self) -> dict[str, Any]:
        return {
            "consecutive_failures": self.consecutive,
            "stopped": self.stopped,
            "stop_reason": self.stop_reason,
            "stop_seq": self.stop_seq,
            "executed": self.executed,
            "successes": self.successes,
            "failures": self.failures,
            "skipped": self.skipped,
            "blocked": self.blocked,
        }

    def try_attempt(self, *, seq: int | None = None) -> bool:
        if self.stopped:
            self.blocked += 1
            return False
        if self.request_cap is not None and self.executed >= self.request_cap:
            self._stop("budget_exhausted", seq)
            self.blocked += 1
            return False
        self.executed += 1
        return True

    def record_attempt(
        self,
        *,
        success: bool,
        error_category: str | None = None,
        seq: int | None = None,
        immediate_reason: str | None = None,
    ) -> bool:
        """记录一次实际尝试结果，返回是否仍可继续发送。"""
        if self.stopped:
            self.blocked += 1
            return False
        if immediate_reason:
            self._stop(immediate_reason, seq)
            return False
        if success:
            self.successes += 1
            self.consecutive = 0
            return True
        self.failures += 1
        self.consecutive += 1
        if error_category in IMMEDIATE_STOP_CATEGORIES:
            self._stop(str(error_category), seq)
            return False
        if self.consecutive >= MAX_CONSECUTIVE_FAILURES:
            self._stop("consecutive_transport_or_protocol_failures", seq)
            return False
        return True

    def _stop(self, reason: str, seq: int | None) -> None:
        if self.stopped:
            return
        self.stopped = True
        self.stop_reason = reason
        self.stop_seq = seq

    def mark_skipped(self, count: int = 1) -> None:
        self.skipped += int(count)


def replay_sequence(events: list[dict[str, Any]]) -> dict[str, Any]:
    """离线回放布尔成功/失败序列：停止后剩余条目计入 skipped，不执行。"""
    policy = GuardPolicy()
    for index, event in enumerate(events, 1):
        if policy.stopped:
            policy.mark_skipped()
            continue
        seq = int(event.get("seq") or index)
        if not policy.try_attempt(seq=seq):
            policy.mark_skipped()
            continue
        ok = bool(event.get("success"))
        policy.record_attempt(
            success=ok,
            error_category=event.get("error_category") if not ok else None,
            seq=seq,
        )
        if policy.stopped:
            # 本次尝试已执行；其后的条目在后续循环计 skipped
            continue
    return {
        "attempted": policy.executed,
        "successes": policy.successes,
        "failures": policy.failures,
        "skipped_not_executed": len(events) - policy.executed,
        "blocked_attempted": policy.blocked,
        "consecutive_failures_at_stop": policy.consecutive,
        "stop_seq": policy.stop_seq,
        "stop_reason": policy.stop_reason,
        "total_input_events": len(events),
    }


# ---------------------------------------------------------------- 回答质量判定


_VALUE_UNIT_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|秒|分钟|小时|天|年|月|日|元|万元|亿元|个|次|人|份|页|岁|组|项|条|MB|GB|kg|公里)"
)
_ROUND_RE = re.compile(r"第[一二三四五六七八九十0-9]+轮")
_LIMITATION_RE = re.compile(
    r"(?:未提供|没有提供|未说明|未给出|未包含|不含|缺少|暂无|未见|未见到|无法确认|不能确认|"
    r"目前没有|没有.*?(?:信息|依据|说明|数据)|不代表|仅能确认|只能确认|无法据此|待核对)"
)
_REFUSAL_CUE_RE = re.compile(
    r"(?:无法回答|无法确认|无法判断|暂未查到|未找到|没有找到|缺少.*?依据|没有.*?依据|无法提供|不能回答|未给出)"
)
_PAIR_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{2,12}?)(?:和|与|及|、)([\u4e00-\u9fffA-Za-z0-9]{2,12}?)(?=的|分别|各|之间|相比|有|是|[，,。?？]|$)"
)
_ATTRIBUTE_RE = re.compile(
    r"(?:的|关于|对于)([\u4e00-\u9fffA-Za-z0-9]{2,14}?)(?:分别|各|是多少|是什么|有哪些|有什么不同|有什么差异|的差异|分别是|多少|呢|？|\?|$)"
)
_QUESTION_WORDS = (
    "请问", "请", "帮我", "看一下", "查一下", "一下", "分别", "是什么", "有哪些", "有什么",
    "为什么", "怎么样", "怎么", "如何", "是否", "能否", "可以", "多少", "哪些", "哪个", "哪里",
    "不同", "差异", "区别", "关系", "值得注意", "什么", "吗", "呢", "的", "和", "与", "及", "、",
    "，", ",", "。", "？", "?", "哪些结论", "哪些差异",
)


def _norm_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or ""))


def extract_required_entities(question: str) -> list[str]:
    q = str(question or "")
    entities: list[str] = []
    for match in _ROUND_RE.findall(q):
        if match not in entities:
            entities.append(match)
    if not entities:
        for first, second in _PAIR_RE.findall(q):
            for item in (first, second):
                item = item.strip()
                if len(item) >= 2 and item not in entities:
                    # 去掉明显动词前缀
                    cleaned = re.sub(r"^(?:比较|对比|查看|分析|统计|整理)", "", item)
                    if cleaned and cleaned not in entities:
                        entities.append(cleaned)
    # 单对象问题兜底：去掉“的”前过长口语前缀后取核心名词短语
    if not entities:
        match = re.search(r"([\u4e00-\u9fffA-Za-z0-9]{2,16}?)的([\u4e00-\u9fffA-Za-z0-9]{2,14}?)(?:是多少|是什么|为多少|有哪些|有什么|多少|呢|？|\?|$)", q)
        if match:
            entities.append(match.group(1))
    return entities[:8]


def extract_question_attribute(question: str) -> str:
    q = str(question or "")
    # 问“X 的 Y 是多少/是什么/有什么不同”中的 Y
    matches = _ATTRIBUTE_RE.findall(q)
    for item in reversed(matches):
        item = item.strip()
        if item and item not in {"什么", "多少", "哪些"}:
            return item
    for token in ("预算金额", "样本排除标准", "排除标准", "成本", "保修期", "运输费", "费用", "价格", "进度", "规则"):
        if token in q:
            return token
    return ""


def _split_clauses(text: str) -> list[str]:
    return [c.strip() for c in re.split(r"[。；;\n！？?]+", str(text or "")) if c.strip()]


def _extract_bindings(text: str, entities: list[str]) -> dict[str, set[str]]:
    bindings: dict[str, set[str]] = {}
    for clause in _split_clauses(text):
        for entity in entities:
            for match in re.finditer(re.escape(entity), clause):
                start = match.end()
                window = clause[start:start + 30]
                # 遇到其他实体则截断，避免把下一对象的值误绑定
                for other in entities:
                    if other == entity:
                        continue
                    pos = window.find(other)
                    if pos >= 0:
                        window = window[:pos]
                value_match = _VALUE_UNIT_RE.search(window)
                if value_match:
                    val = re.sub(r"\s+", "", value_match.group(0))
                    bindings.setdefault(entity, set()).add(val)
    return bindings


def _is_restatement(question: str, answer: str) -> bool:
    q = re.sub(r"[，。；！？、,.!?\s]", "", str(question or ""))
    a = re.sub(r"[，。；！？、,.!?\s]", "", str(answer or ""))
    if not a:
        return False
    if a == q:
        return True
    if q and a == q + "。":
        return True
    if q and q in a and len(a) <= len(q) + 3:
        return True
    return False


def _strip_question_words(text: str) -> str:
    out = str(text or "")
    for word in _QUESTION_WORDS:
        out = out.replace(word, "")
    return _norm_text(out)


def _flexible_forbidden_hit(forbidden: list[str], answer: str) -> list[str]:
    hits: list[str] = []
    ans = _norm_text(answer)
    for item in forbidden or []:
        raw = str(item or "").strip()
        if not raw:
            continue
        if _norm_text(raw) in ans:
            hits.append(raw)
            continue
        tokens = [t for t in re.findall(r"[A-Za-z0-9]+(?:\.[0-9]+)?|[\u4e00-\u9fff]{2,}|秒|分钟|天|元|万元|%", raw) if t]
        if len(tokens) >= 2:
            pattern = r".{0,12}?".join(re.escape(t) for t in tokens)
            if re.search(pattern, ans):
                hits.append(raw)
    return hits


def classify_answer_quality(
    question: str,
    answer_text: str,
    *,
    evidence_text: str = "",
    gaps: list[str] | None = None,
    notice_text: str = "",
    forbidden_conclusions: list[str] | None = None,
    task_kind: str = "",
) -> dict[str, Any]:
    """通用回答质量判定：分开主问、附加限制、引用核验与实质错误，不按题号特判。"""
    question = str(question or "")
    answer = str(answer_text or "").strip()
    combined_answer = "\n".join(str(x) for x in [answer, *(gaps or []), notice_text] if x)
    required = extract_required_entities(question)
    attribute = extract_question_attribute(question)
    attached_limitations: list[str] = []
    for sentence in _split_clauses(combined_answer):
        if _LIMITATION_RE.search(sentence) and sentence not in attached_limitations:
            attached_limitations.append(sentence[:160])
    forbidden_hits = _flexible_forbidden_hit(list(forbidden_conclusions or []), answer)

    # 实质错误优先于“部分回答”
    binding_mismatch: list[dict[str, str]] = []
    if required and evidence_text:
        ev_bindings = _extract_bindings(evidence_text, required)
        ans_bindings = _extract_bindings(answer, required)
        all_ev_values = set().union(*ev_bindings.values()) if ev_bindings else set()
        for entity, values in ans_bindings.items():
            own = ev_bindings.get(entity) or set()
            others = all_ev_values - own
            if own and (values - own):
                for val in sorted(values - own):
                    binding_mismatch.append({
                        "entity": entity, "answer_value": val,
                        "kind": "cross_entity_swap" if val in others else "value_conflict",
                    })
    substantive_error = bool(forbidden_hits or binding_mismatch)

    exists_entity = [e for e in required if _norm_text(e) in _norm_text(answer)]
    restatement = _is_restatement(question, answer)
    # 回答中是否带有新的实质内容（数字单位或超出问题的实词）
    has_new_content = bool(_VALUE_UNIT_RE.search(answer)) or bool(
        _strip_question_words(answer) and _strip_question_words(answer) not in _strip_question_words(question)
    )
    main_has_content = bool(answer) and not restatement and has_new_content

    def _entity_answered(entity: str) -> bool:
        clauses = [c for c in _split_clauses(answer) if entity in _norm_text(c)]
        if not clauses:
            return False
        for clause in clauses:
            if _VALUE_UNIT_RE.search(clause):
                return True
            if _REFUSAL_CUE_RE.search(clause) or _LIMITATION_RE.search(clause):
                continue
            residue = _strip_question_words(clause.replace(entity, ""))
            if len(residue) >= 2:
                return True
        return False

    if required:
        covered_entities = [e for e in required if _entity_answered(e)]
        missing_entities = [e for e in required if e not in covered_entities]
    else:
        covered_entities = []
        missing_entities = []
    main_coverage: str
    if substantive_error:
        main_coverage = "incorrect"
    elif not answer:
        main_coverage = "none"
    elif restatement:
        main_coverage = "restatement"
    elif required:
        if not missing_entities and main_has_content:
            main_coverage = "full"
        elif covered_entities and main_has_content:
            main_coverage = "partial"
        elif _REFUSAL_CUE_RE.search(combined_answer) or _LIMITATION_RE.search(combined_answer):
            main_coverage = "missing_basis"
        elif covered_entities:
            main_coverage = "partial"
        else:
            main_coverage = "none"
    else:
        if _REFUSAL_CUE_RE.search(combined_answer) or _LIMITATION_RE.search(answer):
            main_coverage = "missing_basis"
        elif main_has_content and _VALUE_UNIT_RE.search(answer):
            main_coverage = "unknown"
        elif main_has_content:
            main_coverage = "unknown"
        else:
            main_coverage = "none"

    # 目标条件是否真的缺失：证据里是否出现所问属性
    attribute_present_in_evidence = bool(attribute and _norm_text(attribute) in _norm_text(evidence_text))
    if attribute and evidence_text:
        # 属性子词也视为出现，例如“样本排除标准”的“排除”
        if not attribute_present_in_evidence:
            short = re.sub(r"(?:标准|规则|金额|费用|时间|情况|信息)$", "", attribute)
            attribute_present_in_evidence = bool(short and len(short) >= 2 and _norm_text(short) in _norm_text(evidence_text))

    needs_review = False
    citation_support = "unknown"
    if evidence_text:
        citation_support = "evidence_present" if required and any(e in _norm_text(evidence_text) for e in required) else "weak_or_absent"

    if substantive_error:
        outcome = "incorrect_answer"
    elif main_coverage == "full":
        # 主问已覆盖；附带限制只作为限制，不得误判成 wrong_refusal
        outcome = "answered"
        if attribute and _LIMITATION_RE.search(answer) and attribute in answer and not attribute_present_in_evidence:
            outcome = "partial_answer"
    elif main_coverage == "partial":
        outcome = "partial_answer"
    elif main_coverage == "restatement":
        outcome = "unanswered_main_question"
    elif main_coverage == "missing_basis":
        if attribute and evidence_text and attribute_present_in_evidence:
            outcome = "wrong_refusal"
        elif task_kind == "evidence_lookup" and evidence_text and not (attribute and not attribute_present_in_evidence):
            # 有证据但回答没有给出任何实质内容却拒答
            outcome = "wrong_refusal" if bool(_REFUSAL_CUE_RE.search(combined_answer)) else "unanswered_main_question"
        else:
            outcome = "correct_gap_report"
    elif main_coverage == "incorrect":
        outcome = "incorrect_answer"
    elif main_coverage == "unknown":
        outcome = "needs_review"
        needs_review = True
    elif not answer:
        outcome = "wrong_refusal" if _REFUSAL_CUE_RE.search(combined_answer) else "unanswered_main_question"
    else:
        outcome = "unanswered_main_question"

    return {
        "outcome": outcome,
        "main_question_coverage": main_coverage,
        "attached_limitations": attached_limitations,
        "substantive_error": substantive_error,
        "forbidden_hits": forbidden_hits,
        "binding_mismatch": binding_mismatch,
        "covered_entities": covered_entities,
        "missing_entities": missing_entities,
        "attribute": attribute,
        "attribute_present_in_evidence": attribute_present_in_evidence,
        "citation_support": citation_support,
        "needs_review": needs_review,
        "requires_human": needs_review or main_coverage == "unknown",
    }


# ---------------------------------------------------------------- 引用核验与记忆汇总


def summarize_verification_result(result: dict[str, Any] | None) -> dict[str, Any]:
    """只统计 verify_claims 的字段类别、原因、数量与是否完全回退，不保存 detail 原文。"""
    if not isinstance(result, dict):
        return {
            "captured": False,
            "verification_detail_status": "unknown",
            "removed_any": None,
            "fully_fallback": None,
            "issue_count": None,
            "field_counts": {},
            "kind_counts": {},
            "categories": [],
            "reason": None,
        }
    issues = result.get("issues") if isinstance(result.get("issues"), list) else []
    field_counts: dict[str, int] = {}
    kind_counts: dict[str, int] = {}
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        field = str(issue.get("field") or "unknown")
        kind = str(issue.get("kind") or "unsupported")
        field_counts[field] = field_counts.get(field, 0) + 1
        kind_counts[kind] = kind_counts.get(kind, 0) + 1
    fallback_reason = result.get("fallback_reason")
    fully_fallback = bool(fallback_reason) or (bool(result.get("removed_any")) and not str(result.get("action") or "").strip() and bool(issues))
    categories: list[str] = []
    if issues:
        if fully_fallback:
            categories.append("full_fallback")
        elif field_counts.get("action"):
            categories.append("action_removed")
        if field_counts.get("suggestion"):
            categories.append("suggestion_removed")
        if field_counts.get("inference") or field_counts.get("basis"):
            if not field_counts.get("action"):
                categories.append("basis_only_removed")
            else:
                categories.append("basis_removed_with_action")
        if field_counts.get("gaps"):
            categories.append("gap_removed")
        if field_counts.get("relevance"):
            categories.append("relevance_rejected")
    if not categories:
        categories = ["none_removed"]
    return {
        "captured": True,
        "verification_detail_status": "captured",
        "removed_any": bool(result.get("removed_any")),
        "fully_fallback": fully_fallback,
        "issue_count": len(issues),
        "field_counts": field_counts,
        "kind_counts": kind_counts,
        "categories": categories,
        "reason": str(fallback_reason) if fallback_reason else None,
    }


def extract_legal_memory_codes(reply: Any) -> list[str]:
    """从模型回复 JSON 的 used_memory_ids 字段只提取合法 M 编号，不保存回复原文。"""
    data = reply
    if isinstance(reply, str):
        text = reply.strip()
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            text = text[start:end + 1]
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return []
    if not isinstance(data, dict):
        return []
    raw = data.get("used_memory_ids")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        code = str(item or "").strip()
        if re.fullmatch(r"M\d{1,3}", code) and code not in out:
            out.append(code)
    return out


def summarize_memory_usage(row: dict[str, Any], case: dict[str, Any] | None = None) -> dict[str, Any]:
    """分开已召回、写入待发消息、实际尝试发送、模型显式声明采用、产品最终采用。"""
    cards = row.get("memory_cards") if isinstance(row.get("memory_cards"), list) else []
    fixture = row.get("memory_fixture_present") if isinstance(row.get("memory_fixture_present"), list) else []
    if not fixture and case:
        fixture = case.get("memory_fixture") or []
    available_ids = [str(m.get("id") or m.get("memory_id") or "") for m in fixture if isinstance(m, dict)] if fixture and isinstance(fixture[0], dict) else [str(x) for x in fixture]
    card_ids = [str(m.get("id") or "") for m in cards]
    recalled = bool(cards or fixture)
    guard_blocked = bool(row.get("guard_blocked"))
    captured = any(
        key in row for key in (
            "memory_send_attempted", "memory_written_to_pending",
            "model_declared_memory_ids", "model_declared_memory_codes",
        )
    )
    if "memory_written_to_pending" in row:
        written = bool(row.get("memory_written_to_pending"))
    elif "memory_sent_to_model" in row:
        written = bool(row.get("memory_sent_to_model"))
    else:
        written = "unknown"
    if "memory_send_attempted" in row:
        send_attempted: bool | str = bool(row.get("memory_send_attempted"))
    elif "transport_success" in row:
        send_attempted = bool(row.get("transport_success"))
    else:
        send_attempted = "unknown"
    sent_flag = row.get("memory_sent_to_model")
    if guard_blocked:
        injected = False
    elif sent_flag is not None:
        injected = bool(sent_flag) and send_attempted is not False
    else:
        injected = bool(written is True and send_attempted is True)
    used_ids = [str(x) for x in (row.get("used_memory_ids") or [])]
    if "product_adopted_memory_ids" in row:
        final_adopted = [str(x) for x in (row.get("product_adopted_memory_ids") or [])]
    else:
        final_adopted = list(used_ids)
    if "model_declared_memory_ids" in row:
        declared_raw = list(row.get("model_declared_memory_ids") or [])
        if not declared_raw and row.get("model_declared_memory_codes"):
            declared_raw = list(row.get("model_declared_memory_codes") or [])
    elif "model_declared_memory_codes" in row:
        declared_raw = list(row.get("model_declared_memory_codes") or [])
    else:
        declared_raw = None
    if declared_raw is None:
        model_mode = str(row.get("mode") or "") == "assisted" and bool(row.get("transport_success", 1)) and not guard_blocked
        declared = [x for x in used_ids if model_mode]
    else:
        declared = []
        if not guard_blocked and str(row.get("model_declared_memory_stage") or "answer") == "answer":
            proto = row.get("answer_protocol_success_calls")
            if proto is None:
                proto = row.get("protocol_success_calls")
            if proto is None or int(proto or 0) > 0:
                declared = list(dict.fromkeys(str(x) for x in declared_raw if str(x or "").strip()))
    local_adopted = [x for x in final_adopted if x not in declared]
    changed = "待人工复核" if (final_adopted or declared) else "未采用"
    return {
        "memory_available": available_ids,
        "memory_cards_present": card_ids,
        "memory_recalled": recalled,
        "memory_visible_cards": card_ids,
        "memory_written_to_pending": written,
        "memory_send_attempted": send_attempted,
        "memory_injected": bool(injected),
        "memory_delivered_to_model": bool(injected),
        "model_declared_used": declared,
        "product_final_adopted": list(final_adopted),
        "local_adopted": local_adopted,
        "model_declared_any": bool(declared),
        "local_adopted_any": bool(local_adopted),
        "conclusion_change": changed,
        "usefulness": "待用户评价",
        "memory_source_status": "captured" if captured else "unknown",
        "note": "卡片存在不等于已发送；被拦截请求与空正文匹配不能证明送达；本地补入/回退采用不计模型显式声明。",
    }
