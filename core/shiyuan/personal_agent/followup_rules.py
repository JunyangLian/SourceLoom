"""Personal Agent 主动跟进规则抽取、请求模型与基础状态辅助（v0.13 拆分自 followups.py）。"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .. import db, indexer, store
from . import evidence, maintenance, rule_matcher, semantics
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
_UNSETTLED_RE = semantics.UNSETTLED_CUE_RE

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
            coh = semantics.extract_cohorts(w)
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



def _cursor_tuple(version: dict[str, Any]) -> tuple[str, str, str]:
    return (str(version["available_at"]), str(version["version_id"]), str(version["location_id"]))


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
                        cohorts=tuple(dict.fromkeys(semantics.extract_cohorts(heading) + semantics.extract_cohorts(text))),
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
    heading_entity = semantics.extract_project(clause.heading)
    if heading_entity and subject not in heading_entity:
        return "blocked", f"project_mismatch:{heading_entity}"
    text_entity = semantics.extract_project(clause.text)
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


def _finding_blockers(pending: dict[str, Any] | None) -> list[str]:
    if not isinstance(pending, dict):
        return []
    return [str(b) for b in (pending.get("blockers") or []) if b]


def _local_summary(doc_name: str, clause: _Clause, pending: list[str]) -> str:
    loc = _location_label(clause)
    where = f"{loc}写到" if loc else "写到"
    text = f"《{doc_name}》{where}“{clause.text}”。可直接打开原文核对。"
    if pending:
        text += " " + " ".join(pending)
    return text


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


def _new_stats() -> dict[str, int]:
    return {"versions": 0, "ready": 0, "candidate": 0, "silent": 0, "duplicate": 0, "rebound": 0, "abandoned": 0, "skipped": 0}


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


_LEGACY_BLOCKER_MARKERS = (
    ("已过期", "expired_quote"),
    ("未标明适用轮次", "round_unconfirmed"),
    ("否定表述", "negated_statement"),
    ("处理动作是", "action_mismatch"),
)


def _legacy_blockers(pending_json: Any) -> list[str]:
    return _infer_blockers(pending_json)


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
