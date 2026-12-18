"""Personal Agent（Beta 5.4A）主动跟进：缺的材料到位后，在用户回来之前完成只读核对。

边界（见 docs/architecture/PERSONAL_AGENT_PROACTIVITY_20261217.md 第 4 节 5.4A，评审修复见
docs/PERSONAL_AGENT_BETA54A_REVIEW_20261217.md）：
- 只读核对：只读取已选入、可用、索引完成且版本已确认的资料；绝不写入记忆、任务或决定。
- 发现只存 PA 私有表（pa_followups / pa_findings），与正式记忆生命周期分离。
- 本地规则先判“同一对象 + 直接回答缺口”；模型只能在已知候选编号内选择并补充未决条件，
  每个编号绑定自己的片段、引用与位置；模型与规则意见相左、超时或额度不足时只交付本地能核实的原文。
- 同一输入（跟进 + 直接候选片段集合）只复核一次：先原子占用再调用模型，结果与原因保存在同一行。
- 正向进度用复合游标（可用时间、版本 ID、位置 ID）持续推进；回看补查单独计预算，处理延迟确认与休眠恢复。
- 模型等待结束后在短事务内重新核对跟进状态、开关、依赖与引用，再决定写入或失效；失效只保留原因与身份。
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from .. import db, indexer, store
from . import evidence, maintenance, resume_model, rule_matcher
from .conversation_models import clean_ref_dict
from .models import PaError

try:
    import jieba

    jieba.setLogLevel(60)
except Exception:  # noqa: BLE001 - 缺少 jieba 时退回整词匹配
    jieba = None

DEFAULT_INTERVAL_S = 20.0
BASE_BACKOFF_S = 5.0
MAX_BACKOFF_S = 600.0
DEFAULT_MAX_FOLLOWUPS = 20
DEFAULT_MAX_VERSIONS = 20
INITIAL_BATCH = 200
LOOKBACK_WINDOW_S = 86400.0
LOOKBACK_BATCH = 10
STALE_CLAIM_S = 600.0
MAX_DIRECT_REFS = 3
MAX_NEAR_REFS = 3
# 模型复核的每轮调用上限独立于跟进数量，避免扫描范围变大后模型预算被放大
MODEL_MAX_CALLS_PER_RUN = 4
MODEL_TOTAL_BUDGET_S = 20.0
# 待复核近似候选：每轮从持久化等待队列取出的上限、实际模型请求失败后的有界重试次数
PENDING_REVIEW_BATCH = 20
MAX_REVIEW_ATTEMPTS = 3
_REVIEW_DEFER_ERRORS = frozenset({"model_unavailable", "time_budget_cutoff"})

_GENERIC_TERMS = frozenset({
    "标准", "规则", "条款", "要求", "内容", "相关", "有关", "依据", "资料", "材料", "文件", "文档", "信息",
    "情况", "说明", "规定", "意见", "结果", "数据", "时间", "部分", "方面", "问题", "事项", "东西", "这个",
    "那个", "一下", "没有", "缺少", "缺失", "待", "未", "定", "写", "做", "准备", "需要", "想", "要", "帮我",
    "导师", "老师", "确认", "是否", "吗", "呢", "吧", "我", "你", "我们", "还", "等", "在", "是", "的", "了",
    "方法", "步骤", "章节", "进展", "总结", "汇报", "周报", "已经", "可以", "能", "会", "把", "给", "让",
})
_SUBJECT_SUFFIX_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{1,10}?)(?:研究|项目|问卷|实验|合同|采购|任务|课题|方案|论文|报告)"
)
_CJK_WORD_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{2,12}")
_SENTENCE_SPLIT_RE = re.compile(r"[。；;！!？?\n]+")
_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.+?)\s*$")
_GAP_ACTION_RE = re.compile(r"(排除|剔除|过滤|去除|删除|移除|舍弃|淘汰|不纳入|不计入)")
_DATE_RE = re.compile(r"(20\d{2})\s*[年./-]\s*(\d{1,2})\s*[月./-]\s*(\d{1,2})\s*日?")
_EXPIRY_CUE_RE = re.compile(r"(有效期|有效至|截至|截止|到期|至)\s*$")
# “提及了缺口”不等于“给出了答案”：尚未确定、拟讨论、待批复、仅提出问题的句子不算依据
_UNSETTLED_RE = re.compile(
    r"(尚未|还未|暂未|仍未|暂不|暂缓|未(?:经)?(?:确定|定|明确|敲定|批复|审定|通过|公布)|有待|另行(?:通知|确定|讨论|公布)"
    r"|等待|等(?:导师|老师|组会|审批|批复)|待(?:导师|老师|组会|上会|审批|批复|确认|定|讨论|议|核实|商议|研究|定稿|明确)"
    r"|拟(?:讨论|定|采用|于|提交|在|将|报|上会)|(?:讨论|研究|协商|审议)(?:后|之后再)|下次(?:组会|会议|讨论)"
    r"|(?:再|后)(?:行)?(?:确定|议|讨论)(?!了)|不确定|存疑|待定|暂定|考虑中|讨论中|提议|建议|是否)"
)

_STOP_REASON_TEXT = {
    "evidence_found": "已找到满足条件的依据，跟进自动结束。",
    "user_resolved": "你已标记为已解决。",
    "user_cancelled": "你已取消该跟进。",
    "due": "已到设定期限。",
    "task_deleted": "关联任务已删除，跟进已停止。",
    "source_unavailable": "限定的知识库不存在或已停用。",
    "scope_unspecified": "限定的范围缺少必要标识。",
}

_SILENCE_TEXT = {
    "qualifier_missing": "原件提到了该对象，但没有同时写明你等待的全部条件。",
    "cohort_mismatch": "原件的适用轮次或分组与你等待的不一致，未出卡。",
    "project_mismatch": "原件属于另一个项目，或正文与标题的项目不一致，存在串项目歧义，未出卡。",
    "answer_not_settled": "原件只是提到该事项尚未确定、仍在讨论或仅提出问题，没有给出可用的依据。",
    "reference_not_current": "找到的段落无法在当前版本中精确定位，留在内部候选。",
    "model_rule_disagreement": "模型与本地规则的判断不一致，留待复核。",
    "paraphrase_unconfirmed": "原文与缺口用词不同且尚未得到模型确认，留在候选。",
    "evidence_unavailable": "原依据已不可用（原件撤出、替换或引用失效）。",
    "version_superseded": "原件已更新为新版，正在核对新版原文。",
    "task_deleted": "关联任务已删除，跟进已停止。",
    "source_unavailable": "限定的知识库不存在或已停用，跟进已停止。",
    "scope_unspecified": "限定的范围缺少必要标识，跟进已停止。",
    "followup_cancelled": "跟进已关闭，复核中的结果不再交付。",
    "followup_paused": "跟进已暂停，复核中的结果不再交付。",
    "background_disabled": "后台跟进已关闭，复核中的结果不再交付。",
    "followup_changed": "跟进在复核期间被修改，本次结果已丢弃。",
    "model_review_exhausted": "模型复核多次未完成，近似材料保留待核实，可稍后重试。",
    "conversation_deleted": "原对话已删除，复核中的结果不再交付。",
    "memory_deleted": "关联记忆已删除，复核中的结果不再交付。",
}


# ---------------------------------------------------------------- 请求模型


class CreateFollowupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    conversation_id: str | None = None
    message_id: str | None = None
    task_id: str | None = None
    gap_text: str = Field(min_length=2, max_length=300)
    question_text: str = Field(default="", max_length=300)
    subject: str = Field(min_length=1, max_length=60)
    qualifiers: list[str] = Field(default_factory=list, max_length=12)
    scope_type: Literal["task", "source", "all"] = "all"
    scope_source_id: str | None = None
    due_at: str | None = None
    completion: dict[str, Any] = Field(default_factory=dict)
    reminder: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=120)


class FollowupSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class SuggestFollowupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=2, max_length=300)


class FollowupFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback: Literal["resolved", "dismissed", "wrong_link"]


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            d = json.loads(raw)
            return d if isinstance(d, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            d = json.loads(raw)
            return d if isinstance(d, list) else []
        except (TypeError, ValueError):
            return []
    return []


def _has_column(conn, table: str, column: str) -> bool:
    """迁移过程中按列是否存在决定 SQL，保证 v19 钩子在 v20 列添加之前也能运行。"""
    row = conn.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?",
        (table, column),
    ).fetchone()
    return row is not None


# ---------------------------------------------------------------- 缺口词条化


def suggest_from_text(text: str) -> dict[str, Any]:
    """从一句缺口描述里建议主体与限定词（用户可改）；只做保守切词，不猜测同义词。"""
    raw = " ".join((text or "").split())
    subject = ""
    m = _SUBJECT_SUFFIX_RE.search(raw)
    matched_phrase = m.group(0) if m else ""
    if m and m.group(1):
        subject = m.group(1)
    words: list[str] = []
    if jieba is not None:
        words = [w for w in jieba.lcut(raw) if _CJK_WORD_RE.fullmatch(w)]
    else:
        words = _CJK_WORD_RE.findall(raw)
    qualifiers: list[str] = []
    for w in words:
        if subject and (
            w == subject or w.startswith(subject) or subject.startswith(w) or (matched_phrase and w in matched_phrase)
        ):
            continue
        if w in _GENERIC_TERMS or w in qualifiers:
            continue
        qualifiers.append(w)
    return {"subject": subject, "qualifiers": qualifiers[:8]}


def _split_words(text: str) -> list[str]:
    if jieba is not None:
        return [w for w in jieba.lcut(text or "") if _CJK_WORD_RE.fullmatch(w)]
    return _CJK_WORD_RE.findall(text or "")


def _expand_qualifiers(qualifiers: list[str]) -> tuple[list[str], tuple[str, ...]]:
    """把用户给的限定词拆成必须命中的词与轮次/分组限定。"""
    must: list[str] = []
    cohorts: list[str] = []
    for q in qualifiers:
        q = (q or "").strip()
        if not q:
            continue
        words = _split_words(q) or [q]
        for w in words:
            if w in _GENERIC_TERMS:
                continue
            coh = rule_matcher._extract_cohorts(w)  # noqa: SLF001
            if coh:
                for c in coh:
                    if c not in cohorts:
                        cohorts.append(c)
                continue
            if w not in must:
                must.append(w)
    return must, tuple(cohorts)


def _gap_action(qualifiers: list[str], gap_text: str) -> str:
    joined = " ".join([gap_text or "", *qualifiers])
    m = _GAP_ACTION_RE.search(joined)
    return "exclude" if m else ""


# ---------------------------------------------------------------- 可用资料查询（PA 侧只读）


def _resolve_scope(conn, followup: dict[str, Any]) -> tuple[str | None, str | None]:
    """返回 (限定的 source_id, 阻断原因)。显式限定任务/知识库时，缺任务、任务被删或来源失效必须阻断。"""
    scope_type = str(followup["scope_type"] or "all")
    if scope_type == "source":
        sid = str(followup.get("scope_source_id") or "")
        if not sid:
            return None, "scope_unspecified"
        row = conn.execute("SELECT state FROM sources WHERE source_id = ?", (sid,)).fetchone()
        if row is None or row["state"] != "active":
            return None, "source_unavailable"
        return sid, None
    if scope_type == "task":
        tid = str(followup.get("scope_task_id") or followup.get("task_id") or "")
        if not tid:
            return None, "scope_unspecified"
        row = conn.execute("SELECT source_id FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        if row is None:
            return None, "task_deleted"
        if row["source_id"]:
            srow = conn.execute("SELECT state FROM sources WHERE source_id = ?", (row["source_id"],)).fetchone()
            if srow is None or srow["state"] != "active":
                return None, "source_unavailable"
            return str(row["source_id"]), None
        # 任务未绑定知识库时，任务范围本来就是全部已入库资料
        return None, None
    return None, None


# 复合游标：同一可用时间戳内也按版本 ID、位置 ID 翻页，批次填满时仍能持续推进
_AVAILABLE_VERSION_SQL = """
WITH av AS (
    SELECT v.version_id, v.asset_id, v.hash, al.source_id, al.location_id, al.path, al.ext,
           al.selected_at, pa.created_at AS parsed_at, v.observed_at,
           GREATEST(v.observed_at, COALESCE(al.selected_at, ''), COALESCE(pa.created_at, '')) AS available_at
    FROM content_versions v
    JOIN asset_locations al ON al.asset_id = v.asset_id AND al.selected = 1 AND al.availability = 'AVAILABLE'
    JOIN sources s ON s.source_id = al.source_id AND s.state = 'active'
    JOIN parse_artifacts pa ON pa.version_id = v.version_id AND pa.state = 'ok' AND pa.parser_signature = ?
    WHERE v.is_current = 1 AND v.state = 'confirmed'
      AND (?::text IS NULL OR al.source_id = ?)
      AND (?::text IS NULL OR EXISTS (
            SELECT 1 FROM chunks c WHERE c.version_id = v.version_id AND (c.text LIKE ? OR c.search_text LIKE ?)))
)
SELECT * FROM av
WHERE ((available_at, version_id, location_id) > (?, ?, ?))
  AND (?::text IS NULL OR available_at <= ?)
ORDER BY available_at, version_id, location_id
LIMIT ?
"""


def _available_versions(
    conn,
    *,
    after: tuple[str, str, str] | None,
    limit: int,
    source_id: str | None = None,
    subject: str = "",
    until_at: str | None = None,
) -> list[dict[str, Any]]:
    """只读列出已选入、可用、索引完成的现行版本；after 为复合游标（不含），until_at 为回看上界。"""
    cursor = after or ("", "", "")
    like = f"%{subject}%" if subject else None
    rows = conn.execute(
        _AVAILABLE_VERSION_SQL,
        (
            str(indexer.PARSER_SIGNATURE),
            source_id,
            source_id,
            like,
            like,
            like,
            cursor[0],
            cursor[1],
            cursor[2],
            until_at,
            until_at,
            max(1, min(500, limit)),
        ),
    ).fetchall()
    return [dict(r) for r in rows]


def _cursor_tuple(version: dict[str, Any]) -> tuple[str, str, str]:
    return (str(version["available_at"]), str(version["version_id"]), str(version["location_id"]))


# ---------------------------------------------------------------- 片段抽取与判断


class _Clause:
    __slots__ = (
        "text", "norm", "heading", "cohorts", "chunk_id", "ordinal", "page", "sheet",
        "span_start", "span_end", "norm_chunk", "score", "pending", "blockers", "near_reason",
    )

    def __init__(self, **kw: Any) -> None:
        for k, v in kw.items():
            setattr(self, k, v)


def extract_clauses(chunks: list[dict[str, Any]], *, is_injection_fn: Callable[[str], bool] | None) -> list[_Clause]:
    """按分片顺序切出句子并锚定到归一化分片文本的精确 span；相邻重叠分片的重复句只保留一处。"""
    ordered = sorted(chunks, key=lambda c: int(c.get("ordinal") or 0))
    clauses: list[_Clause] = []
    headings: list[str] = []
    seen: set[str] = set()
    for ch in ordered:
        raw = str(ch.get("text") or "")
        if not raw.strip() or (is_injection_fn is not None and is_injection_fn(raw)):
            continue
        norm_chunk = evidence.normalize_ws_v1(raw)
        cursor = 0
        for line in raw.splitlines():
            sline = " ".join(line.split())
            if not sline:
                continue
            hm = _HEADING_RE.match(sline)
            if hm:
                level = len(hm.group(1))
                while len(headings) >= level:
                    headings.pop()
                headings.append(hm.group(2).strip())
                continue
            for sent in _SENTENCE_SPLIT_RE.split(sline):
                text = sent.strip("，,、 \t")
                if len(text) < 6 or (is_injection_fn is not None and is_injection_fn(text)):
                    continue
                pos = norm_chunk.find(text, cursor)
                if pos < 0:
                    pos = norm_chunk.find(text)
                if pos < 0:
                    continue
                cursor = pos + len(text)
                # 相邻重叠分片会把同一句再带一遍；同一版本内相同句子只保留首次出现
                if text in seen:
                    continue
                seen.add(text)
                heading = " > ".join(headings)
                clauses.append(
                    _Clause(
                        text=text,
                        norm=text,
                        heading=heading,
                        # 轮次/分组同时看标题与正文：正文写明“第二轮问卷”时不能再当作“未标明轮次”
                        cohorts=tuple(dict.fromkeys(rule_matcher._extract_cohorts(heading) + rule_matcher._extract_cohorts(text))),  # noqa: SLF001
                        chunk_id=str(ch["chunk_id"]),
                        ordinal=int(ch.get("ordinal") or 0),
                        page=ch.get("page"),
                        sheet=ch.get("sheet"),
                        span_start=pos,
                        span_end=pos + len(text),
                        norm_chunk=norm_chunk,
                        score=0.0,
                        pending=[],
                        blockers=[],
                        near_reason="",
                    )
                )
    return clauses


def _expiry_note(text: str, now: datetime) -> tuple[str, str | None] | None:
    """识别“有效期至 <日期>”之类条款；返回 (提示, 阻塞码)。已过期为阻塞条件，有效期内仅作提示。"""
    dates: list[tuple[int, datetime, str]] = []
    for m in _DATE_RE.finditer(text):
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        if _EXPIRY_CUE_RE.search(text[max(0, m.start() - 6):m.start()]):
            dates.append((m.start(), dt, f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"))
    if not dates:
        return None
    _, dt, label = dates[-1]
    if dt.date() < now.date():
        return f"原文有效期至 {label}，已过期；原决定保留，仍缺有效依据。", "expired_quote"
    return f"原文有效期至 {label}。", None


def _evaluate_clause(followup: dict[str, Any], clause: _Clause, *, now: datetime) -> tuple[str, str | None]:
    """把一条原文片段分成三类：
    - direct：同一对象 + 硬性条件（项目/轮次/已定表述）通过 + 限定词全部命中，可直接交付（可能带阻塞条件）；
    - near：硬性条件通过，仅限定词存在措辞差异，是模型复核的近似候选；
    - blocked：主体、项目、轮次或未定表述等硬性条件不通过，任何流程都拦截。
    """
    clause.pending = []
    clause.blockers = []
    clause.near_reason = ""
    subject = str(followup["subject"] or "").strip()
    haystack = f"{clause.heading} {clause.text}"
    if subject and subject not in haystack:
        return "blocked", "subject_mismatch"
    # 标题属于另一个项目而正文却提到本对象，或正文项目与对象不同：串项目歧义，硬性拦截
    heading_entity = rule_matcher._extract_project(clause.heading)  # noqa: SLF001
    if heading_entity and subject not in heading_entity:
        return "blocked", f"project_mismatch:{heading_entity}"
    text_entity = rule_matcher._extract_project(clause.text)  # noqa: SLF001
    if text_entity and subject not in text_entity:
        return "blocked", f"project_mismatch:{text_entity}"
    # 只提到“尚未确定 / 拟讨论 / 待批复 / 仅提出问题”的句子不是依据；已确定的否定结论（如“不再排除”）仍是依据
    if _UNSETTLED_RE.search(clause.text) or clause.text.rstrip().endswith(("？", "?")):
        return "blocked", "answer_not_settled"
    gap_cohorts = followup["_cohorts"]
    if gap_cohorts and clause.cohorts and set(gap_cohorts) != set(clause.cohorts):
        return "blocked", f"cohort_mismatch:{'/'.join(clause.cohorts[:2])}"
    must = followup["_must"]
    missing = [q for q in must if q not in clause.text]
    parsed = rule_matcher.parse_rule_clause(clause.text, heading_context=clause.heading, doc_name=followup.get("_doc_name") or "")
    base_score = 3.0 + 2.0 * len(must) + 1.0 * len(gap_cohorts)
    kind = "direct"
    if missing:
        # 近似候选：主体与硬性条件都通过，仅限定词有差异；打分用于有界召回排序
        present = len(must) - len(missing)
        clause.near_reason = f"qualifier_missing:{','.join(missing[:3])}"
        clause.score = base_score + 2.0 * present + (2.0 if parsed is not None else 0.0)
        kind = "near"
    else:
        clause.score = base_score + (2.0 if parsed is not None else 0.0)
    # 完成条件对直接命中与同义命中一视同仁：轮次缺失、否定动作与过期报价不能因措辞不同而跳过
    if gap_cohorts and not clause.cohorts:
        clause.pending.append(f"原文未标明适用轮次，需核对是否适用于{'/'.join(gap_cohorts)}。")
        clause.blockers.append("round_unconfirmed")
    if parsed is not None:
        if parsed.action_negated:
            clause.pending.append("原文是否定表述（如“不再排除”），请确认是否符合你要找的内容。")
            clause.blockers.append("negated_statement")
        gap_action = _gap_action(_json_list(followup["qualifiers_json"]), str(followup["gap_text"]))
        if gap_action and parsed.action_group not in ("rule", gap_action) and not parsed.action_negated:
            clause.pending.append(f"原文的处理动作是“{parsed.action_group}”，与缺口中的“{gap_action}”不同，请核对。")
            clause.blockers.append("action_mismatch")
    expiry = _expiry_note(clause.text, now)
    if expiry is not None:
        note, blocker = expiry
        clause.pending.append(note)
        clause.score += 1.0
        if blocker:
            clause.blockers.append(blocker)
    if kind == "near":
        return "near", clause.near_reason
    return "direct", None


def judge_clause(followup: dict[str, Any], clause: _Clause, *, now: datetime) -> tuple[bool, str | None]:
    """兼容入口：是否可直接交付（direct）及静默原因。"""
    kind, reason = _evaluate_clause(followup, clause, now=now)
    return (kind == "direct"), (None if kind == "direct" else reason)


# ---------------------------------------------------------------- 发现写入与失效投影


def _hash_key(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _legacy_review_key(followup_id: str, clause_texts: list[str]) -> str:
    """v19 及更早的复核身份：只含片段文本（用于兼容旧记录）。"""
    return _hash_key(followup_id, *sorted(evidence.normalize_ws_v1(t) for t in clause_texts))


def _review_key(followup_id: str, clauses: list[tuple[str, str]]) -> str:
    """稳定复核身份：跟进 + 候选片段集合（文本 + 标题语境）。标题/轮次改变时视为新的复核输入。"""
    parts = sorted(
        f"{evidence.normalize_ws_v1(text)}\x1f{evidence.normalize_ws_v1(heading)}"
        for text, heading in clauses
    )
    return _hash_key(followup_id, *parts)


def _candidate_key(followup_id: str, reason: str, clause_text: str) -> str:
    return _hash_key(followup_id, reason, evidence.normalize_ws_v1(clause_text))


def _clause_hash(text: str, heading: str) -> str:
    """片段身份摘要（不含原文），用于失效后仍能识别同一片段并换版重绑。"""
    return _hash_key("clause", evidence.normalize_ws_v1(text or ""), evidence.normalize_ws_v1(heading or ""))


def _location_label(clause: _Clause) -> str:
    if clause.page:
        return f"第 {clause.page} 页"
    if clause.sheet:
        return f"工作表 {clause.sheet}"
    return ""


def _build_ref(conn, version: dict[str, Any], clause: _Clause) -> tuple[dict[str, Any], str] | None:
    try:
        ref, excerpt = maintenance._build_chunk_ref(  # noqa: SLF001
            source_id=str(version["source_id"]),
            location_id=str(version["location_id"]),
            asset_id=str(version["asset_id"]),
            version_id=str(version["version_id"]),
            chunk_id=clause.chunk_id,
            norm_chunk_text=clause.norm_chunk,
            start=clause.span_start,
            end=clause.span_end,
        )
    except Exception:  # noqa: BLE001 - 无法构造精确引用时留在内部候选
        return None
    return clean_ref_dict(ref), excerpt


def _evidence_payload(doc_name: str, bound: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """每个候选编号绑定自己的片段、引用与位置；选择后整体投影，不复用其他候选的元数据。"""
    return [
        {
            "ref": b["ref"],
            "doc_name": doc_name,
            "excerpt": b["excerpt"],
            "snippet": b.get("snippet") or b["excerpt"],
            "page": b["clause"].page,
            "sheet": b["clause"].sheet,
            "heading": b["clause"].heading,
        }
        for b in bound
    ]


def _record_candidate(
    conn,
    *,
    followup_id: str,
    reason: str,
    clause: _Clause,
    version: dict[str, Any],
    depends: dict[str, Any],
    now_ts: str,
) -> bool:
    family = reason.split(":", 1)[0]
    cur = conn.execute(
        """
        INSERT INTO pa_findings (
            finding_id, followup_id, dedup_key, state, silence_reason, summary,
            evidence_json, pending_json, model_json, depends_json,
            asset_id, version_id, observed_at, created_at, updated_at
        ) VALUES (?, ?, ?, 'candidate', ?, ?, '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, ?::jsonb, ?, ?, ?, ?, ?)
        ON CONFLICT (followup_id, dedup_key) WHERE review_key IS NULL DO NOTHING
        RETURNING finding_id
        """,
        (
            _uid("pafind"),
            followup_id,
            _candidate_key(followup_id, family, clause.text),
            reason,
            _SILENCE_TEXT.get(family, "候选未出卡。") + f"（{clause.text[:60]}）",
            json.dumps(depends, ensure_ascii=False),
            str(version["asset_id"]),
            str(version["version_id"]),
            str(version.get("available_at") or now_ts),
            now_ts,
            now_ts,
        ),
    ).fetchone()
    return cur is not None


def _invalidate_finding(conn, finding_id: str, reason: str, now_ts: str) -> None:
    """统一失效投影：只保留失效原因与必要身份，清除摘要、摘录、模型说明与未决项等派生正文。"""
    conn.execute(
        """
        UPDATE pa_findings
        SET state = 'invalidated', prev_state = CASE WHEN state = 'invalidated' THEN prev_state ELSE state END,
            silence_reason = ?, summary = ?, evidence_json = '[]'::jsonb, pending_json = '{}'::jsonb,
            model_json = '{}'::jsonb, updated_at = ?
        WHERE finding_id = ?
        """,
        (reason, _SILENCE_TEXT.get(reason, "原依据已不可用。"), now_ts, finding_id),
    )


def _local_summary(doc_name: str, clause: _Clause, pending: list[str]) -> str:
    loc = _location_label(clause)
    where = f"{loc}写到" if loc else "写到"
    text = f"《{doc_name}》{where}“{clause.text}”。可直接打开原文核对。"
    if pending:
        text += " " + " ".join(pending)
    return text


# ---------------------------------------------------------------- 模型复核（复用授权 / 预算 / 记账）


def _model_judgement(
    conn,
    *,
    followup: dict[str, Any],
    source_id: str | None,
    asset_ids: list[str],
    candidates: list[dict[str, Any]],
    budget: resume_model.ResumeBudget,
) -> tuple[dict[str, Any] | None, str | None]:
    auth = resume_model.authorize_resume_model(conn, source_id=source_id, asset_ids=asset_ids)
    if not auth.get("allowed"):
        return None, "model_unavailable"
    system_prompt = (
        "你是个人知识库的核对助手。用户此前缺少一项依据，现在系统给出若干候选原文片段（编号 C1、C2…）。\n"
        "其中部分片段与用户用词不同，可能只是同义改写或措辞不同；只有在确实直接回答了缺口、对象与轮次一致时才选择。\n"
        "只能依据给定片段判断哪些片段直接回答了缺口；不得补充片段之外的事实，不得编造编号。\n"
        "只输出 JSON：{\"selected_ids\": [\"C1\"], \"reason\": \"一句话原因\", \"pending\": [\"仍需用户核对的条件\"]}\n"
        "若没有任何片段直接回答缺口，selected_ids 设为 []。pending 最多 3 条、每条不超过 60 字。"
    )
    lines = [f"缺口：{followup['gap_text']}", f"对象：{followup['subject']}", "候选片段："]
    for c in candidates:
        loc = _location_label(c["clause"])
        lines.append(f"[{c['cid']}]{'（' + loc + '）' if loc else ''} {c['clause'].text}")
    data, err_code, _ = resume_model._invoke_json_model(  # noqa: SLF001
        conn,
        auth=auth,
        budget=budget,
        system_prompt=system_prompt,
        untrusted_blocks=[("followup_and_candidates", "\n".join(lines))],
    )
    if data is None:
        return None, err_code or "model_error"
    valid = {c["cid"] for c in candidates}
    raw_sel = data.get("selected_ids")
    if not isinstance(raw_sel, list):
        return None, "invalid_model_json"
    selected: list[str] = []
    for sid in raw_sel:
        s = str(sid or "").strip()
        if s not in valid:
            return None, "invalid_model_json"
        if s not in selected:
            selected.append(s)
    reason = " ".join(str(data.get("reason") or "").split())[:160]
    pending: list[str] = []
    raw_pending = data.get("pending")
    if isinstance(raw_pending, list):
        for p in raw_pending[:3]:
            cp = " ".join(str(p or "").split())[:80]
            if cp and resume_model._is_safe_text(cp):  # noqa: SLF001
                pending.append(cp)
    if reason and not resume_model._is_safe_text(reason):  # noqa: SLF001
        reason = ""
    return {"selected_ids": selected, "reason": reason, "pending": pending}, None


# ---------------------------------------------------------------- 单个版本的核对


def _subject_in_version(conn, version: dict[str, Any], subject: str) -> bool:
    """轻量预筛：版本任一分片未出现主体词时直接静默，不加载全文。"""
    if not subject:
        return True
    row = conn.execute(
        "SELECT 1 FROM chunks WHERE version_id = ? AND (text LIKE ? OR search_text LIKE ?) LIMIT 1",
        (str(version["version_id"]), f"%{subject}%", f"%{subject}%"),
    ).fetchone()
    return row is not None


def _followup_active(conn, followup: dict[str, Any]) -> str | None:
    """复核结束后的状态核对：跟进仍为 active 且修订号未变、后台开关未关，否则返回放弃原因。"""
    row = conn.execute("SELECT status, revision FROM pa_followups WHERE followup_id = ?", (followup["followup_id"],)).fetchone()
    if row is None:
        return "followup_cancelled"
    if row["status"] == "paused":
        return "followup_paused"
    if row["status"] != "active":
        return "followup_cancelled"
    if int(row["revision"]) != int(followup["revision"]):
        return "followup_changed"
    state = get_state(conn)
    if not state["enabled"]:
        return "background_disabled"
    return None


def _dependency_alive(conn, depends: dict[str, Any]) -> str | None:
    cid = depends.get("conversation_id")
    if cid:
        row = conn.execute("SELECT status FROM pa_conversations WHERE conversation_id = ?", (cid,)).fetchone()
        if row is None or row["status"] != "active":
            return "conversation_deleted"
    tid = depends.get("task_id")
    if tid:
        row = conn.execute("SELECT 1 FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        if row is None:
            return "task_deleted"
    mid = depends.get("memory_id")
    if mid:
        row = conn.execute("SELECT status FROM pa_memories WHERE memory_id = ?", (mid,)).fetchone()
        if row is None or row["status"] in ("deleted",):
            return "memory_deleted"
    return None


def _scope_blocked_for_findings(conn, followup: dict[str, Any]) -> str | None:
    _, blocked = _resolve_scope(conn, followup)
    return blocked


def _completion_once(followup: dict[str, Any]) -> bool:
    completion = _json_dict(followup.get("completion_json"))
    return bool(completion.get("once", True)) and str(completion.get("type") or "evidence_found") == "evidence_found"


def _finding_blockers(pending_json: Any) -> list[str]:
    return _infer_blockers(pending_json)


def _has_complete_evidence(conn, followup_id: str, *, exclude_finding_id: str | None = None) -> bool:
    """是否存在可交付的完整依据（无阻塞条件、未被否定关联）。"""
    rows = conn.execute(
        "SELECT finding_id, pending_json FROM pa_findings WHERE followup_id = ? AND state IN ('ready', 'resolved')"
        " AND COALESCE(feedback, '') != 'wrong_link'",
        (followup_id,),
    ).fetchall()
    for r in rows:
        if exclude_finding_id and str(r["finding_id"]) == exclude_finding_id:
            continue
        if not _finding_blockers(r["pending_json"]):
            return True
    return False


def _stored_heading(row) -> str | None:
    dep = _json_dict(row["depends_json"])
    if dep.get("heading") is not None:
        return str(dep.get("heading") or "")
    ev = _json_list(row["evidence_json"])
    if ev and isinstance(ev[0], dict) and ev[0].get("heading") is not None:
        return str(ev[0].get("heading") or "")
    return None


def _rebind_finding(
    conn,
    *,
    existing,
    version: dict[str, Any],
    bound: list[dict[str, Any]],
    doc_name: str,
    now_ts: str,
) -> bool:
    """同一资产、同一规则、同一标题语境时，把已有发现挂到新版精确引用上（不重复提醒、不重复调用模型）。"""
    state = str(existing["state"])
    if state == "invalidated":
        state = str(existing["prev_state"] or "ready")
    dep = dict(_json_dict(existing["depends_json"]))
    dep.update({"version_id": str(version["version_id"]), "asset_id": str(version["asset_id"])})
    if state == "candidate":
        old_hash = str(dep.get("clause_hash") or "")
        if not old_hash and dep.get("clause_text"):
            old_hash = _clause_hash(str(dep.get("clause_text")), str(dep.get("heading") or ""))
        old_heading = dep.get("heading")
        match = next((b for b in bound if _clause_hash(b["clause"].text, b["clause"].heading) == old_hash), None)
        if not old_hash or match is None:
            return False
        if old_heading is not None and str(old_heading) != match["clause"].heading:
            return False
        dep.update({"heading": match["clause"].heading, "clause_hash": _clause_hash(match["clause"].text, match["clause"].heading)})
        dep.pop("clause_text", None)
        conn.execute(
            "UPDATE pa_findings SET state = 'candidate', silence_reason = ?, prev_state = NULL, version_id = ?,"
            " asset_id = ?, depends_json = ?::jsonb, observed_at = ?, updated_at = ? WHERE finding_id = ?",
            (
                existing["silence_reason"],
                str(version["version_id"]),
                str(version["asset_id"]),
                json.dumps(dep, ensure_ascii=False),
                str(version.get("available_at") or now_ts),
                now_ts,
                existing["finding_id"],
            ),
        )
        return True
    # ready / resolved：优先按旧证据逐条匹配新版同一片段与同一标题语境；失效清空证据后按片段摘要匹配
    old_ev = _json_list(existing["evidence_json"])
    new_bound: list[dict[str, Any]] = []
    if old_ev:
        for e in old_ev:
            if not isinstance(e, dict):
                return False
            old_excerpt = evidence.normalize_ws_v1(str(e.get("excerpt") or e.get("snippet") or "")).strip("。；; ")
            old_heading = e.get("heading")
            matches = [
                b for b in bound
                if evidence.normalize_ws_v1(b["clause"].text).strip("。；; ") == old_excerpt
                and (old_heading is None or str(old_heading) == b["clause"].heading)
            ]
            if len(matches) != 1:
                return False
            new_bound.append(matches[0])
    else:
        selected_hashes = [str(x) for x in (dep.get("selected_hashes") or [])]
        old_heading = dep.get("heading")
        for h in selected_hashes:
            matches = [
                b for b in bound
                if _clause_hash(b["clause"].text, b["clause"].heading) == h
                and (old_heading is None or str(old_heading) == b["clause"].heading or len(selected_hashes) > 1)
            ]
            if len(matches) != 1:
                return False
            new_bound.append(matches[0])
    if not new_bound:
        return False
    first = new_bound[0]
    restored_pending = [str(x) for x in (dep.get("pending_items") or _json_dict(existing["pending_json"]).get("items") or [])]
    restored_blockers = [str(x) for x in (dep.get("blockers") or _finding_blockers(existing["pending_json"]))]
    dep.update({
        "heading": first["clause"].heading,
        "clause_hash": _clause_hash(first["clause"].text, first["clause"].heading),
        "selected_hashes": [_clause_hash(b["clause"].text, b["clause"].heading) for b in new_bound],
        "pending_items": restored_pending[:5],
        "blockers": restored_blockers,
    })
    dep.pop("clause_text", None)
    summary = _local_summary(doc_name, first["clause"], restored_pending[:5] if restored_blockers else [])
    pending_payload = {"items": restored_pending[:5], "blockers": restored_blockers} if (restored_pending or restored_blockers) else {}
    conn.execute(
        "UPDATE pa_findings SET state = ?, silence_reason = NULL, prev_state = NULL, summary = ?,"
        " evidence_json = ?::jsonb, pending_json = ?::jsonb,"
        " version_id = ?, asset_id = ?, depends_json = ?::jsonb, observed_at = ?, updated_at = ? WHERE finding_id = ?",
        (
            state if state in ("ready", "resolved") else existing["state"],
            summary,
            json.dumps(_evidence_payload(doc_name, new_bound), ensure_ascii=False),
            json.dumps(pending_payload, ensure_ascii=False),
            str(version["version_id"]),
            str(version["asset_id"]),
            json.dumps(dep, ensure_ascii=False),
            str(version.get("available_at") or now_ts),
            now_ts,
            existing["finding_id"],
        ),
    )
    return True


def _handle_existing_review(
    conn,
    *,
    existing,
    version: dict[str, Any],
    bound: list[dict[str, Any]],
    doc_name: str,
    now_ts: str,
    new_key: str,
) -> dict[str, Any] | None:
    """同一复核身份已存在时的处置：去重、换版重绑或（旧记录标题语境不同）返回 None 以重新复核。"""
    state = str(existing["state"])
    review_state = str(existing["review_state"] or "") if "review_state" in existing.keys() else ""
    is_legacy_key = str(existing["review_key"] or "") != new_key
    if is_legacy_key:
        stored = _stored_heading(existing)
        if stored is not None and bound and stored != bound[0]["clause"].heading:
            # 标题语境已变化：旧记录属于旧语境，允许按新身份重新判断
            return None
    if state == "reviewing":
        return {"outcome": "duplicate"}
    if state in ("dismissed", "resolved"):
        return {"outcome": "duplicate"}
    if state == "invalidated" and (existing["silence_reason"] or "") != "version_superseded":
        return {"outcome": "duplicate"}
    same_asset = str(existing["asset_id"] or "") == str(version["asset_id"])
    # 待复核/已拒绝/已耗尽的同一输入：不重复排队；待复核换版时先重绑到新版同一片段
    if review_state in ("pending", "reviewing", "rejected", "exhausted", "legacy"):
        if review_state == "pending" and same_asset and str(existing["version_id"] or "") != str(version["version_id"]):
            with conn:
                if _rebind_finding(conn, existing=existing, version=version, bound=bound, doc_name=doc_name, now_ts=now_ts):
                    return {"outcome": "rebound", "finding_id": existing["finding_id"]}
        return {"outcome": "duplicate"}
    if same_asset and str(existing["version_id"] or "") != str(version["version_id"]):
        with conn:
            if _rebind_finding(conn, existing=existing, version=version, bound=bound, doc_name=doc_name, now_ts=now_ts):
                return {"outcome": "rebound", "finding_id": existing["finding_id"]}
    return {"outcome": "duplicate"}


def _check_version(
    conn,
    *,
    followup: dict[str, Any],
    version: dict[str, Any],
    now_ts: str,
    now_dt: datetime,
    budget: resume_model.ResumeBudget | None,
    semantic_recall: bool = True,
    resume_finding_id: str | None = None,
) -> dict[str, Any]:
    fid = str(followup["followup_id"])
    subject = str(followup["subject"] or "")
    if not _subject_in_version(conn, version, subject):
        return {"outcome": "subject_mismatch"}
    chunks = maintenance._load_chunks_for_version(conn, version_id=str(version["version_id"]), asset_id=str(version["asset_id"]))  # noqa: SLF001
    if not chunks:
        return {"outcome": "indexing_incomplete"}
    clauses = extract_clauses(chunks, is_injection_fn=maintenance.contains_prompt_injection)
    doc_name = str(version.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    followup_ctx = {**followup, "_doc_name": doc_name}
    direct: list[_Clause] = []
    near: list[tuple[str, _Clause]] = []
    blocked: list[tuple[str, _Clause]] = []
    for cl in clauses:
        kind, reason = _evaluate_clause(followup_ctx, cl, now=now_dt)
        if kind == "direct":
            direct.append(cl)
        elif kind == "near":
            near.append((reason or "paraphrase_unconfirmed", cl))
        elif reason and not reason.startswith("subject_mismatch"):
            blocked.append((reason, cl))
    direct.sort(key=lambda c: (-c.score, c.ordinal, c.span_start))
    near.sort(key=lambda item: (-item[1].score, item[1].ordinal, item[1].span_start))
    depends_base = dict(_json_dict(followup["depends_json"]))
    depends_base.update({"version_id": str(version["version_id"]), "asset_id": str(version["asset_id"])})

    def _record_pairs(pairs: list[tuple[str, _Clause]]) -> int:
        seen: set[str] = set()
        recorded = 0
        for reason, cl in pairs:
            family = reason.split(":", 1)[0]
            if family in seen:
                continue
            seen.add(family)
            dep = {**depends_base, "heading": cl.heading, "clause_hash": _clause_hash(cl.text, cl.heading)}
            if _record_candidate(conn, followup_id=fid, reason=reason, clause=cl, version=version, depends=dep, now_ts=now_ts):
                recorded += 1
        return recorded

    bound_direct: list[dict[str, Any]] = []
    for cl in direct[:MAX_DIRECT_REFS]:
        built = _build_ref(conn, version, cl)
        if built is not None:
            ref, excerpt = built
            bound_direct.append({"cid": "", "clause": cl, "ref": ref, "excerpt": excerpt, "snippet": "", "kind": "direct"})
    bound_near: list[dict[str, Any]] = []
    if semantic_recall:
        for reason, cl in near[:MAX_NEAR_REFS]:
            built = _build_ref(conn, version, cl)
            if built is not None:
                ref, excerpt = built
                bound_near.append({"cid": "", "clause": cl, "ref": ref, "excerpt": excerpt, "snippet": "", "kind": "near", "near_reason": reason})
    all_bound = bound_direct + bound_near

    if not all_bound:
        # 没有可复核候选：只记录同一对象候选的静默原因；未进入复核的近似片段也按原静默原因保留
        pairs = list(blocked) + (list(near) if not bound_near else [])
        return {"outcome": "silent", "recorded_candidates": _record_pairs(pairs)}

    verdict = evidence.verify_references(conn, [b["ref"] for b in all_bound], None)
    items = verdict.get("items") or []
    current_bound: list[dict[str, Any]] = []
    for b, it in zip(all_bound, items):
        if it.get("state") == "current":
            b["snippet"] = it.get("snippet") or b["excerpt"]
            current_bound.append(b)
    if not current_bound:
        return {"outcome": "reference_not_current"}
    for i, b in enumerate(current_bound, start=1):
        b["cid"] = f"C{i}"
    bound_direct = [b for b in current_bound if b["kind"] == "direct"]
    bound_near = [b for b in current_bound if b["kind"] == "near"]

    new_key = _review_key(fid, [(b["clause"].text, b["clause"].heading) for b in current_bound])
    legacy_key = _legacy_review_key(fid, [b["clause"].text for b in current_bound])
    resume_row = None
    if resume_finding_id is not None:
        resume_row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (resume_finding_id,)).fetchone()
        if resume_row is None or str(resume_row["state"]) != "candidate" or str(resume_row["review_state"] or "") != "pending":
            return {"outcome": "duplicate"}
    existing = conn.execute(
        "SELECT * FROM pa_findings WHERE followup_id = ? AND review_key IN (?, ?) ORDER BY created_at ASC LIMIT 1",
        (fid, new_key, legacy_key),
    ).fetchone()
    finding_id: str | None = None
    attempts_prev = 0
    if resume_row is not None:
        if existing is None or str(existing["finding_id"]) != str(resume_row["finding_id"]):
            # 同一版本的候选集合已变化或已被其它流程处理：旧等待项失效，下一次扫描按新输入处理
            with conn:
                _invalidate_finding(conn, str(resume_row["finding_id"]), "followup_changed", now_ts)
            return {"outcome": "duplicate"}
        # 原子占用等待项：多连接并发时只有一个能领取
        with conn:
            claimed = conn.execute(
                "UPDATE pa_findings SET state = 'reviewing', review_state = 'reviewing', claimed_at = ?, updated_at = ?"
                " WHERE finding_id = ? AND state = 'candidate' AND review_state = 'pending' RETURNING finding_id",
                (now_ts, now_ts, resume_finding_id),
            ).fetchone()
        if claimed is None:
            return {"outcome": "duplicate"}
        finding_id = str(resume_finding_id)
        attempts_prev = int(resume_row["review_attempts"] or 0)
    else:
        if existing is not None:
            handled = _handle_existing_review(
                conn, existing=existing, version=version, bound=current_bound, doc_name=doc_name, now_ts=now_ts, new_key=new_key
            )
            if handled is not None:
                return handled
        will_call_model = budget is not None and budget.can_call_model()
        if not bound_direct and bound_near and not will_call_model:
            # 只有近似候选且本轮不能调用模型：持久化为待复核，由等待队列独立于游标与回看窗口公平续跑
            queued = _queue_pending_review(
                conn, followup_id=fid, review_key=new_key, version=version, bound=bound_near, depends_base=depends_base, now_ts=now_ts
            )
            if queued is None:
                return {"outcome": "duplicate"}
            return {"outcome": "candidate", "finding_id": queued, "pending": True}
        # 稳定复核身份 + 原子占用：同一输入只复核一次，手动与后台重叠时后者直接跳过
        finding_id = _claim_review(conn, followup_id=fid, review_key=new_key, version=version, depends=depends_base, now_ts=now_ts)
        if finding_id is None:
            return {"outcome": "duplicate"}

    # 模型复核（占用已提交，等待期间不持有写锁）：严格候选与近似候选一起给模型编号
    model_out: dict[str, Any] = {}
    state = "ready"
    silence: str | None = None
    chosen_direct = list(bound_direct)
    chosen_near: list[dict[str, Any]] = []
    summary_clause: _Clause | None = None
    has_strict = bool(bound_direct)
    final_review = "done"
    final_next_at: str | None = None
    final_error: str | None = None
    final_attempts = attempts_prev
    if resume_row is not None and (budget is None or not budget.can_call_model()):
        # 领取后预算恰好用尽：原样放回等待队列，不计失败次数
        with conn:
            conn.execute(
                "UPDATE pa_findings SET state = 'candidate', review_state = 'pending', claimed_at = NULL,"
                " review_next_at = ?, updated_at = ? WHERE finding_id = ? AND state = 'reviewing' AND review_state = 'reviewing'",
                (now_ts, now_ts, finding_id),
            )
        return {"outcome": "duplicate"}
    if budget is not None and budget.can_call_model():
        # 新请求发出前重核资格：跟进状态与修订号、依赖、范围与后台开关
        pre_block = _followup_active(conn, followup) or _dependency_alive(conn, depends_base) or _scope_blocked_for_findings(conn, followup)
        if pre_block is not None:
            with conn:
                _invalidate_finding(conn, finding_id, pre_block, now_ts)
            return {"outcome": "abandoned", "reason": pre_block}
        judgement, err = _model_judgement(
            conn,
            followup=followup_ctx,
            source_id=_resolve_scope(conn, followup_ctx)[0],
            asset_ids=[str(version["asset_id"])],
            candidates=current_bound,
            budget=budget,
        )
        if judgement is not None:
            selected = set(judgement["selected_ids"])
            valid_ids = {b["cid"] for b in current_bound}
            agreed = bool(selected) and selected <= valid_ids
            model_out = {"selected_ids": judgement["selected_ids"], "reason": judgement["reason"], "agreed": agreed}
            if not agreed:
                # 模型明确拒绝全部近似候选：静默终态，同一输入不再自动送模
                if not has_strict and not selected:
                    final_review = "rejected"
                if has_strict or not selected:
                    state, silence = "candidate", ("model_rule_disagreement" if has_strict else (bound_near[0].get("near_reason") if bound_near else "paraphrase_unconfirmed"))
                else:
                    # 模型选择了部分无效内容：保持候选
                    state, silence = "candidate", (bound_near[0].get("near_reason") if bound_near else "paraphrase_unconfirmed")
                summary_clause = (bound_direct or bound_near)[0]["clause"]
                chosen_direct, chosen_near = [], []
            else:
                chosen_direct = [b for b in bound_direct if b["cid"] in selected]
                chosen_near = [b for b in bound_near if b["cid"] in selected]
                target_clause = (chosen_direct or chosen_near)[0]["clause"]
                for p in judgement["pending"]:
                    if p not in target_clause.pending:
                        target_clause.pending.append(p)
                for b in chosen_near:
                    note = "原文用词与缺口不同（同义表述），已由模型复核确认，请核对是否适用。"
                    if note not in b["clause"].pending:
                        b["clause"].pending.append(note)
        else:
            model_out = {"error": err}
            final_error = err
            if err in _REVIEW_DEFER_ERRORS:
                # 没有真正发出模型请求（未配置/未授权/额度受限/时间切停）：保留待复核，不计失败次数
                if not has_strict and bound_near:
                    final_review = "pending"
                    final_next_at = now_ts
            elif not has_strict and bound_near:
                # 真实请求失败（超时、格式异常等）：有界重试，耗尽后保留待核实静默
                final_attempts = attempts_prev + 1
                if final_attempts < MAX_REVIEW_ATTEMPTS:
                    final_review = "pending"
                    final_next_at = now_ts
                else:
                    final_review = "exhausted"
            if not bound_direct and bound_near:
                # 只有近似候选且模型不可用或超时：未经证实，保持候选
                state, silence = "candidate", (bound_near[0].get("near_reason") or "paraphrase_unconfirmed")
                summary_clause = bound_near[0]["clause"]
                chosen_direct, chosen_near = [], []
    elif not bound_direct and bound_near:
        # 本轮不调用模型（模型未配置或超出预算）：近似材料保持待复核，严格候选本地交付
        state, silence = "candidate", (bound_near[0].get("near_reason") or "paraphrase_unconfirmed")
        summary_clause = bound_near[0]["clause"]
        chosen_direct, chosen_near = [], []
        final_review = "pending"
        final_next_at = now_ts

    chosen = chosen_direct + chosen_near
    pending: list[str] = []
    blockers: list[str] = []
    if state == "ready" and chosen:
        for b in chosen:
            for p in b["clause"].pending:
                if p not in pending:
                    pending.append(p)
            for code in b["clause"].blockers:
                if code not in blockers:
                    blockers.append(code)
        # 非阻塞提示（如有效报价的有效期）保留在 pending 明细里，不重复拼进主摘要
        summary = _local_summary(doc_name, chosen[0]["clause"], pending if blockers else [])
        complete = not blockers
    else:
        clause_for_summary = summary_clause or (chosen[0]["clause"] if chosen else (bound_direct or bound_near)[0]["clause"])
        family = str(silence or "paraphrase_unconfirmed").split(":", 1)[0]
        if silence == "model_rule_disagreement":
            summary = _SILENCE_TEXT[family] + " " + _local_summary(doc_name, clause_for_summary, [])
        else:
            summary = _SILENCE_TEXT.get(family, "候选未出卡。") + f"（{clause_for_summary.text[:60]}）"
            if final_review == "exhausted":
                summary = summary + " " + _SILENCE_TEXT["model_review_exhausted"]
        complete = False
    context_clause = (chosen[0]["clause"] if (state == "ready" and chosen) else (summary_clause or (bound_direct or bound_near)[0]["clause"]))
    depends_final = {**depends_base, "heading": context_clause.heading, "clause_hash": _clause_hash(context_clause.text, context_clause.heading)}
    if state == "ready" and chosen:
        depends_final["selected_hashes"] = [_clause_hash(b["clause"].text, b["clause"].heading) for b in chosen]
        # 重绑时恢复主摘要与未决项所需的最小语境（不存原文以外的派生模型输出）
        depends_final["pending_items"] = pending[:5]
        depends_final["blockers"] = blockers
    # 严格候选被模型否定时为既有回归保留证据投影（便于测试页与候选列表定位）；近似候选保持仅内部候选
    evidence_bounds = chosen if (state == "ready" and chosen) else (
        bound_direct if (state == "candidate" and silence == "model_rule_disagreement" and bound_direct) else []
    )

    # 等待期间资料可能被撤出、替换，跟进可能被取消、暂停或修改：短事务内重新核对后再写入
    with conn:
        abandon = _followup_active(conn, followup) or _dependency_alive(conn, depends_final) or _scope_blocked_for_findings(conn, followup)
        if abandon is None and state == "ready" and chosen:
            recheck = evidence.verify_references(conn, [b["ref"] for b in chosen], None)
            re_items = recheck.get("items") or []
            if not re_items or any(it.get("state") != "current" for it in re_items):
                abandon = "evidence_unavailable"
        if abandon is not None:
            _invalidate_finding(conn, finding_id, abandon, now_ts)
            return {"outcome": "abandoned", "reason": abandon}
        conn.execute(
            """
            UPDATE pa_findings
            SET state = ?, silence_reason = ?, summary = ?, evidence_json = ?::jsonb, pending_json = ?::jsonb,
                model_json = ?::jsonb, depends_json = ?::jsonb, claimed_at = NULL,
                review_state = ?, review_attempts = ?, review_next_at = ?, review_error = ?, updated_at = ?
            WHERE finding_id = ? AND state = 'reviewing'
            """,
            (
                state,
                silence,
                summary,
                json.dumps(_evidence_payload(doc_name, evidence_bounds), ensure_ascii=False) if evidence_bounds else "[]",
                json.dumps({"items": pending[:5], "blockers": blockers} if state == "ready" else {}, ensure_ascii=False),
                json.dumps(model_out, ensure_ascii=False),
                json.dumps(depends_final, ensure_ascii=False),
                final_review,
                final_attempts,
                final_next_at,
                final_error,
                now_ts,
                finding_id,
            ),
        )
        if state == "ready" and complete and _completion_once(followup):
            _stop_followup(conn, fid, "resolved", "evidence_found", now_ts, touch_findings=False, resolved_by_finding_id=finding_id)
    return {"outcome": state, "finding_id": finding_id, "complete": bool(state == "ready" and complete)}


def _queue_pending_review(
    conn,
    *,
    followup_id: str,
    review_key: str,
    version: dict[str, Any],
    bound: list[dict[str, Any]],
    depends_base: dict[str, Any],
    now_ts: str,
) -> str | None:
    """持久化待复核的近似候选：不调用模型，仅占用稳定复核身份并进入等待队列。"""
    first = bound[0]
    reason = str(first.get("near_reason") or first["clause"].near_reason or "paraphrase_unconfirmed")
    family = reason.split(":", 1)[0]
    dep = {
        **depends_base,
        "heading": first["clause"].heading,
        "clause_hash": _clause_hash(first["clause"].text, first["clause"].heading),
    }
    summary = _SILENCE_TEXT.get(family, "候选未出卡。") + f"（{first['clause'].text[:60]}）"
    with conn:
        cur = conn.execute(
            """
            INSERT INTO pa_findings (
                finding_id, followup_id, dedup_key, review_key, state, review_state, review_attempts,
                silence_reason, summary, evidence_json, pending_json, model_json, depends_json,
                asset_id, version_id, observed_at, review_next_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'candidate', 'pending', 0, ?, ?, '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, ?::jsonb, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (followup_id, review_key) WHERE review_key IS NOT NULL DO NOTHING
            RETURNING finding_id
            """,
            (
                _uid("pafind"),
                followup_id,
                "review:" + review_key,
                review_key,
                reason,
                summary,
                json.dumps(dep, ensure_ascii=False),
                str(version["asset_id"]),
                str(version["version_id"]),
                str(version.get("available_at") or now_ts),
                now_ts,
                now_ts,
                now_ts,
            ),
        ).fetchone()
    return str(cur["finding_id"]) if cur else None


def _claim_review(
    conn,
    *,
    followup_id: str,
    review_key: str,
    version: dict[str, Any],
    depends: dict[str, Any],
    now_ts: str,
) -> str | None:
    """原子占用复核身份：已有结果（ready/candidate/invalidated）直接返回 None；崩溃遗留的 reviewing 可超时重占。"""
    stale_before = (datetime.fromisoformat(now_ts) - timedelta(seconds=STALE_CLAIM_S)).isoformat(timespec="microseconds")
    with conn:
        cur = conn.execute(
            """
            INSERT INTO pa_findings (
                finding_id, followup_id, dedup_key, review_key, state, review_state, claimed_at,
                summary, evidence_json, pending_json, model_json, depends_json,
                asset_id, version_id, observed_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'reviewing', 'reviewing', ?, '', '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, ?::jsonb, ?, ?, ?, ?, ?)
            ON CONFLICT (followup_id, review_key) WHERE review_key IS NOT NULL DO UPDATE
            SET state = 'reviewing', review_state = 'reviewing', claimed_at = EXCLUDED.claimed_at,
                review_next_at = NULL, review_error = NULL, updated_at = EXCLUDED.updated_at
            WHERE pa_findings.state = 'reviewing' AND pa_findings.claimed_at < ?
            RETURNING finding_id
            """,
            (
                _uid("pafind"),
                followup_id,
                "review:" + review_key,
                review_key,
                now_ts,
                json.dumps(depends, ensure_ascii=False),
                str(version["asset_id"]),
                str(version["version_id"]),
                str(version.get("available_at") or now_ts),
                now_ts,
                now_ts,
                stale_before,
            ),
        ).fetchone()
    return str(cur["finding_id"]) if cur else None


# ---------------------------------------------------------------- 游标、停止条件与批量运行


def get_state(conn) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM pa_followup_state WHERE singleton_id = 1").fetchone()
    if row is None:
        return {"enabled": True, "baseline_at": None, "paused_at": None, "last_run_at": None, "last_error": None}
    return {
        "enabled": bool(row["enabled"]),
        "baseline_at": row["baseline_at"],
        "paused_at": row["paused_at"],
        "last_run_at": row["last_run_at"],
        "last_error": row["last_error"],
    }


def status(conn) -> dict[str, Any]:
    """后台跟进状态与计数：供测试页与 5.4B 控制面读取。"""
    state = get_state(conn)
    counts = {
        r["status"]: int(r["cnt"])
        for r in conn.execute("SELECT status, COUNT(*) AS cnt FROM pa_followups GROUP BY status").fetchall()
    }
    finding_counts = {
        r["state"]: int(r["cnt"])
        for r in conn.execute("SELECT state, COUNT(*) AS cnt FROM pa_findings GROUP BY state").fetchall()
    }
    return {
        **state,
        "followups": {k: counts.get(k, 0) for k in ("active", "paused", "resolved", "cancelled", "expired")},
        "findings": {k: finding_counts.get(k, 0) for k in ("ready", "candidate", "reviewing", "resolved", "dismissed", "invalidated")},
    }


def update_settings(conn, req: FollowupSettingsRequest | bool) -> dict[str, Any]:
    enabled = req.enabled if isinstance(req, FollowupSettingsRequest) else bool(req)
    now = store.now_iso_us()
    with conn:
        conn.execute(
            """
            INSERT INTO pa_followup_state (singleton_id, enabled, baseline_at, paused_at, last_run_at, last_error, updated_at)
            VALUES (1, ?, ?, ?, NULL, NULL, ?)
            ON CONFLICT (singleton_id) DO UPDATE
            SET enabled = excluded.enabled, paused_at = excluded.paused_at, updated_at = excluded.updated_at
            """,
            (enabled, None, None if enabled else now, now),
        )
    return get_state(conn)


def _ensure_baseline(conn, now_ts: str) -> str:
    state = get_state(conn)
    if state["baseline_at"]:
        return str(state["baseline_at"])
    with conn:
        conn.execute(
            "UPDATE pa_followup_state SET baseline_at = ?, updated_at = ? WHERE singleton_id = 1",
            (now_ts, now_ts),
        )
    return now_ts


def _load_followup(conn, followup_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    return dict(row) if row else None


def _prepare(followup: dict[str, Any]) -> dict[str, Any]:
    must, cohorts = _expand_qualifiers(_json_list(followup["qualifiers_json"]))
    return {**followup, "_must": must, "_cohorts": cohorts}


def _stop_followup(
    conn,
    followup_id: str,
    status: str,
    reason: str,
    now_ts: str,
    *,
    touch_findings: bool = True,
    resolved_by_finding_id: str | None = None,
) -> None:
    """关停跟进。已解决：ready 结果保留为 resolved、候选记为 dismissed；取消 / 到期 / 范围失效：全部失效并清除派生正文。"""
    if _has_column(conn, "pa_followups", "resolved_by_finding_id"):
        conn.execute(
            "UPDATE pa_followups SET status = ?, stopped_reason = ?, resolved_at = ?, resolved_by_finding_id = ?,"
            " revision = revision + 1, updated_at = ? WHERE followup_id = ?",
            (status, reason, now_ts, resolved_by_finding_id if status == "resolved" else None, now_ts, followup_id),
        )
    else:
        conn.execute(
            "UPDATE pa_followups SET status = ?, stopped_reason = ?, resolved_at = ?, revision = revision + 1, updated_at = ? WHERE followup_id = ?",
            (status, reason, now_ts, now_ts, followup_id),
        )
    if not touch_findings:
        return
    rows = conn.execute(
        "SELECT finding_id, state FROM pa_findings WHERE followup_id = ? AND state IN ('ready', 'candidate', 'reviewing')",
        (followup_id,),
    ).fetchall()
    for r in rows:
        state = str(r["state"])
        if status == "resolved":
            if state == "ready":
                conn.execute("UPDATE pa_findings SET state = 'resolved', updated_at = ? WHERE finding_id = ?", (now_ts, r["finding_id"]))
            elif state == "candidate":
                conn.execute("UPDATE pa_findings SET state = 'dismissed', updated_at = ? WHERE finding_id = ?", (now_ts, r["finding_id"]))
            else:
                _invalidate_finding(conn, str(r["finding_id"]), reason, now_ts)
        else:
            _invalidate_finding(conn, str(r["finding_id"]), reason, now_ts)


def handle_task_deleted(conn, task_id: str) -> int:
    """任务被删除：关停引用该任务的跟进（显式限定任务范围或直接关联），旧结果失效，停止后续检索与送模。"""
    now = store.now_iso_us()
    rows = conn.execute(
        "SELECT followup_id FROM pa_followups WHERE (task_id = ? OR scope_task_id = ?) AND status IN ('active', 'paused')",
        (task_id, task_id),
    ).fetchall()
    for r in rows:
        _stop_followup(conn, str(r["followup_id"]), "cancelled", "task_deleted", now)
    return len(rows)


def reconcile_orphans(conn) -> dict[str, int]:
    """校正孤儿跟进：限定的任务已删除、知识库已失效时关停；崩溃遗留的 reviewing 由下次核对按超时重占。"""
    now = store.now_iso_us()
    stats = {"task_deleted": 0, "source_unavailable": 0, "scope_unspecified": 0}
    rows = conn.execute(
        "SELECT * FROM pa_followups WHERE status IN ('active', 'paused') AND scope_type IN ('task', 'source')"
    ).fetchall()
    with conn:
        for row in rows:
            _, blocked = _resolve_scope(conn, dict(row))
            if blocked and blocked in stats:
                _stop_followup(conn, str(row["followup_id"]), "cancelled", blocked, now)
                stats[blocked] += 1
    return stats


def _due_reached(followup: dict[str, Any], now_dt: datetime) -> bool:
    due = str(followup.get("due_at") or "").strip()
    if not due:
        return False
    try:
        due_dt = datetime.fromisoformat(due)
    except ValueError:
        return False
    if due_dt.tzinfo is None:
        due_dt = due_dt.astimezone()  # 不带时区的期限按本地时间理解
    return due_dt <= now_dt


def _process_versions(
    conn,
    *,
    followup: dict[str, Any],
    versions: list[dict[str, Any]],
    now_ts: str,
    now_dt: datetime,
    budget: resume_model.ResumeBudget | None,
    stats: dict[str, int],
    semantic_recall: bool = True,
) -> bool:
    """逐版本核对；返回是否已按一次性事项结束（之后不再核对剩余版本）。"""
    prepared = _prepare(followup)
    for version in versions:
        res = _check_version(
            conn,
            followup=prepared,
            version=version,
            now_ts=now_ts,
            now_dt=now_dt,
            budget=budget,
            semantic_recall=semantic_recall,
        )
        stats["versions"] += 1
        outcome = str(res.get("outcome") or "")
        stats[outcome if outcome in stats else "skipped"] += 1
        if res.get("complete") and _completion_once(prepared):
            return True
    return False


def _new_stats() -> dict[str, int]:
    return {"versions": 0, "ready": 0, "candidate": 0, "silent": 0, "duplicate": 0, "rebound": 0, "abandoned": 0, "skipped": 0}


_LOAD_VERSION_SQL = """
SELECT v.version_id, v.asset_id, v.hash, al.source_id, al.location_id, al.path, al.ext,
       al.selected_at, pa.created_at AS parsed_at, v.observed_at,
       GREATEST(v.observed_at, COALESCE(al.selected_at, ''), COALESCE(pa.created_at, '')) AS available_at
FROM content_versions v
JOIN asset_locations al ON al.asset_id = v.asset_id AND al.selected = 1 AND al.availability = 'AVAILABLE'
JOIN sources s ON s.source_id = al.source_id AND s.state = 'active'
JOIN parse_artifacts pa ON pa.version_id = v.version_id AND pa.state = 'ok' AND pa.parser_signature = ?
WHERE v.version_id = ? AND v.asset_id = ? AND v.is_current = 1 AND v.state = 'confirmed'
LIMIT 1
"""


def _load_version_for_review(conn, version_id: str, asset_id: str) -> dict[str, Any] | None:
    row = conn.execute(_LOAD_VERSION_SQL, (str(indexer.PARSER_SIGNATURE), version_id, asset_id)).fetchone()
    return dict(row) if row else None


def _version_gone_reason(conn, version_id: str, asset_id: str) -> str:
    row = conn.execute(
        "SELECT is_current, state FROM content_versions WHERE version_id = ? AND asset_id = ?",
        (version_id, asset_id),
    ).fetchone()
    if row is not None and int(row["is_current"] or 0) == 0:
        return "version_superseded"
    return "evidence_unavailable"


def _recover_stale_reviews(conn, now_ts: str, now_dt: datetime) -> None:
    """崩溃恢复：超时仍停留在 reviewing 的待复核项按有界次数回到等待队列或标记耗尽。"""
    stale_before = (now_dt - timedelta(seconds=STALE_CLAIM_S)).isoformat(timespec="microseconds")
    rows = conn.execute(
        "SELECT finding_id, review_attempts FROM pa_findings"
        " WHERE state = 'reviewing' AND review_state = 'reviewing' AND claimed_at IS NOT NULL AND claimed_at < ?",
        (stale_before,),
    ).fetchall()
    if not rows:
        return
    with conn:
        for r in rows:
            attempts = int(r["review_attempts"] or 0) + 1
            if attempts >= MAX_REVIEW_ATTEMPTS:
                conn.execute(
                    "UPDATE pa_findings SET state = 'candidate', review_state = 'exhausted', review_attempts = ?,"
                    " claimed_at = NULL, review_error = 'review_interrupted', review_next_at = NULL, updated_at = ?"
                    " WHERE finding_id = ? AND state = 'reviewing' AND review_state = 'reviewing'",
                    (attempts, now_ts, r["finding_id"]),
                )
            else:
                conn.execute(
                    "UPDATE pa_findings SET state = 'candidate', review_state = 'pending', review_attempts = ?,"
                    " claimed_at = NULL, review_error = 'review_interrupted', review_next_at = ?, updated_at = ?"
                    " WHERE finding_id = ? AND state = 'reviewing' AND review_state = 'reviewing'",
                    (attempts, now_ts, now_ts, r["finding_id"]),
                )


def _process_pending_reviews(
    conn,
    *,
    now_ts: str,
    now_dt: datetime,
    budget: resume_model.ResumeBudget | None,
    stats: dict[str, int],
    limit: int = PENDING_REVIEW_BATCH,
) -> None:
    """处理持久化的待复核近似候选：独立于正向游标与回看窗口，按等待时间公平续跑，受每轮模型预算约束。"""
    if budget is None:
        return
    _recover_stale_reviews(conn, now_ts, now_dt)
    rows = conn.execute(
        "SELECT finding_id, followup_id FROM pa_findings"
        " WHERE review_state = 'pending' AND state = 'candidate'"
        " AND (review_next_at IS NULL OR review_next_at <= ?)"
        " ORDER BY COALESCE(review_next_at, created_at) ASC, created_at ASC, finding_id ASC"
        " LIMIT ?",
        (now_ts, max(1, min(200, limit))),
    ).fetchall()
    for r in rows:
        finding = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (r["finding_id"],)).fetchone()
        if finding is None or str(finding["state"]) != "candidate" or str(finding["review_state"] or "") != "pending":
            continue
        fid = str(finding["followup_id"])
        finding_id = str(finding["finding_id"])
        followup = _load_followup(conn, fid)
        if followup is None:
            with conn:
                _invalidate_finding(conn, finding_id, "followup_cancelled", now_ts)
            stats["abandoned"] += 1
            continue
        status = str(followup["status"])
        if status == "paused":
            # 暂停只停止主动检查：待复核项保留，恢复后继续
            continue
        if status != "active":
            reason = str(followup.get("stopped_reason") or "followup_cancelled")
            if reason not in _SILENCE_TEXT:
                reason = "followup_cancelled"
            with conn:
                _invalidate_finding(conn, finding_id, reason, now_ts)
            stats["abandoned"] += 1
            continue
        if _due_reached(followup, now_dt):
            _expire_if_due(conn, followup, now_ts=now_ts, now_dt=now_dt)
            stats["abandoned"] += 1
            continue
        _, blocked = _resolve_scope(conn, followup)
        if blocked:
            with conn:
                _stop_followup(conn, fid, "cancelled", blocked, now_ts)
            stats["abandoned"] += 1
            continue
        dead = _dependency_alive(conn, _json_dict(followup.get("depends_json"))) or _dependency_alive(
            conn, _json_dict(finding["depends_json"])
        )
        if dead:
            with conn:
                _invalidate_finding(conn, finding_id, dead, now_ts)
            stats["abandoned"] += 1
            continue
        if not budget.can_call_model():
            break
        version = _load_version_for_review(conn, str(finding["version_id"]), str(finding["asset_id"]))
        if version is None:
            reason = _version_gone_reason(conn, str(finding["version_id"]), str(finding["asset_id"]))
            with conn:
                _invalidate_finding(conn, finding_id, reason, now_ts)
            stats["abandoned"] += 1
            continue
        res = _check_version(
            conn,
            followup=_prepare(followup),
            version=version,
            now_ts=now_ts,
            now_dt=now_dt,
            budget=budget,
            semantic_recall=True,
            resume_finding_id=finding_id,
        )
        outcome = str(res.get("outcome") or "")
        stats[outcome if outcome in stats else "skipped"] += 1


def run_once(
    conn,
    *,
    max_followups: int = DEFAULT_MAX_FOLLOWUPS,
    max_versions: int = DEFAULT_MAX_VERSIONS,
    use_model: bool = True,
    semantic_recall: bool = True,
    now: Callable[[], str] | None = None,
) -> dict[str, Any]:
    """后台一轮：先核对范围与停止条件，再按复合游标前向核对有限批次，并用独立预算做回看补查。"""
    state = get_state(conn)
    if not state["enabled"]:
        return {"paused": True, "followups": 0, **_new_stats()}
    now_ts = (now or store.now_iso_us)()
    now_dt = datetime.fromisoformat(now_ts)
    _ensure_baseline(conn, now_ts)
    budget = resume_model.ResumeBudget(
        total_s=MODEL_TOTAL_BUDGET_S, cutoff_s=MODEL_TOTAL_BUDGET_S - 2, max_model_calls=MODEL_MAX_CALLS_PER_RUN
    ) if use_model else None
    rows = conn.execute(
        """
        SELECT * FROM pa_followups
        WHERE status = 'active'
        ORDER BY COALESCE(last_checked_at, '') ASC, created_at ASC
        LIMIT ?
        """,
        (max(1, min(100, max_followups)),),
    ).fetchall()
    totals = {"followups": 0, "stopped": 0, **_new_stats()}
    for row in rows:
        followup = dict(row)
        fid = str(followup["followup_id"])
        # 显式限定的范围失效时阻断（不退化成全部资料），并关停跟进
        source_id, blocked = _resolve_scope(conn, followup)
        if blocked:
            with conn:
                _stop_followup(conn, fid, "cancelled", blocked, now_ts)
            totals["stopped"] += 1
            continue
        if _due_reached(followup, now_dt):
            _expire_if_due(conn, followup, now_ts=now_ts, now_dt=now_dt)
            totals["stopped"] += 1
            continue
        subject = str(followup["subject"] or "")
        cursor = _json_dict(followup.get("cursor_json"))
        after: tuple[str, str, str] | None
        if cursor.get("at"):
            after = (str(cursor["at"]), str(cursor.get("version_id") or ""), str(cursor.get("location_id") or ""))
        else:
            baseline = str(state.get("baseline_at") or followup["created_at"])
            after = (max(baseline, str(followup["created_at"])), "", "")
        stats = _new_stats()
        # 正向进度：严格位于游标之后，批次填满时游标推进到最后一项，下一轮继续
        forward = _available_versions(conn, after=after, limit=max_versions, source_id=source_id, subject=subject)
        stopped = _process_versions(
            conn, followup=followup, versions=forward, now_ts=now_ts, now_dt=now_dt, budget=budget, stats=stats,
            semantic_recall=semantic_recall,
        )
        new_cursor = _cursor_tuple(forward[-1]) if forward else after
        # 回看补查：覆盖游标之前最近 24 小时内“已观察但延迟确认”的版本，与正向分开计预算
        lookback_from = str(followup.get("lookback_at") or _shift_iso(new_cursor[0], -LOOKBACK_WINDOW_S))
        lookback_until = new_cursor[0]
        lookback = _available_versions(
            conn, after=(lookback_from, "", ""), until_at=lookback_until, limit=LOOKBACK_BATCH, source_id=source_id, subject=subject
        ) if (not stopped and lookback_from < lookback_until) else []
        if lookback:
            _process_versions(
                conn, followup=followup, versions=lookback, now_ts=now_ts, now_dt=now_dt, budget=budget, stats=stats,
                semantic_recall=semantic_recall,
            )
        lookback_next = _cursor_tuple(lookback[-1])[0] if len(lookback) >= LOOKBACK_BATCH else _shift_iso(lookback_until, -LOOKBACK_WINDOW_S)
        with conn:
            conn.execute(
                "UPDATE pa_followups SET cursor_json = ?::jsonb, checked_until = ?, lookback_at = ?, last_checked_at = ?, last_check_count = ?, updated_at = ? WHERE followup_id = ? AND status = 'active'",
                (
                    json.dumps({"at": new_cursor[0], "version_id": new_cursor[1], "location_id": new_cursor[2]}),
                    new_cursor[0],
                    lookback_next,
                    now_ts,
                    int(stats["versions"]),
                    now_ts,
                    fid,
                ),
            )
        totals["followups"] += 1
        for k in _new_stats():
            totals[k] += int(stats[k])
    # 已结束的一次性跟进：只对原发现做同资产新版重绑或失效，不重新开启全库搜索
    _reconcile_once_findings(conn, now_ts=now_ts, stats=totals)
    # 待复核近似候选：独立于游标与回看窗口续跑；预算不足或模型不可用时留待下一轮
    _process_pending_reviews(conn, now_ts=now_ts, now_dt=now_dt, budget=budget, stats=totals)
    with conn:
        conn.execute("UPDATE pa_followup_state SET last_run_at = ?, last_error = NULL, updated_at = ? WHERE singleton_id = 1", (now_ts, now_ts))
    return {"paused": False, **totals}


def _shift_iso(iso: str, seconds: float) -> str:
    try:
        return (datetime.fromisoformat(iso) + timedelta(seconds=seconds)).isoformat(timespec="microseconds")
    except ValueError:
        return iso


def record_error(store_path: str | None, exc: BaseException) -> None:
    """独立连接记录后台错误（不含堆栈与路径），供状态接口回看。"""
    try:
        conn = db.connect(store_path)
        try:
            with conn:
                conn.execute(
                    "UPDATE pa_followup_state SET last_error = ?, updated_at = ? WHERE singleton_id = 1",
                    (f"{type(exc).__name__}: {str(exc)[:160]}", store.now_iso_us()),
                )
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 创建 / 列表 / 状态


def _validate_scope(conn, req: CreateFollowupRequest) -> dict[str, Any]:
    depends: dict[str, Any] = {}
    if req.conversation_id:
        row = conn.execute("SELECT status FROM pa_conversations WHERE conversation_id = ?", (req.conversation_id,)).fetchone()
        if row is None or row["status"] != "active":
            raise PaError(404, "conversation_not_found", "原对话不存在或已删除，无法建立跟进")
        depends["conversation_id"] = req.conversation_id
        if req.message_id:
            mrow = conn.execute("SELECT message_id FROM pa_messages WHERE message_id = ? AND conversation_id = ?", (req.message_id, req.conversation_id)).fetchone()
            if mrow is None:
                raise PaError(404, "message_not_found", "原对话中找不到该条消息")
            depends["message_id"] = req.message_id
    if req.task_id:
        trow = conn.execute("SELECT source_id FROM pa_tasks WHERE task_id = ?", (req.task_id,)).fetchone()
        if trow is None:
            raise PaError(404, "task_not_found", "关联任务不存在")
        depends["task_id"] = req.task_id
    if req.scope_type == "task":
        # 显式限定任务范围却没有任务标识：阻断，避免空范围退化成全部资料
        if not req.task_id:
            raise PaError(422, "scope_required", "限定任务范围时必须提供 task_id")
    elif req.scope_type == "source":
        if not req.scope_source_id:
            raise PaError(422, "scope_required", "限定知识库范围时必须提供 scope_source_id")
        srow = conn.execute("SELECT state FROM sources WHERE source_id = ?", (req.scope_source_id,)).fetchone()
        if srow is None or srow["state"] != "active":
            raise PaError(409, "source_unavailable", "限定的知识库不存在或已停用")
    return {"depends": depends}


def _scope_fingerprint(req: CreateFollowupRequest) -> str:
    return f"{req.scope_type}|{req.scope_source_id or ''}|{req.task_id or ''}"


def _followup_conditions(req: CreateFollowupRequest, *, subject: str, gap: str) -> dict[str, Any]:
    """幂等键对应的完整条件指纹：条件被修改后不能悄悄返回旧跟进。"""
    return {
        "conversation_id": req.conversation_id or None,
        "message_id": req.message_id or None,
        "subject": subject,
        "gap_text": gap,
        "qualifiers": [q.strip() for q in req.qualifiers if q.strip()],
        "due_at": req.due_at or None,
        "completion": {"type": "evidence_found", "once": True, **(req.completion or {})},
        "scope": _scope_fingerprint(req),
    }


def _existing_conditions(row) -> dict[str, Any]:
    return {
        "conversation_id": row["conversation_id"] or None,
        "message_id": row["message_id"] or None,
        "subject": str(row["subject"] or ""),
        "gap_text": str(row["gap_text"] or ""),
        "qualifiers": [str(q).strip() for q in _json_list(row["qualifiers_json"]) if str(q).strip()],
        "due_at": row["due_at"] or None,
        "completion": _json_dict(row["completion_json"]),
        "scope": f"{row['scope_type']}|{row['scope_source_id'] or ''}|{row['task_id'] or ''}",
    }


def _check_idempotency(conn, idem: str, req: CreateFollowupRequest, *, subject: str, gap: str) -> dict[str, Any] | None:
    """同一幂等键：范围不同报范围冲突，条件不同报条件冲突，完全一致才复用旧跟进。"""
    row = conn.execute(
        "SELECT followup_id, conversation_id, message_id, task_id, gap_text, subject, qualifiers_json,"
        " completion_json, due_at, scope_type, scope_source_id FROM pa_followups WHERE idempotency_key = ?",
        (idem,),
    ).fetchone()
    if row is None:
        return None
    existing_scope = f"{row['scope_type']}|{row['scope_source_id'] or ''}|{row['task_id'] or ''}"
    if existing_scope != _scope_fingerprint(req):
        raise PaError(409, "idempotency_scope_conflict", "同一幂等键不能用于不同范围的跟进，请换一个幂等键")
    if _existing_conditions(row) != _followup_conditions(req, subject=subject, gap=gap):
        raise PaError(409, "idempotency_conflict", "跟进条件已修改，请使用新的幂等键重新建立跟进")
    return get_followup(conn, str(row["followup_id"]))


def create_followup(conn, req: CreateFollowupRequest, *, use_model: bool = False, semantic_recall: bool = True) -> dict[str, Any]:
    """建立跟进并立即做一次现状查询：已有答案直接随本次响应交付；超出首批的部分由后台按游标继续。"""
    check = _validate_scope(conn, req)
    now_ts = store.now_iso_us()
    now_dt = datetime.fromisoformat(now_ts)
    fid = _uid("pafu")
    subject = req.subject.strip()
    gap = req.gap_text.strip()
    scope_fp = _scope_fingerprint(req)
    conditions = _followup_conditions(req, subject=subject, gap=gap)
    idem = req.idempotency_key or _hash_key(
        req.conversation_id or "",
        req.message_id or "",
        subject,
        gap,
        scope_fp,
        json.dumps(conditions["qualifiers"], ensure_ascii=False),
        json.dumps(conditions["completion"], ensure_ascii=False, sort_keys=True),
        conditions["due_at"] or "",
    )
    if req.idempotency_key:
        replayed = _check_idempotency(conn, idem, req, subject=subject, gap=gap)
        if replayed is not None:
            return replayed
    _ensure_baseline(conn, now_ts)
    with conn:
        cur = conn.execute(
            """
            INSERT INTO pa_followups (
                followup_id, conversation_id, message_id, task_id, origin_kind, gap_text, question_text,
                subject, qualifiers_json, scope_type, scope_source_id, scope_task_id, source_object_json,
                start_ref_json, due_at, status, completion_json, reminder_json, depends_json,
                idempotency_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?::jsonb, NULL, ?, 'active', ?::jsonb, ?::jsonb, ?::jsonb, ?, ?, ?)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING followup_id
            """,
            (
                fid,
                req.conversation_id,
                req.message_id,
                req.task_id,
                "task" if req.task_id and not req.conversation_id else "conversation_gap",
                gap,
                req.question_text,
                subject,
                json.dumps(conditions["qualifiers"], ensure_ascii=False),
                req.scope_type,
                req.scope_source_id,
                req.task_id,
                json.dumps({"kind": "conversation_gap" if req.conversation_id else "task", "revision": 1}, ensure_ascii=False),
                req.due_at,
                json.dumps(conditions["completion"], ensure_ascii=False),
                json.dumps(req.reminder or {}, ensure_ascii=False),
                json.dumps(check["depends"], ensure_ascii=False),
                idem,
                now_ts,
                now_ts,
            ),
        ).fetchone()
    if cur is None:
        replayed = _check_idempotency(conn, idem, req, subject=subject, gap=gap)
        if replayed is not None:
            return replayed
        existing = conn.execute("SELECT followup_id FROM pa_followups WHERE idempotency_key = ?", (idem,)).fetchone()
        return get_followup(conn, str(existing["followup_id"]))
    followup = _load_followup(conn, fid) or {}
    # 现状查询：从最早可用版本起按有限批次核对（主体预筛），结果直接随响应返回；未处理部分由后台继续
    budget = resume_model.ResumeBudget(total_s=MODEL_TOTAL_BUDGET_S, cutoff_s=MODEL_TOTAL_BUDGET_S - 2, max_model_calls=1) if use_model else None
    source_id, blocked = _resolve_scope(conn, followup)
    stats = _new_stats()
    if blocked:
        with conn:
            _stop_followup(conn, fid, "cancelled", blocked, now_ts)
    else:
        versions = _available_versions(conn, after=("", "", ""), limit=INITIAL_BATCH, source_id=source_id, subject=subject)
        _process_versions(
            conn, followup=followup, versions=versions, now_ts=now_ts, now_dt=now_dt, budget=budget, stats=stats,
            semantic_recall=semantic_recall,
        )
        last = _cursor_tuple(versions[-1]) if versions else (now_ts, "", "")
        with conn:
            conn.execute(
                "UPDATE pa_followups SET cursor_json = ?::jsonb, checked_until = ?, lookback_at = ?, last_checked_at = ?, last_check_count = ?, updated_at = ? WHERE followup_id = ? AND status = 'active'",
                (
                    json.dumps({"at": last[0], "version_id": last[1], "location_id": last[2]}),
                    last[0],
                    _shift_iso(last[0], -LOOKBACK_WINDOW_S),
                    now_ts,
                    int(stats["versions"]),
                    now_ts,
                    fid,
                ),
            )
    if not blocked:
        _expire_if_due(conn, followup, now_ts=now_ts, now_dt=now_dt)
    detail = get_followup(conn, fid)
    detail["initial_check"] = {**stats, "pending_versions": len(versions) >= INITIAL_BATCH if not blocked else 0}
    return detail


def _expire_if_due(conn, followup: dict[str, Any], *, now_ts: str, now_dt: datetime) -> bool:
    """期限已到：已有无阻塞条件的完整依据则按“找到材料”结束，否则按到期结束并停止后续检索。"""
    if not _due_reached(followup, now_dt):
        return False
    fid = str(followup["followup_id"])
    rows = conn.execute(
        "SELECT finding_id, pending_json FROM pa_findings WHERE followup_id = ? AND state IN ('ready', 'resolved')"
        " AND COALESCE(feedback, '') != 'wrong_link' ORDER BY created_at ASC",
        (fid,),
    ).fetchall()
    complete_id = next((str(r["finding_id"]) for r in rows if not _finding_blockers(r["pending_json"])), None)
    with conn:
        if complete_id:
            _stop_followup(conn, fid, "resolved", "evidence_found", now_ts, touch_findings=False, resolved_by_finding_id=complete_id)
        else:
            _stop_followup(conn, fid, "expired", "due", now_ts)
    return True


def _project_followup(conn, row) -> dict[str, Any]:
    counts = conn.execute(
        "SELECT state, COUNT(*) AS cnt FROM pa_findings WHERE followup_id = ? GROUP BY state",
        (row["followup_id"],),
    ).fetchall()
    ready = next((int(c["cnt"]) for c in counts if c["state"] == "ready"), 0)
    return {
        "followup_id": row["followup_id"],
        "conversation_id": row["conversation_id"],
        "message_id": row["message_id"],
        "task_id": row["task_id"],
        "origin_kind": row["origin_kind"],
        "gap_text": row["gap_text"],
        "question_text": row["question_text"],
        "subject": row["subject"],
        "qualifiers": _json_list(row["qualifiers_json"]),
        "scope_type": row["scope_type"],
        "scope_source_id": row["scope_source_id"],
        "due_at": row["due_at"],
        "status": row["status"],
        "stopped_reason": row["stopped_reason"] if "stopped_reason" in row.keys() else None,
        "resolved_by_finding_id": row["resolved_by_finding_id"] if "resolved_by_finding_id" in row.keys() else None,
        "completion": _json_dict(row["completion_json"]),
        "reminder": _json_dict(row["reminder_json"]),
        "depends": _json_dict(row["depends_json"]),
        "revision": int(row["revision"]),
        "checked_until": row["checked_until"],
        "last_checked_at": row["last_checked_at"],
        "last_check_count": int(row["last_check_count"]),
        "ready_findings": ready,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }


def list_followups(conn, *, status: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    where = "WHERE status = ?" if status else ""
    params: list[Any] = [status] if status else []
    total = conn.execute(f"SELECT COUNT(*) AS cnt FROM pa_followups {where}", tuple(params)).fetchone()["cnt"]
    rows = conn.execute(
        f"SELECT * FROM pa_followups {where} ORDER BY COALESCE(resolved_at, updated_at) DESC, created_at DESC LIMIT ? OFFSET ?",
        (*params, max(1, min(100, limit)), max(0, offset)),
    ).fetchall()
    return {"items": [_project_followup(conn, r) for r in rows], "total": int(total), "state": get_state(conn)}


def get_followup(conn, followup_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    if row is None:
        raise PaError(404, "followup_not_found", "跟进不存在或已随原对话删除")
    detail = _project_followup(conn, row)
    detail["findings"] = list_findings(conn, followup_id=followup_id, include_candidates=True)["items"]
    return detail


def set_followup_status(conn, followup_id: str, status: str, *, stopped_reason: str | None = None) -> dict[str, Any]:
    if status not in ("active", "paused", "resolved", "cancelled"):
        raise PaError(422, "invalid_status", "不支持的跟进状态")
    now = store.now_iso_us()
    row = conn.execute("SELECT status FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    if row is None:
        raise PaError(404, "followup_not_found", "跟进不存在或已随原对话删除")
    with conn:
        if status in ("resolved", "cancelled"):
            _stop_followup(conn, followup_id, status, stopped_reason or ("user_resolved" if status == "resolved" else "user_cancelled"), now)
        else:
            conn.execute(
                "UPDATE pa_followups SET status = ?, stopped_reason = ?, resolved_at = NULL, resolved_by_finding_id = NULL,"
                " revision = revision + 1, updated_at = ? WHERE followup_id = ?",
                (status, stopped_reason, now, followup_id),
            )
            if status == "paused":
                rows = conn.execute(
                    "SELECT finding_id FROM pa_findings WHERE followup_id = ? AND state = 'reviewing'", (followup_id,)
                ).fetchall()
                for r in rows:
                    _invalidate_finding(conn, str(r["finding_id"]), "followup_paused", now)
    return get_followup(conn, followup_id)


def _project_finding(row) -> dict[str, Any]:
    ev = _json_list(row["evidence_json"])
    blockers = _finding_blockers(row["pending_json"])
    keys = row.keys() if hasattr(row, "keys") else ()
    state = str(row["state"])
    review_state = row["review_state"] if "review_state" in keys else None
    review_error = row["review_error"] if "review_error" in keys else None
    review_attempts = int((row["review_attempts"] if "review_attempts" in keys else 0) or 0)
    review_next_at = row["review_next_at"] if "review_next_at" in keys else None
    model_obj = _json_dict(row["model_json"])
    pending_reason: str | None = None
    can_retry = False
    if state == "candidate":
        if review_state in ("pending", "reviewing"):
            pending_reason = "模型复核排队中，结果出来前先标为待核实。"
        elif review_state == "exhausted":
            pending_reason = "模型复核未完成，近似材料保留待核实，可稍后重试。"
            can_retry = True
        elif review_state == "legacy":
            if "agreed" not in model_obj:
                pending_reason = "该记录来自旧版本，未确认模型是否已完成复核，可单项重试。"
                can_retry = True
        elif review_state is None and "review_key" in keys and row["review_key"] and "agreed" not in model_obj:
            pending_reason = "该记录来自旧版本，未确认模型是否已完成复核，可单项重试。"
            can_retry = True
    return {
        "finding_id": row["finding_id"],
        "followup_id": row["followup_id"],
        "state": state,
        "prev_state": row["prev_state"] if "prev_state" in keys else None,
        "silence_reason": row["silence_reason"],
        "summary": row["summary"],
        "evidence": [
            {
                "ref": e.get("ref"),
                "doc_name": e.get("doc_name"),
                "excerpt": e.get("excerpt"),
                "page": e.get("page"),
                "sheet": e.get("sheet"),
                "heading": e.get("heading"),
                "snippet": e.get("snippet"),
            }
            for e in ev
        ],
        "pending": _json_dict(row["pending_json"]).get("items", []),
        "blockers": blockers,
        "provisional": bool(blockers),
        "model": model_obj,
        "depends": _json_dict(row["depends_json"]),
        "version_id": row["version_id"],
        "observed_at": row["observed_at"],
        "feedback": row["feedback"],
        "review_state": review_state,
        "review_attempts": review_attempts,
        "review_error": review_error,
        "review_next_at": review_next_at,
        "pending_reason": pending_reason,
        "can_retry": can_retry,
        "seen_at": row["seen_at"] if "seen_at" in keys else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _refresh_finding(conn, r, *, include_candidates: bool, now: str) -> dict[str, Any] | None:
    """统一失效投影：回放、详情、候选、反馈与已解决条目都先复核依赖与引用；失效后只保留原因与身份。"""
    state = str(r["state"])
    if state == "invalidated":
        return _project_finding(r) if include_candidates else None
    if state == "reviewing":
        return _project_finding(r) if include_candidates else None
    dead = _dependency_alive(conn, _json_dict(r["depends_json"])) or _followup_scope_dead(conn, str(r["followup_id"]))
    ev = _json_list(r["evidence_json"])
    if dead is None and ev:
        ref_entries = [e for e in ev if e.get("ref")]
        verdict = evidence.verify_references(conn, [clean_ref_dict(e["ref"]) for e in ref_entries], None)
        vitems = verdict.get("items") or []
        if len(vitems) != len(ref_entries) or any(it.get("state") != "current" for it in vitems):
            # 区分“原件出了新版”与“撤出/删除等不可用”：前者可由新版换版重绑恢复，后者保持失效
            superseded = bool(vitems) and len(vitems) == len(ref_entries) and all(
                it.get("state") == "changed" and it.get("reason") == "version_changed" for it in vitems
            )
            dead = "version_superseded" if superseded else "evidence_unavailable"
        else:
            for e, it in zip(ref_entries, vitems):
                e["snippet"] = it.get("snippet")
            r = dict(r)
            r["evidence_json"] = json.dumps(ev, ensure_ascii=False)
    if dead is not None:
        with conn:
            _invalidate_finding(conn, str(r["finding_id"]), dead, now)
        r = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (r["finding_id"],)).fetchone()
        return _project_finding(r) if include_candidates else None
    return _project_finding(r)


def _followup_scope_dead(conn, followup_id: str) -> str | None:
    row = conn.execute("SELECT scope_type, scope_source_id, scope_task_id, task_id, status FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    if row is None:
        return "followup_cancelled"
    _, blocked = _resolve_scope(conn, dict(row))
    return blocked


def list_findings(
    conn,
    *,
    followup_id: str | None = None,
    state: str | None = None,
    include_candidates: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    """列表回放前重新验源：旧版被替代、资料撤出、对话/记忆/任务被删或范围失效时，使发现失效且不再返回。"""
    where = ["1 = 1"]
    params: list[Any] = []
    if followup_id:
        where.append("followup_id = ?")
        params.append(followup_id)
    if state:
        where.append("state = ?")
        params.append(state)
    elif not include_candidates:
        where.append("state = 'ready'")
    rows = conn.execute(
        f"SELECT * FROM pa_findings WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT ?",
        (*params, max(1, min(200, limit))),
    ).fetchall()
    now = store.now_iso_us()
    items: list[dict[str, Any]] = []
    for r in rows:
        projected = _refresh_finding(conn, r, include_candidates=include_candidates, now=now)
        if projected is not None:
            items.append(projected)
    return {"items": items, "checked_at": now}


_LEGACY_BLOCKER_MARKERS = (
    ("已过期", "expired_quote"),
    ("未标明适用轮次", "round_unconfirmed"),
    ("否定表述", "negated_statement"),
    ("处理动作是", "action_mismatch"),
)


def _infer_blockers(pending_json: Any) -> list[str]:
    """兼容 v19：旧记录的 pending_json 只有文字条目，没有 blockers 字段时按文字含义还原阻塞码。"""
    d = _json_dict(pending_json)
    if isinstance(d.get("blockers"), list):
        return [str(x) for x in d["blockers"]]
    items = [str(x) for x in (d.get("items") or [])]
    found: list[str] = []
    for item in items:
        for marker, code in _LEGACY_BLOCKER_MARKERS:
            if marker in item and code not in found:
                found.append(code)
    return found


def _legacy_blockers(pending_json: Any) -> list[str]:
    return _infer_blockers(pending_json)


def _restore_after_wrong_link(conn, finding_row, now_ts: str) -> bool:
    """用户否定“自动结束的唯一依据”后，恢复仍在有效期、范围与依赖有效的跟进。终态与重复反馈保持幂等。"""
    fid = str(finding_row["followup_id"])
    finding_id = str(finding_row["finding_id"])
    fu = conn.execute("SELECT * FROM pa_followups WHERE followup_id = ?", (fid,)).fetchone()
    if fu is None:
        return False
    if fu["status"] != "resolved" or fu["stopped_reason"] != "evidence_found":
        return False
    resolved_by = fu["resolved_by_finding_id"] if "resolved_by_finding_id" in fu.keys() else None
    if resolved_by and str(resolved_by) != finding_id:
        return False
    if _due_reached(dict(fu), datetime.fromisoformat(now_ts)):
        return False
    if _resolve_scope(conn, dict(fu))[1] is not None:
        return False
    if _dependency_alive(conn, _json_dict(fu["depends_json"])) is not None:
        return False
    if _has_complete_evidence(conn, fid, exclude_finding_id=finding_id):
        return False
    conn.execute(
        "UPDATE pa_followups SET status = 'active', stopped_reason = NULL, resolved_at = NULL, resolved_by_finding_id = NULL,"
        " revision = revision + 1, updated_at = ? WHERE followup_id = ?",
        (now_ts, fid),
    )
    return True


def compat_v19_records(conn) -> dict[str, int]:
    """Schema v19 -> v20 兼容：核对旧的自动结束记录（原因与反馈）。

    - 因被否定关联的唯一依据而自动结束的 → 恢复检查；
    - 只凭带阻塞条件的发现（过期报价、未标轮次、否定表述等）自动结束的 → 恢复继续等待；
    - 用户主动结束、取消、到期、删除任务的记录保持终态；
    - 无法判断意图或多条并存的旧记录不自动改状态，留待核实。
    """
    now = store.now_iso_us()
    now_dt = datetime.fromisoformat(now)
    stats = {"auto_linked": 0, "restored_premature": 0, "restored_wrong_link": 0, "left_for_review": 0}
    rows = conn.execute(
        "SELECT * FROM pa_followups WHERE status = 'resolved' AND stopped_reason = 'evidence_found' AND resolved_by_finding_id IS NULL"
    ).fetchall()
    with conn:
        for row in rows:
            fid = str(row["followup_id"])
            frows = conn.execute("SELECT * FROM pa_findings WHERE followup_id = ? ORDER BY created_at", (fid,)).fetchall()
            for f in frows:
                if f["state"] in ("ready", "resolved") and f["feedback"] != "wrong_link":
                    inferred = _infer_blockers(f["pending_json"])
                    if inferred and not _json_dict(f["pending_json"]).get("blockers"):
                        d = _json_dict(f["pending_json"])
                        d["blockers"] = inferred
                        conn.execute(
                            "UPDATE pa_findings SET pending_json = ?::jsonb WHERE finding_id = ?",
                            (json.dumps(d, ensure_ascii=False), f["finding_id"]),
                        )
            wrong = [f for f in frows if f["feedback"] == "wrong_link"]
            evidence_rows = [f for f in frows if f["state"] in ("ready", "resolved") and f["feedback"] != "wrong_link"]
            complete_rows = [f for f in evidence_rows if not _legacy_blockers(f["pending_json"])]
            if wrong and not complete_rows:
                if (
                    not _due_reached(dict(row), now_dt)
                    and _resolve_scope(conn, dict(row))[1] is None
                    and _dependency_alive(conn, _json_dict(row["depends_json"])) is None
                ):
                    conn.execute(
                        "UPDATE pa_followups SET status = 'active', stopped_reason = NULL, resolved_at = NULL,"
                        " resolved_by_finding_id = NULL, revision = revision + 1, updated_at = ? WHERE followup_id = ?",
                        (now, fid),
                    )
                    stats["restored_wrong_link"] += 1
                else:
                    stats["left_for_review"] += 1
                continue
            if evidence_rows and not complete_rows:
                conn.execute(
                    "UPDATE pa_followups SET status = 'active', stopped_reason = NULL, resolved_at = NULL,"
                    " resolved_by_finding_id = NULL, revision = revision + 1, updated_at = ? WHERE followup_id = ?",
                    (now, fid),
                )
                stats["restored_premature"] += 1
                continue
            if len(complete_rows) == 1:
                conn.execute(
                    "UPDATE pa_followups SET resolved_by_finding_id = ? WHERE followup_id = ?",
                    (complete_rows[0]["finding_id"], fid),
                )
                stats["auto_linked"] += 1
                continue
            stats["left_for_review"] += 1
    if any(stats.values()):
        store.log_event(
            conn, "pa_v20_followup_compat", None,
            detail=",".join(f"{k}={v}" for k, v in stats.items()), outcome="ok",
        )
    return stats


def compat_v20_records(conn) -> dict[str, int]:
    """Schema v20 -> v21 兼容：旧 v20 的候选无法确认是否已付费复核，避免批量重发；标记为 legacy，由用户单项重试。"""
    now = store.now_iso_us()
    rows = conn.execute(
        "SELECT finding_id FROM pa_findings WHERE review_state IS NULL AND state = 'candidate' AND review_key IS NOT NULL"
    ).fetchall()
    with conn:
        for r in rows:
            conn.execute(
                "UPDATE pa_findings SET review_state = 'legacy', updated_at = ? WHERE finding_id = ? AND review_state IS NULL",
                (now, r["finding_id"]),
            )
    stats = {"legacy_marked": len(rows), "auto_requeued": 0}
    if rows:
        store.log_event(
            conn, "pa_v21_followup_review_compat", None,
            detail=f"legacy_marked={stats['legacy_marked']},auto_requeued=0", outcome="ok",
        )
    return stats


def retry_finding(conn, finding_id: str) -> dict[str, Any]:
    """用户单项重试：把旧版本未确认、重试耗尽或模型拒绝的待核实候选重新放回等待队列。"""
    now = store.now_iso_us()
    row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    if row is None:
        raise PaError(404, "finding_not_found", "发现不存在")
    if str(row["state"]) != "candidate":
        raise PaError(409, "finding_not_retryable", "只有待核实的内部候选可以重试复核")
    fu = conn.execute("SELECT status FROM pa_followups WHERE followup_id = ?", (row["followup_id"],)).fetchone()
    if fu is None or fu["status"] != "active":
        raise PaError(409, "followup_not_active", "跟进已结束或暂停，无法重试复核")
    review_state = str(row["review_state"] or "")
    if review_state in ("pending", "reviewing"):
        return _project_finding(row)
    with conn:
        conn.execute(
            "UPDATE pa_findings SET review_state = 'pending', review_attempts = 0, review_error = NULL,"
            " review_next_at = ?, claimed_at = NULL, updated_at = ? WHERE finding_id = ? AND state = 'candidate'",
            (now, now, finding_id),
        )
    return _project_finding(conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone())


def feedback_finding(conn, finding_id: str, req: FollowupFeedbackRequest) -> dict[str, Any]:
    now = store.now_iso_us()
    row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    if row is None:
        raise PaError(404, "finding_not_found", "发现不存在")
    projected = _refresh_finding(conn, row, include_candidates=True, now=now)
    if projected is None or projected["state"] == "invalidated":
        return projected or _project_finding(row)
    new_state = {"resolved": "resolved", "dismissed": "dismissed", "wrong_link": "dismissed"}[req.feedback]
    row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    if row["state"] == new_state and row["feedback"] == req.feedback:
        # 重复反馈幂等：不改状态、不重复恢复跟进
        return _project_finding(row)
    with conn:
        conn.execute(
            "UPDATE pa_findings SET state = ?, feedback = ?, seen_at = COALESCE(seen_at, ?), updated_at = ? WHERE finding_id = ?",
            (new_state, req.feedback, now, now, finding_id),
        )
        if req.feedback == "resolved":
            # 用户已解决：一次性事项随之结束；持续关注（once=false）的跟进保持 active
            fu = conn.execute("SELECT completion_json FROM pa_followups WHERE followup_id = ?", (row["followup_id"],)).fetchone()
            if fu is not None and _completion_once({"completion_json": fu["completion_json"]}):
                # 一次性目标明确解决时，一并清除已被新结果取代的历史材料未读（旧材料仍可展开）
                conn.execute(
                    "UPDATE pa_findings SET seen_at = COALESCE(seen_at, ?) WHERE followup_id = ?"
                    " AND state IN ('ready', 'resolved') AND COALESCE(feedback, '') != 'wrong_link'",
                    (now, row["followup_id"]),
                )
                _stop_followup(conn, str(row["followup_id"]), "resolved", "user_resolved", now, touch_findings=False)
        elif req.feedback == "wrong_link":
            _restore_after_wrong_link(conn, row, now)
    return _project_finding(conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone())


def conversation_followup_counts(conn, conversation_id: str) -> dict[str, int]:
    """删除对话预览用：列出会受影响的跟进数量。"""
    rows = conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM pa_followups WHERE conversation_id = ? GROUP BY status", (conversation_id,)
    ).fetchall()
    counts = {str(r["status"]): int(r["cnt"]) for r in rows}
    return {"total": sum(counts.values()), "active": counts.get("active", 0) + counts.get("paused", 0)}


# ---------------------------------------------------------------- Beta 5.4B 应用内跟进接口


def suggest_followup(req: SuggestFollowupRequest) -> dict[str, Any]:
    """根据“等什么”文本自动建议对象与限定条件，用户可改。"""
    suggested = suggest_from_text(req.text)
    return {
        "text": req.text,
        "subject": suggested["subject"],
        "qualifiers": suggested["qualifiers"],
        "example": "星桥研究第一轮的样本排除标准",
    }


def mark_followup_seen(conn, followup_id: str) -> dict[str, Any]:
    """“看过”独立语义：清除该跟进目标下当前可交付发现的未读标记，不改状态、不结束跟进。"""
    row = conn.execute("SELECT followup_id FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    if row is None:
        raise PaError(404, "followup_not_found", "跟进不存在或已随原对话删除")
    now = store.now_iso_us()
    rows = conn.execute(
        "SELECT * FROM pa_findings WHERE followup_id = ? AND state IN ('ready', 'resolved')"
        " AND COALESCE(feedback, '') != 'wrong_link' AND seen_at IS NULL",
        (followup_id,),
    ).fetchall()
    marked = 0
    for r in rows:
        proj = _refresh_finding(conn, r, include_candidates=False, now=now)
        if proj is None or proj.get("state") not in ("ready", "resolved"):
            continue
        with conn:
            cur = conn.execute(
                "UPDATE pa_findings SET seen_at = ? WHERE finding_id = ? AND seen_at IS NULL RETURNING finding_id",
                (now, r["finding_id"]),
            ).fetchone()
        if cur is not None:
            marked += 1
    remaining = conn.execute(
        "SELECT COUNT(*) AS n FROM pa_findings WHERE followup_id = ? AND state IN ('ready', 'resolved')"
        " AND COALESCE(feedback, '') != 'wrong_link' AND seen_at IS NULL",
        (followup_id,),
    ).fetchone()
    return {"followup_id": followup_id, "marked": marked, "unread_count": int(remaining["n"]) if remaining else 0}


def verify_finding_evidence(conn, finding_id: str, index: int) -> dict[str, Any]:
    """“查看原文”前按发现 ID 与证据序号复核：绑定原资产/版本/片段，失效则立即清除摘录。"""
    now = store.now_iso_us()
    row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    if row is None:
        raise PaError(404, "finding_not_found", "发现不存在或已失效")
    if str(row["state"]) not in ("ready", "resolved"):
        reason = str(row["silence_reason"] or ("wrong_link" if str(row["feedback"] or "") == "wrong_link" else "evidence_unavailable"))
        return {
            "checked_at": now,
            "finding_id": finding_id,
            "evidence_index": index,
            "state": "unavailable",
            "reason": reason,
            "notice": _SILENCE_TEXT.get(reason.split(":", 1)[0], "原依据已不可用（原件撤出、替换或引用失效）。"),
            "path": None,
            "snippet": None,
            "name": None,
            "current_name": None,
            "ref": None,
            "finding_state": str(row["state"]),
            "followup_status": None,
        }
    refreshed = _refresh_finding(conn, row, include_candidates=True, now=now)
    if refreshed is None or refreshed.get("state") not in ("ready", "resolved"):
        reason = str((refreshed or {}).get("silence_reason") or "evidence_unavailable")
        return {
            "checked_at": now,
            "finding_id": finding_id,
            "evidence_index": index,
            "state": "unavailable",
            "reason": reason,
            "notice": _SILENCE_TEXT.get(reason.split(":", 1)[0], "原依据已不可用（原件撤出、替换或引用失效）。"),
            "path": None,
            "snippet": None,
            "name": None,
            "current_name": None,
            "ref": None,
            "finding_state": (refreshed or {}).get("state") or "invalidated",
            "followup_status": None,
        }
    ev_items = refreshed.get("evidence") or []
    if index < 0 or index >= len(ev_items):
        raise PaError(404, "evidence_not_found", "该发现的原文位置不存在")
    ev = ev_items[index]
    if not ev.get("ref"):
        raise PaError(404, "evidence_not_found", "该发现的原文位置不存在")
    ref = clean_ref_dict(ev["ref"])
    fu_row = conn.execute(
        "SELECT status, scope_type, scope_source_id FROM pa_followups WHERE followup_id = ?", (row["followup_id"],)
    ).fetchone()
    scope_sid = str(fu_row["scope_source_id"]) if fu_row is not None and fu_row["scope_type"] == "source" and fu_row["scope_source_id"] else None
    rev = evidence.verify_references(conn, [ref], scope_sid)
    items = rev.get("items") or []
    if len(items) != 1 or str(items[0].get("state") or "") != "current":
        reason = "evidence_unavailable"
        if len(items) == 1 and items[0].get("state") == "changed" and items[0].get("reason") == "version_changed":
            reason = "version_superseded"
        with conn:
            _invalidate_finding(conn, finding_id, reason, now)
        v_state = str(items[0].get("state")) if len(items) == 1 else "unavailable"
        return {
            "checked_at": now,
            "finding_id": finding_id,
            "evidence_index": index,
            "state": v_state,
            "reason": reason,
            "notice": _SILENCE_TEXT.get(reason, "原依据已不可用（原件撤出、替换或引用失效）。"),
            "path": None,
            "snippet": None,
            "name": ev.get("doc_name"),
            "current_name": None,
            "ref": ref,
            "finding_state": "invalidated",
            "followup_status": fu_row["status"] if fu_row is not None else None,
        }
    it = items[0]
    return {
        "checked_at": now,
        "finding_id": finding_id,
        "evidence_index": index,
        "state": "current",
        "reason": None,
        "notice": None,
        "name": it.get("name") or ev.get("doc_name"),
        "current_name": it.get("current_name") or ev.get("doc_name"),
        "ext": it.get("ext"),
        "path": it.get("path"),
        "page": it.get("page") if it.get("page") is not None else ev.get("page"),
        "sheet": it.get("sheet") if it.get("sheet") is not None else ev.get("sheet"),
        "snippet": it.get("snippet") or ev.get("snippet") or ev.get("excerpt"),
        "ref": ref,
        "finding_state": refreshed.get("state"),
        "followup_status": fu_row["status"] if fu_row is not None else None,
    }


def _encode_cursor(offset: int) -> str:
    raw = json.dumps({"offset": int(offset)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        offset = int(data["offset"])
        if offset < 0:
            raise ValueError
        return offset
    except Exception as exc:  # noqa: BLE001
        raise PaError(422, "invalid_cursor", "列表游标无效，请重新加载") from exc


def _card_finding(proj: dict[str, Any]) -> dict[str, Any]:
    out = dict(proj)
    out["evidence"] = [
        {**e, "finding_id": proj["finding_id"], "evidence_index": idx}
        for idx, e in enumerate(proj.get("evidence") or [])
    ]
    return out


def _followup_display_title(subject: str, qualifiers: list[Any], gap_text: str) -> str:
    quals = " ".join(str(q).strip() for q in qualifiers if str(q).strip())
    if subject and quals:
        return f"{subject} · {quals}"
    return subject or quals or (gap_text or "跟进")[:40]


def _build_followup_card(conn, row, *, now: str) -> dict[str, Any]:
    keys = row.keys()
    fid = str(row["followup_id"])
    status = str(row["status"])
    stopped_reason = row["stopped_reason"] if "stopped_reason" in keys else None
    resolved_by = str(row["resolved_by_finding_id"] or "") if "resolved_by_finding_id" in keys else ""
    frows = conn.execute("SELECT * FROM pa_findings WHERE followup_id = ? ORDER BY created_at DESC", (fid,)).fetchall()
    had_wrong_link = any(str(fr["feedback"] or "") == "wrong_link" for fr in frows)
    visible: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for fr in frows:
        st = str(fr["state"])
        if st in ("ready", "resolved"):
            proj = _refresh_finding(conn, fr, include_candidates=False, now=now)
            if proj is None or proj.get("state") not in ("ready", "resolved"):
                continue
            if proj.get("feedback") == "wrong_link":
                continue
            visible.append(_card_finding(proj))
        elif st == "candidate":
            candidates.append(_card_finding(_project_finding(fr)))
    # 排序：被自动结束关联的完整依据优先，其次完整依据优先于带条件的暂定发现，最后按更新时间
    ordered = sorted(visible, key=lambda f: f.get("updated_at") or "", reverse=True)
    ordered.sort(key=lambda f: (0 if str(f["finding_id"]) == resolved_by else 1, 0 if not f.get("provisional") else 1))
    primary = ordered[0] if ordered else None
    others = ordered[1:]
    primary_complete = bool(primary is not None and not primary.get("provisional"))
    pending_candidates = [c for c in candidates if c.get("pending_reason")]
    pending_candidate = pending_candidates[0] if pending_candidates else None
    unread_count = sum(1 for f in visible if not f.get("seen_at"))

    if status == "paused":
        card_state, status_label = "paused", "已暂停"
    elif status == "cancelled":
        card_state, status_label = "cancelled", "已取消"
    elif status == "expired":
        card_state, status_label = "expired", "已到期"
    elif status == "resolved":
        if str(stopped_reason or "") == "user_resolved":
            card_state, status_label = "resolved", "已解决"
        elif primary_complete or (str(stopped_reason or "") == "evidence_found" and primary is not None):
            card_state, status_label = "found", "已找到"
        elif str(stopped_reason or "") == "evidence_found":
            card_state, status_label = "resolved", "原依据已失效"
        else:
            card_state, status_label = "resolved", "已解决"
    else:
        if primary_complete:
            card_state, status_label = "found", "已找到"
        elif visible:
            card_state, status_label = "following", "仍在跟进"
        elif pending_candidate is not None:
            card_state, status_label = "unverified", "待核实"
        else:
            card_state, status_label = "following", "正在跟进"
        if card_state == "following" and had_wrong_link:
            status_label = "已继续跟进"

    evidence_lost = bool(
        status == "resolved" and str(stopped_reason or "") == "evidence_found" and primary is None
    )
    stop_text: str | None = None
    if stopped_reason:
        sr = str(stopped_reason)
        if evidence_lost:
            # 历史结束原因保留在 stopped_reason，但当前依据不可用时不再展示“已找到”的成功说明
            stop_text = "此前找到的原文已变化，需重新核对。"
        else:
            stop_text = _STOP_REASON_TEXT.get(sr) or _SILENCE_TEXT.get(sr.split(":", 1)[0])

    conv_title = None
    if row["conversation_id"]:
        crow = conn.execute("SELECT title FROM pa_conversations WHERE conversation_id = ?", (row["conversation_id"],)).fetchone()
        if crow is not None:
            conv_title = str(crow["title"] or "")

    qualifiers = _json_list(row["qualifiers_json"])
    return {
        "followup_id": fid,
        "title": _followup_display_title(str(row["subject"] or ""), qualifiers, str(row["gap_text"] or "")),
        "subject": row["subject"],
        "qualifiers": qualifiers,
        "gap_text": row["gap_text"],
        "question_text": row["question_text"],
        "origin_kind": row["origin_kind"],
        "status": status,
        "card_state": card_state,
        "status_label": status_label,
        "stopped_reason": stopped_reason,
        "stopped_reason_label": stop_text,
        "conversation_id": row["conversation_id"],
        "message_id": row["message_id"],
        "task_id": row["task_id"],
        "conversation_title": conv_title,
        "due_at": row["due_at"],
        "completion": _json_dict(row["completion_json"]),
        "scope_type": row["scope_type"],
        "scope_source_id": row["scope_source_id"],
        "unread_count": unread_count,
        "had_wrong_link": had_wrong_link,
        "pending_reason": pending_candidate.get("pending_reason") if pending_candidate else None,
        "can_retry": bool(pending_candidate and pending_candidate.get("can_retry")),
        "retry_finding_id": pending_candidate.get("finding_id") if pending_candidate else None,
        "background_work": bool(pending_candidate is not None),
        "can_reopen": evidence_lost,
        "primary": primary,
        "others": others,
        "findings_total": len(visible),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }


def list_followups_overview(
    conn, *, cursor: str | None = None, limit: int = 20, followup_id: str | None = None
) -> dict[str, Any]:
    """应用内跟进主区：按目标聚合当前卡片、未读与状态；游标分页保证旧目标可达。只读刷新（不触发模型或手动复跑）。"""
    offset = _decode_cursor(cursor)
    lim = max(1, min(50, int(limit)))
    now = store.now_iso_us()
    rows = conn.execute("SELECT * FROM pa_followups ORDER BY updated_at DESC, created_at DESC").fetchall()
    cards = [_build_followup_card(conn, r, now=now) for r in rows]
    # 时间倒序为底，再按“有新发现 > 正在进行 > 已结束”分层；完整依据优先
    cards.sort(key=lambda c: c.get("updated_at") or "", reverse=True)
    cards.sort(
        key=lambda c: (
            0 if c["unread_count"] > 0 else (1 if c["status"] in ("active", "paused") else 2),
            0 if c["card_state"] == "found" else 1,
        )
    )
    all_total = len(cards)
    unread_total = sum(int(c["unread_count"]) for c in cards)
    counts = {
        "total": all_total,
        "unread": unread_total,
        "new": sum(1 for c in cards if c["unread_count"] > 0),
        "active": sum(1 for c in cards if c["status"] == "active"),
        "paused": sum(1 for c in cards if c["status"] == "paused"),
        "ended": sum(1 for c in cards if c["status"] in ("resolved", "cancelled", "expired")),
    }
    if followup_id:
        # 按跟进 ID 取最新一张卡（供提示/回执刷新），计数仍保持全局口径
        cards = [c for c in cards if c["followup_id"] == followup_id]
        total = len(cards)
        page = cards[:lim]
        next_cursor = None
    else:
        total = all_total
        page = cards[offset: offset + lim]
        next_cursor = _encode_cursor(offset + lim) if offset + lim < total else None
    return {
        "items": page,
        "total": total,
        "limit": lim,
        "next_cursor": next_cursor,
        "unread_total": unread_total,
        "counts": counts,
        "state": get_state(conn),
        "checked_at": now,
    }


def _current_version_for_asset(conn, asset_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT v.version_id, v.asset_id, v.hash, al.source_id, al.location_id, al.path, al.ext,
               al.selected_at, pa.created_at AS parsed_at, v.observed_at,
               GREATEST(v.observed_at, COALESCE(al.selected_at, ''), COALESCE(pa.created_at, '')) AS available_at
        FROM content_versions v
        JOIN asset_locations al ON al.asset_id = v.asset_id AND al.selected = 1 AND al.availability = 'AVAILABLE'
        JOIN sources s ON s.source_id = al.source_id AND s.state = 'active'
        JOIN parse_artifacts pa ON pa.version_id = v.version_id AND pa.state = 'ok' AND pa.parser_signature = ?
        WHERE v.asset_id = ? AND v.is_current = 1 AND v.state = 'confirmed'
        LIMIT 1
        """,
        (str(indexer.PARSER_SIGNATURE), asset_id),
    ).fetchone()
    return dict(row) if row else None


def _once_required_hashes(row) -> list[str]:
    """一次性事项重绑的身份：优先用已记录的选中片段摘要，旧数据退回按旧摘录 + 标题计算。"""
    dep = _json_dict(row["depends_json"])
    hashes = [str(x) for x in (dep.get("selected_hashes") or []) if x]
    if hashes:
        return list(dict.fromkeys(hashes))
    out: list[str] = []
    for e in _json_list(row["evidence_json"]):
        if not isinstance(e, dict):
            continue
        text = str(e.get("excerpt") or e.get("snippet") or "")
        if not text:
            continue
        heading = str(e.get("heading") or dep.get("heading") or "")
        h = _clause_hash(text, heading)
        if h not in out:
            out.append(h)
    return out


def _clause_occurrence_count(chunks: list[dict[str, Any]], text: str) -> int:
    """按源文档字符偏移近似去重重叠分片，统计同一句在版本中出现的次数，用于判断是否唯一定位。"""
    needle = evidence.normalize_ws_v1(text)
    if not needle:
        return 0
    positions: list[int] = []
    for ch in sorted(chunks, key=lambda c: int(c.get("ordinal") or 0)):
        chunk_norm = evidence.normalize_ws_v1(str(ch.get("text") or ""))
        base = int(ch.get("char_start") or 0)
        cursor = 0
        while True:
            idx = chunk_norm.find(needle, cursor)
            if idx < 0:
                break
            gpos = base + idx
            if not any(abs(gpos - p) <= 8 for p in positions):
                positions.append(gpos)
            cursor = idx + max(1, len(needle))
    return len(positions)


def _mark_once_evidence_lost(conn, row, *, now_ts: str) -> None:
    state = str(row["state"])
    if state != "invalidated":
        with conn:
            _invalidate_finding(conn, str(row["finding_id"]), "evidence_unavailable", now_ts)
    elif str(row["silence_reason"] or "") == "version_superseded":
        with conn:
            conn.execute(
                "UPDATE pa_findings SET silence_reason = ?, summary = ?, updated_at = ? WHERE finding_id = ?",
                ("evidence_unavailable", _SILENCE_TEXT["evidence_unavailable"], now_ts, row["finding_id"]),
            )


def _attempt_once_rebind(conn, row, *, now_ts: str) -> str:
    """一次性已结束事项的原文重绑：只复用同一资产新版中唯一、原文一致的片段，禁止相似句替换或重新全库搜索。"""
    state = str(row["state"])
    if state == "invalidated" and str(row["silence_reason"] or "") != "version_superseded":
        return "skip"
    if state not in ("ready", "resolved", "invalidated"):
        return "skip"
    aid = str(row["asset_id"] or "")
    if not aid:
        return "skip"
    hashes = _once_required_hashes(row)
    if not hashes:
        return "skip"
    version = _current_version_for_asset(conn, aid)
    if version is None:
        selected = conn.execute(
            "SELECT 1 FROM asset_locations al JOIN sources s ON s.source_id = al.source_id AND s.state = 'active'"
            " WHERE al.asset_id = ? AND al.selected = 1 AND al.availability = 'AVAILABLE' LIMIT 1",
            (aid,),
        ).fetchone()
        if selected is None:
            if state in ("ready", "resolved"):
                with conn:
                    _invalidate_finding(conn, str(row["finding_id"]), "evidence_unavailable", now_ts)
            return "invalid"
        return "skip"
    if str(version["version_id"]) == str(row["version_id"]):
        if state == "invalidated":
            return "skip"
        ev = _json_list(row["evidence_json"])
        refs = [clean_ref_dict(e["ref"]) for e in ev if isinstance(e, dict) and e.get("ref")]
        if not refs:
            return "skip"
        verdict = evidence.verify_references(conn, refs, None)
        items = verdict.get("items") or []
        if len(items) == len(refs) and all(str(it.get("state") or "") == "current" for it in items):
            return "current"
        _mark_once_evidence_lost(conn, row, now_ts=now_ts)
        return "invalid"
    chunks = maintenance._load_chunks_for_version(conn, version_id=str(version["version_id"]), asset_id=aid)  # noqa: SLF001
    if not chunks:
        return "skip"
    clauses = extract_clauses(chunks, is_injection_fn=maintenance.contains_prompt_injection)
    by_hash: dict[str, list[_Clause]] = {}
    for cl in clauses:
        by_hash.setdefault(_clause_hash(cl.text, cl.heading), []).append(cl)
    bound: list[dict[str, Any]] = []
    for h in hashes:
        matches = by_hash.get(h) or []
        if len(matches) != 1 or _clause_occurrence_count(chunks, matches[0].text) != 1:
            _mark_once_evidence_lost(conn, row, now_ts=now_ts)
            return "invalid"
        cl = matches[0]
        built = _build_ref(conn, version, cl)
        if built is None:
            _mark_once_evidence_lost(conn, row, now_ts=now_ts)
            return "invalid"
        ref, excerpt = built
        bound.append({"cid": "", "clause": cl, "ref": ref, "excerpt": excerpt, "snippet": ""})
    verdict = evidence.verify_references(conn, [b["ref"] for b in bound], None)
    items = verdict.get("items") or []
    if len(items) != len(bound) or any(str(it.get("state") or "") != "current" for it in items):
        _mark_once_evidence_lost(conn, row, now_ts=now_ts)
        return "invalid"
    for b, it in zip(bound, items):
        b["snippet"] = it.get("snippet") or b["excerpt"]
    doc_name = str(version.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    with conn:
        ok = _rebind_finding(conn, existing=row, version=version, bound=bound, doc_name=doc_name, now_ts=now_ts)
    if not ok:
        _mark_once_evidence_lost(conn, row, now_ts=now_ts)
        return "invalid"
    return "rebound"


def _reconcile_once_findings(conn, *, now_ts: str, stats: dict[str, int]) -> None:
    """已因 evidence_found 结束的一次性跟进：仅对其已交付发现做同资产新版原文重绑或失效，不重新开启全库搜索。"""
    rows = conn.execute(
        "SELECT f.* FROM pa_findings f JOIN pa_followups u ON u.followup_id = f.followup_id"
        " WHERE u.status = 'resolved' AND u.stopped_reason = 'evidence_found'"
        " AND COALESCE(f.feedback, '') != 'wrong_link'"
        " AND (f.state IN ('ready', 'resolved') OR (f.state = 'invalidated' AND f.silence_reason = 'version_superseded'))"
    ).fetchall()
    for row in rows:
        outcome = _attempt_once_rebind(conn, row, now_ts=now_ts)
        if outcome == "rebound":
            stats["rebound"] += 1
        elif outcome == "invalid":
            stats["abandoned"] += 1


# ---------------------------------------------------------------- 后台服务


class FollowupService:
    """独立后台线程：按间隔与索引唤醒信号做有限批次核对；异常退避，可取消，崩溃后按游标补查。"""

    def __init__(self, store_path: str | None = None, *, interval_s: float = DEFAULT_INTERVAL_S) -> None:
        self.store_path = store_path
        self.interval_s = max(1.0, float(interval_s))
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._backoff = 0.0
        self.last_stats: dict[str, Any] | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="pa-followups", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def wake(self, _source_id: str | None = None) -> None:
        """索引完成等外部信号只用于唤醒；实际核对仍以数据库现状为准。"""
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self.interval_s + self._backoff)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                conn = db.connect(self.store_path)
                try:
                    self.last_stats = run_once(conn)
                finally:
                    conn.close()
                self._backoff = 0.0
            except Exception as exc:  # noqa: BLE001 - 后台失败退避重试，不向前端抛出
                self._backoff = min(MAX_BACKOFF_S, (self._backoff or BASE_BACKOFF_S) * 2)
                record_error(self.store_path, exc)
                time.sleep(0.05)
