"""Personal Agent（Beta 5.0）“接着上次做”只读编排服务。

职责：
1. 根据用户输入或显式 task_id 解析唯一任务（歧义只问一次，绝不武断选最近一项；绝不跨库）；
2. 读取已保存任务进度、下一步、按需读取历史与决定（仅作只读呈现）；
3. 基于下一步、目标、用户问题与（可选且受控的）模型短查询，在同一任务范围内补查最多 2 次候选；
4. 独立短只读事务外完成所有模型调用，最终以 tasks.review_selection 实时复核并按白名单输出。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import store
from . import decisions, evidence, resume_model, tasks
from .models import CandidatesRequest, PaError, RefInput, ReviewRequest
from .resume_models import (
    CANDIDATE_PAGE_SIZE,
    MAX_EVIDENCE_ITEMS,
    ResumeRequest,
    reason_notice,
    state_label,
    strict_ref_dict,
)

_QUOTED_RE = re.compile(r"[「『“\"〈]([^」』”\"〉]{2,40})[」』”\"〉]")

# 仅剥离通用续接对话套话，绝不包含具体领域或测试样例词表
_RESUME_BOILERPLATE_RE = re.compile(
    r"(?:请问|麻烦|帮我|我想|我要|可以|能否|能不能|继续|接着"
    r"|上次|上回|之前|做到哪了?|进展到哪了?|进行到哪了?|停在哪了?"
    r"|把?下一步(?:需要|要)?看?的?(?:材料|资料|文件|内容|依据)?(?:找出来|查一下|查一查|列出来)?"
    r"|需要看什么|该看什么|看哪些(?:材料|资料|文件)"
    r"|续查|补查|查一下|查一查|找一下|找一找|看看|总结一下|整理一下|复盘一下"
    r"|状态怎么样|还有什么|有没有|是什么|有哪些)",
)

_ACTION_PREFIX_RE = re.compile(
    r"^(?:请|需要先|需要|先|再|去|继续|接着|尝试)?"
    r"(?:查找|查询|找一下|找出|核对|检查|查看|确认|整理|补查|复核|续查|获取|补充|收集|分析|验证|对比|阅读|研读"
    r"|准备|提交|办理|完善|补齐|联系|沟通|落实|安排|完成|梳理|排查|汇总|撰写|修订|更新|制定)"
    r"(?:一下|有关|关于)?",
)

_HISTORY_INTENT_RE = re.compile(r"(?:历史|之前|曾经|演进|改过|变更|修订|第几版|第几次|以前)")
_DECISION_INTENT_RE = re.compile(r"(?:决定|决策|选了|选择了|为什么选|暂缓|方案\s*[AB])")

_GENERIC_BIGRAMS = {
    "上次", "下步", "一步", "下一步", "做到", "到哪", "哪了", "继续", "接着",
    "任务", "研究", "材料", "资料", "文件", "内容", "问题", "进展", "情况",
    "需要", "查找", "核对", "确认", "帮我", "请问", "这个", "那个", "什么",
}

_EN_STOP = {
    "the", "and", "for", "with", "from", "this", "that", "what", "where",
    "when", "how", "next", "step", "task", "last", "time", "resume", "continue",
    "find", "check", "show", "need", "materials", "files",
}


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def _strip_resume_filler(text: str) -> str:
    cleaned = _RESUME_BOILERPLATE_RE.sub(" ", text or "")
    cleaned = re.sub(r"[？?！!，,。.；;：:、（）()【】\[\]《》「」『』“”\"']+", " ", cleaned)
    return " ".join(cleaned.split())


def _extract_tokens(text: str) -> tuple[set[str], set[str]]:
    """提取通用英文/数字词元与中文 2-gram，用于模糊/改写目标匹配。"""
    norm = _norm_text(text)
    en_tokens = {
        m.group(0)
        for m in re.finditer(r"[a-z0-9][a-z0-9_\-]{1,}", norm)
        if m.group(0) not in _EN_STOP
    }
    zh_grams: set[str] = set()
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", norm):
        if len(seg) == 2:
            if seg not in _GENERIC_BIGRAMS:
                zh_grams.add(seg)
            continue
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in _GENERIC_BIGRAMS:
                zh_grams.add(bg)
    return en_tokens, zh_grams


def _list_all_tasks(conn, *, max_scan: int = 1000) -> tuple[list[dict[str, Any]], bool]:
    """分页扫描 tasks.list_tasks，绝不在未查全时假定全库唯一。"""
    collected: list[dict[str, Any]] = []
    offset = 0
    total = 0
    while offset < max_scan:
        page = tasks.list_tasks(conn, q="", limit=100, offset=offset)
        total = int(page["total"])
        batch = list(page["items"])
        if not batch:
            break
        collected.extend(batch)
        offset += len(batch)
        if len(collected) >= total:
            break
    scan_complete = len(collected) >= total
    return collected, scan_complete


def _candidate_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_id": item["task_id"],
        "goal": item["goal"],
        "source_id": item["source_id"],
        "source_label": item["source_label"],
        "saved_at": item["saved_at"],
        "revision": int(item["revision"]),
    }


_TRAILING_OBJECT_RE = re.compile(r"(?:材料|资料|文件|文档|清单|记录|进度|进展|情况|事项|问题)$")


def _strip_trailing_generic(text: str) -> str:
    cur = (text or "").strip()
    while len(cur) > 2:
        nxt = _TRAILING_OBJECT_RE.sub("", cur).strip()
        if nxt == cur or len(nxt) < 2:
            break
        cur = nxt
    return cur


def _zh_char_coverage(matched_grams: set[str], target_text: str) -> tuple[int, int]:
    """统计命中 2-gram 覆盖了目标文本多少非泛用中文字符（返回 覆盖字数, 总字数）。"""
    grams_text = "".join(matched_grams)
    target_chars = {
        ch for seg in re.findall(r"[\u4e00-\u9fff]+", target_text or "") for ch in seg
    }
    if not target_chars:
        return 0, 0
    covered = sum(1 for ch in target_chars if ch in grams_text)
    return covered, len(target_chars)


def _match_tasks(
    scoped_tasks: list[dict[str, Any]],
    message: str,
    *,
    scan_complete: bool,
    candidate_offset: int,
    candidate_q: str | None,
) -> tuple[str | None, list[dict[str, Any]], int, str]:
    """确定任务匹配结果。先执行一致的过滤、匹配与稳定排序，再统一按 candidate_offset 分页。"""
    if candidate_q:
        q_fold = candidate_q.casefold()
        filtered = [
            t for t in scoped_tasks
            if q_fold in (t["goal"] or "").casefold() or q_fold in (t["source_label"] or "").casefold()
        ]
        page = [_candidate_summary(t) for t in filtered[candidate_offset : candidate_offset + CANDIDATE_PAGE_SIZE]]
        return None, page, len(filtered), f"按“{candidate_q}”筛选共 {len(filtered)} 个任务"

    msg_norm = _norm_text(message)
    cleaned_topic = _norm_text(_strip_resume_filler(message))
    topic_core = _norm_text(_strip_trailing_generic(cleaned_topic))
    quoted = [_norm_text(m.group(1)) for m in _QUOTED_RE.finditer(message or "") if len(m.group(1).strip()) >= 2]

    # 1. 无明确主题（如“上次做到哪了？”、“继续上次”）：仅当首页请求且确定全库只有 1 个任务时直接选中，否则统一按一致列表分页
    if len(cleaned_topic) < 2 and not quoted:
        if candidate_offset == 0 and len(scoped_tasks) == 1 and scan_complete:
            return scoped_tasks[0]["task_id"], [], 1, "已定位当前范围唯一任务"
        page = [_candidate_summary(t) for t in scoped_tasks[candidate_offset : candidate_offset + CANDIDATE_PAGE_SIZE]]
        return None, page, len(scoped_tasks), "未指定具体任务名称，请选择要继续的任务"

    # 2. 精确与子串强匹配（无论 candidate_offset 是否大于 0 都先执行同一筛选与排序）
    exact_matches: list[dict[str, Any]] = []
    strong_matches: list[dict[str, Any]] = []
    for item in scoped_tasks:
        goal_norm = _norm_text(item["goal"])
        if not goal_norm:
            continue
        is_exact = (
            (cleaned_topic and goal_norm == cleaned_topic)
            or (topic_core and goal_norm == topic_core)
            or any(q == goal_norm for q in quoted)
        )
        # 避免极短目标（<=2 字）在长主题问句里意外触发子串强匹配
        short_goal_in_long_topic = len(goal_norm) <= 2 and len(topic_core) >= len(goal_norm) * 2
        is_strong = (
            is_exact
            or (goal_norm in msg_norm and not short_goal_in_long_topic)
            or (len(cleaned_topic) >= 2 and cleaned_topic in goal_norm)
            or (len(topic_core) >= 2 and topic_core in goal_norm)
            or any(q in goal_norm for q in quoted)
        )
        if is_exact:
            exact_matches.append(item)
        if is_strong:
            strong_matches.append(item)

    if candidate_offset == 0 and len(exact_matches) == 1 and scan_complete:
        target_goal = _norm_text(exact_matches[0]["goal"])
        probe_term = topic_core or cleaned_topic
        same_or_prefix = [
            it for it in scoped_tasks
            if _norm_text(it["goal"]) == target_goal
            or (len(probe_term) >= 2 and probe_term in _norm_text(it["goal"]))
        ]
        if len(same_or_prefix) == 1:
            return exact_matches[0]["task_id"], [], 1, "已精确匹配任务"

    if candidate_offset == 0 and len(strong_matches) == 1 and scan_complete:
        return strong_matches[0]["task_id"], [], 1, "已匹配到唯一任务"

    if strong_matches:
        exact_ids = {it["task_id"] for it in exact_matches}
        ordered = [it for it in strong_matches if it["task_id"] in exact_ids] + [
            it for it in strong_matches if it["task_id"] not in exact_ids
        ]
        page = [_candidate_summary(t) for t in ordered[candidate_offset : candidate_offset + CANDIDATE_PAGE_SIZE]]
        note = (
            f"找到 {len(ordered)} 个名称相近的任务，请选择一个"
            if len(ordered) >= 2
            else "任务列表较长且尚未扫描全部页，请确认是否为该任务"
        )
        return None, page, len(ordered), note

    # 3. 词元与 2-gram 重叠匹配（禁止低覆盖率、单个公共地名/短词盲目直达）
    probe_for_tokens = topic_core or cleaned_topic or message
    q_en, q_zh = _extract_tokens(probe_for_tokens)
    scored: list[tuple[int, int, int, dict[str, Any]]] = []
    for item in scoped_tasks:
        goal_core = _norm_text(_strip_trailing_generic(item["goal"]))
        g_en, g_zh = _extract_tokens(goal_core or item["goal"])
        matched_en = q_en & g_en
        matched_zh = q_zh & g_zh
        en_hit = len(matched_en)
        zh_hit = len(matched_zh)
        score = en_hit * 3 + zh_hit
        if score > 0:
            q_cov_num, q_cov_den = _zh_char_coverage(matched_zh, probe_for_tokens)
            g_cov_num, g_cov_den = _zh_char_coverage(matched_zh, goal_core or item["goal"])
            scored.append((score, q_cov_num * 100 // max(1, q_cov_den), g_cov_num * 100 // max(1, g_cov_den), item))

    if scored:
        scored.sort(key=lambda pair: -pair[0])
        top_score, top_q_cov, top_g_cov, top_item = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0
        g_en_top, _ = _extract_tokens(top_item["goal"])
        en_hit_top = len(q_en & g_en_top)

        # 高置信自动直达条件：全库已扫描、显著领先且覆盖了核心表达的大半部分；
        # 长主题（>=4 个中文字符且无英文实体命中）时绝不允许单靠 1 个两字词重合就自动打开任务
        zh_only_len = len(re.findall(r"[\u4e00-\u9fff]", probe_for_tokens))
        long_topic_single_bigram = zh_only_len >= 4 and en_hit_top == 0 and top_score < 2
        high_confidence = (
            candidate_offset == 0
            and scan_complete
            and (len(scored) == 1 or top_score >= second_score * 2)
            and not long_topic_single_bigram
            and (
                en_hit_top >= 1
                or (top_q_cov >= 65 and top_g_cov >= 45)
            )
        )
        if high_confidence:
            return top_item["task_id"], [], 1, "已按任务关键词匹配"

        matched_list = [it for _, _, _, it in scored]
        page = [_candidate_summary(t) for t in matched_list[candidate_offset : candidate_offset + CANDIDATE_PAGE_SIZE]]
        return None, page, len(matched_list), f"找到 {len(matched_list)} 个可能相关的任务，请选择一个"

    # 4. 无直接匹配：展示当前范围内一致排序的候选供用户选择或继续查找
    page = [_candidate_summary(t) for t in scoped_tasks[candidate_offset : candidate_offset + CANDIDATE_PAGE_SIZE]]
    return None, page, len(scoped_tasks), "未找到名称直接匹配的任务，请从最近任务中选择或按名称筛选"


def _extract_local_queries(
    *,
    goal: str,
    next_step: str,
    hard_constraints: list[str],
    message: str,
) -> list[str]:
    """从已保存下一步、问题与目标确定性提取短查询词。"""
    candidates: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        clean = " ".join(re.sub(r"[\r\n\t]+", " ", (raw or "")).split()).strip("，,。.；;：:！!？?\"' ")
        if len(clean) < 2:
            return
        if len(clean) > 48:
            clean = clean[:48].strip()
        key = clean.casefold()
        if key not in seen:
            seen.add(key)
            candidates.append(clean)

    # 1. 下一步拆句并去掉动作前缀（如“查找样本排除标准” -> “样本排除标准”，“准备收入证明与身份证复印件” -> 完整短语+分项）
    for clause in re.split(r"[。；;\n]+", next_step or ""):
        trimmed = _ACTION_PREFIX_RE.sub("", clause.strip()).strip()
        if len(trimmed) >= 2:
            _add(trimmed)
            for sub in re.split(r"[，,、]|以及|和|与|及", trimmed):
                sub_clean = _ACTION_PREFIX_RE.sub("", sub.strip()).strip()
                if 2 <= len(sub_clean) <= 32:
                    _add(sub_clean)
        elif len(clause.strip()) >= 2:
            _add(clause.strip())

    # 2. 用户原问题中的引号短语和去掉套话与目标后的具体剩余事项
    for m in _QUOTED_RE.finditer(message or ""):
        _add(m.group(1))
    stripped_msg = _strip_resume_filler(message)
    goal_clean = _strip_resume_filler(goal)
    if goal_clean and goal_clean in stripped_msg:
        remainder = stripped_msg.replace(goal_clean, " ")
        remainder = _ACTION_PREFIX_RE.sub("", " ".join(remainder.split())).strip()
        if len(remainder) >= 2:
            _add(remainder)

    # 3. 任务硬约束（优先级高于仅重复任务标题的兜底词）
    for term in hard_constraints or []:
        _add(term)

    # 4. 目标与去重后的剩余主题作为最终兜底
    if goal:
        _add(goal)
    if len(stripped_msg) >= 2:
        _add(stripped_msg)

    return candidates[:8]


def _build_decision_summary(raw: dict[str, Any]) -> dict[str, Any]:
    recorded = raw.get("recorded") or {}
    cur = raw.get("current_evidence_status") or {}
    choice = recorded.get("choice")
    options = list(recorded.get("options") or [])
    opt_map = {str(o.get("option_id")): str(o.get("label") or "") for o in options}
    if choice == "defer":
        choice_label = "暂缓决定（尚未选定方案）"
    elif choice in ("A", "B"):
        label = opt_map.get(choice, "")
        choice_label = f"已选方案 {choice}" + (f"：{label}" if label else "")
    else:
        choice_label = "未记录选择"

    rationale = str(recorded.get("rationale") or "").strip()
    affected = list(cur.get("affected_items") or [])
    return {
        "decision_id": raw["decision_id"],
        "task_revision": int(raw["task_revision"]),
        "created_at": raw["created_at"],
        "question": recorded.get("question") or "",
        "choice": choice,
        "choice_label": choice_label,
        "is_deferred": choice == "defer",
        "rationale": rationale,
        "rationale_missing": not bool(rationale),
        "recorded_next_step": str(recorded.get("next_step") or "").strip(),
        "current_status": {
            "checked_at": cur.get("checked_at"),
            "needs_review": bool(cur.get("needs_review", False)),
            "stale_task_revision": bool(cur.get("stale_task_revision", False)),
            "scope_issue": cur.get("scope_issue"),
            "summary": cur.get("summary") or "",
            "affected_count": len(affected),
        },
    }


def _decisions_fingerprint(items: list[dict[str, Any]]) -> tuple[Any, ...]:
    return tuple(
        (
            it["decision_id"],
            int(it["task_revision"]),
            bool((it.get("current_status") or {}).get("needs_review", False)),
            (it.get("current_status") or {}).get("summary") or "",
        )
        for it in items
    )


def _load_decisions_safe(conn, task_id: str) -> tuple[list[dict[str, Any]], int]:
    """仅当任务存在决定记录时读取详情并做白名单投影。"""
    has_row = conn.execute(
        "SELECT 1 FROM pa_decisions WHERE task_id = ? LIMIT 1",
        (task_id,),
    ).fetchone()
    if has_row is None:
        return [], 0
    dec_res = decisions.list_decisions(conn, task_id, limit=5, offset=0)
    projected = [_build_decision_summary(it) for it in dec_res.get("items") or []]
    return projected, int(dec_res.get("total") or len(projected))


def _project_non_current(
    *,
    origin: str,
    name: str,
    state: str,
    reason: str | None,
    saved_version_id: str | None,
    current_version_id: str | None,
    page: int | None,
    sheet: str | None,
    ref: dict[str, Any],
) -> dict[str, Any]:
    """严格白名单：非 current 条目绝不附带摘录、旧摘录、磁盘路径或 current_preview。"""
    return {
        "origin": origin,
        "origin_label": "上次使用" if origin == "saved" else "这次找到",
        "name": name,
        "state": state,
        "state_label": state_label(state),
        "reason": reason,
        "notice": reason_notice(reason),
        "saved_version_id": saved_version_id,
        "current_version_id": current_version_id,
        "page": page,
        "sheet": sheet,
        "ref": strict_ref_dict(ref),
    }


def _local_suggestion(
    *,
    has_next_step: bool,
    next_step: str,
    evidence_items: list[dict[str, Any]],
    evidence_changes: list[dict[str, Any]],
    decisions_list: list[dict[str, Any]],
    scope_issue: dict[str, Any] | None,
    source_label: str,
) -> dict[str, Any]:
    """生成纯本地建议（不调用模型），区分已有计划、有效依据与信息不足。"""
    found_items = [e for e in evidence_items if e["origin"] == "found"]
    basis_ids = [e["id"] for e in (found_items[:3] if found_items else evidence_items[:3])]

    if scope_issue is not None:
        return {
            "source": "local",
            "action": f"原知识库范围不可用（{scope_issue['message']}），请先确认或恢复范围，或在手动工作区换范围另建任务。",
            "basis": "依据：服务端范围核验状态（未扩库检索）",
            "evidence_ids": [],
            "insufficient_evidence": True,
        }

    needs_review_dec = [d for d in decisions_list if (d.get("current_status") or {}).get("needs_review")]
    if evidence_changes and not found_items:
        names = "、".join(dict.fromkeys(c["name"] for c in evidence_changes[:3]))
        has_found_change = any(c.get("origin") == "found" for c in evidence_changes)
        if has_found_change:
            return {
                "source": "local",
                "action": f"相关材料（{names}）状态已变化或已撤出，请先在手动工作区复核或重新整理，再继续推进。",
                "basis": "依据：本次实时核验发现相关材料不再处于有效状态",
                "evidence_ids": [],
                "insufficient_evidence": True,
            }
        return {
            "source": "local",
            "action": f"上次引用的材料（{names}）状态已变化，请先在手动工作区复核或替换对应新版出处，再继续推进。",
            "basis": "依据：本次实时核验发现已有引用不再处于有效版本",
            "evidence_ids": [],
            "insufficient_evidence": True,
        }

    if found_items:
        names = "、".join(dict.fromkeys(e["name"] for e in found_items[:3]))
        action_prefix = f"围绕“{next_step}”，" if has_next_step else ""
        return {
            "source": "local",
            "action": f"{action_prefix}优先核对本次新找到的同库材料《{names}》（已定位原文可点击核验）"
            + ("，并注意同步复核历史决定依赖。" if needs_review_dec else "。"),
            "basis": "依据：" + "、".join(basis_ids) + (f"；同步参考任务下一步（{next_step}）" if has_next_step else ""),
            "evidence_ids": basis_ids,
            "insufficient_evidence": False,
        }

    if has_next_step and evidence_items:
        return {
            "source": "local",
            "action": f"按已记录的下一步“{next_step}”，核对当前有效依据或前往手动工作区补充检索词。",
            "basis": "依据：已保存下一步与当前有效证据 " + "、".join(basis_ids),
            "evidence_ids": basis_ids,
            "insufficient_evidence": False,
        }

    if has_next_step:
        return {
            "source": "local",
            "action": f"本次在“{source_label}”未查到“{next_step}”的可定位原文依据，请补充具体检索词或核对资料是否已入库。",
            "basis": f"依据：已保存下一步“{next_step}”，但同范围补充检索未命中当前可用片段",
            "evidence_ids": [],
            "insufficient_evidence": True,
        }

    return {
        "source": "local",
        "action": "该任务尚未记录“下一步”，建议打开原任务补充推进计划，或直接输入更具体的核对关键词。",
        "basis": "依据：当前检查点未填写下一步（信息不足，不编造待办）",
        "evidence_ids": basis_ids,
        "insufficient_evidence": True,
    }


def _empty_task_response(
    *,
    message: str,
    source_id: str | None,
    source_label: str,
    reason: str,
    budget: resume_model.ResumeBudget,
) -> dict[str, Any]:
    return {
        "status": "no_task",
        "mode": "local",
        "reason": reason,
        "original_message": message,
        "scope": {"source_id": source_id, "source_label": source_label},
        "candidates": [],
        "candidate_total": 0,
        "candidate_offset": 0,
        "has_more_candidates": False,
        "task": None,
        "checkpoint": None,
        "history": [],
        "decisions": [],
        "decisions_total": 0,
        "evidence": [],
        "evidence_changes": [],
        "gaps": ["当前范围内暂无已保存任务"],
        "suggestion": {
            "source": "local",
            "action": "可点击“打开手动工作区”查看已有资料，或点击“新建任务”开始记录。",
            "basis": "依据：任务记忆库为空，未生成虚构进度或期限",
            "evidence_ids": [],
            "insufficient_evidence": True,
        },
        "checked_at": store.now_iso_us(),
        "stats": {
            "elapsed_ms": budget.elapsed_ms(),
            "retrieval_calls": 0,
            "model_calls": 0,
            "queries_tried": [],
            "found_new_count": 0,
            "saved_ref_count": 0,
            "current_evidence_count": 0,
            "changed_ref_count": 0,
        },
    }


def resume_task(
    conn,
    req: ResumeRequest,
    *,
    budget: resume_model.ResumeBudget | None = None,
) -> dict[str, Any]:
    """执行 Beta 5.0“接着上次做”主链路，严格只读业务数据。"""
    ctrl = budget or resume_model.ResumeBudget()

    # ------------------------------------------------------------ 阶段 1：短只读快照解析任务
    resolved_task_id: str | None = req.task_id
    choose_payload: dict[str, Any] | None = None
    no_task_payload: dict[str, Any] | None = None

    with evidence.readonly_snapshot(conn):
        if resolved_task_id is not None:
            row = conn.execute(
                "SELECT task_id, source_id, source_label, revision FROM pa_tasks WHERE task_id = ?",
                (resolved_task_id,),
            ).fetchone()
            if row is None:
                raise PaError(404, "task_not_found", "任务不存在或已删除")
            if req.source_id is not None and req.source_id != row["source_id"]:
                raise PaError(
                    409,
                    "scope_conflict",
                    "当前指定的知识库与该任务绑定的范围不一致，已拒绝跨范围执行。",
                )
            if req.base_revision is not None and int(row["revision"]) != req.base_revision:
                raise PaError(
                    409,
                    "revision_conflict",
                    "任务已在其他窗口更新至新版本，请刷新后重试。",
                    {"current_revision": int(row["revision"])},
                )
        else:
            scope_label = "全部知识库"
            if req.source_id is not None:
                scope_label, scope_issue = evidence.resolve_scope(conn, req.source_id)
                if scope_issue is not None:
                    raise PaError(409, "scope_unavailable", scope_issue["message"], {"scope_issue": scope_issue})

            all_tasks, scan_complete = _list_all_tasks(conn)
            if req.source_id is not None:
                scoped_tasks = [t for t in all_tasks if t["source_id"] == req.source_id]
            else:
                scoped_tasks = all_tasks

            if not scoped_tasks:
                reason = (
                    f"知识库“{scope_label}”内暂无已保存任务，未自动切换至其他知识库"
                    if req.source_id is not None
                    else "目前还没有已保存的任务记录"
                )
                no_task_payload = _empty_task_response(
                    message=req.message,
                    source_id=req.source_id,
                    source_label=scope_label,
                    reason=reason,
                    budget=ctrl,
                )
            else:
                matched_id, page_items, cand_total, match_note = _match_tasks(
                    scoped_tasks,
                    req.message,
                    scan_complete=scan_complete,
                    candidate_offset=req.candidate_offset,
                    candidate_q=req.candidate_q,
                )
                if matched_id is None:
                    choose_payload = {
                        "status": "choose_task",
                        "mode": "local",
                        "reason": match_note,
                        "original_message": req.message,
                        "scope": {"source_id": req.source_id, "source_label": scope_label},
                        "candidates": page_items,
                        "candidate_total": cand_total,
                        "candidate_offset": req.candidate_offset,
                        "has_more_candidates": (req.candidate_offset + len(page_items)) < cand_total,
                        "task": None,
                        "checkpoint": None,
                        "history": [],
                        "decisions": [],
                        "decisions_total": 0,
                        "evidence": [],
                        "evidence_changes": [],
                        "gaps": [],
                        "suggestion": None,
                        "checked_at": store.now_iso_us(),
                        "stats": {
                            "elapsed_ms": ctrl.elapsed_ms(),
                            "retrieval_calls": 0,
                            "model_calls": 0,
                            "queries_tried": [],
                            "found_new_count": 0,
                            "saved_ref_count": 0,
                            "current_evidence_count": 0,
                            "changed_ref_count": 0,
                        },
                    }
                else:
                    resolved_task_id = matched_id

    if no_task_payload is not None:
        return no_task_payload
    if choose_payload is not None:
        return choose_payload
    assert resolved_task_id is not None

    # ------------------------------------------------------------ 阶段 2：短只读快照读取任务记忆与已保存依据
    with evidence.readonly_snapshot(conn):
        detail = tasks.get_task(conn, resolved_task_id)
        task_meta = detail["task"]
        cp = detail["checkpoint"]
        initial_review = detail["review"]

        task_source_id = task_meta["source_id"]
        if req.source_id is not None and req.source_id != task_source_id:
            raise PaError(409, "scope_conflict", "当前指定的知识库与该任务绑定的范围不一致，已拒绝跨范围执行。")
        initial_revision = int(task_meta["revision"])
        if req.base_revision is not None and initial_revision != req.base_revision:
            raise PaError(
                409,
                "revision_conflict",
                "任务已在其他窗口更新至新版本，请刷新后重试。",
                {"current_revision": initial_revision},
            )

        initial_scope_issue = initial_review.get("scope_issue")
        scope_display = task_meta["source_label"]
        if task_source_id is None:
            scope_display = "全部知识库（全库范围）"

        # 按需读取历史
        history_items: list[dict[str, Any]] = []
        if _HISTORY_INTENT_RE.search(req.message):
            hist_res = tasks.task_history(conn, resolved_task_id, limit=5, offset=0)
            history_items = [
                {
                    "revision": int(h["revision"]),
                    "goal": h["goal"],
                    "progress": h["progress"],
                    "next_step": h["next_step"],
                    "saved_at": h["saved_at"],
                }
                for h in hist_res.get("items") or []
            ]

        # 仅当确有决定记录时读取并做安全投影
        decisions_list, decisions_total = _load_decisions_safe(conn, resolved_task_id)
        initial_decision_sig = _decisions_fingerprint(decisions_list)

    # 剥离非 current 已保存引用；绝不让旧正文/待确认正文/路径进入模型或候选列表
    saved_valid: list[dict[str, Any]] = []
    saved_non_current: list[dict[str, Any]] = []
    saved_keys: set[tuple[Any, ...]] = set()
    invalidated_keys: set[tuple[Any, ...]] = set()
    initial_saved_state_sig: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    saved_doc_names: list[str] = []
    saved_asset_ids: list[str] = []

    for item in initial_review.get("items") or []:
        ref_clean = strict_ref_dict(item["ref"])
        ident = evidence.ref_identity(ref_clean)
        saved_keys.add(ident)
        name = Path(str(item.get("current_name") or item.get("name") or ref_clean["location_id"])).name
        initial_saved_state_sig[ident] = (
            item.get("state"),
            item.get("reason"),
            ref_clean["version_id"],
            ref_clean["quote_hash"],
        )
        if item.get("state") == "current" and initial_scope_issue is None and item.get("snippet"):
            saved_asset_ids.append(ref_clean["asset_id"])
            saved_doc_names.append(name)
            saved_valid.append({
                "origin": "saved",
                "name": name,
                "ext": item.get("ext"),
                "page": item.get("page"),
                "sheet": item.get("sheet"),
                "snippet": str(item["snippet"]),
                "ref": ref_clean,
                "matched_queries": [],
            })
        else:
            invalidated_keys.add(ident)
            saved_non_current.append(
                _project_non_current(
                    origin="saved",
                    name=name,
                    state=str(item.get("state") or "unavailable"),
                    reason=item.get("reason"),
                    saved_version_id=item.get("saved_version_id") or ref_clean["version_id"],
                    current_version_id=item.get("current_version_id"),
                    page=item.get("page"),
                    sheet=item.get("sheet"),
                    ref=ref_clean,
                )
            )

    progress_text = str(cp.get("progress") or "")
    next_step_text = str(cp.get("next_step") or "")
    has_progress = bool(progress_text.strip())
    has_next_step = bool(next_step_text.strip())
    hard_constraints = list(cp.get("hard_constraints") or [])

    # ------------------------------------------------------------ 阶段 3：查询规划与有界补查（独立短事务外）
    degrade_reasons: list[str] = []
    used_model = False
    model_step2_result: dict[str, Any] | None = None

    gaps: list[str] = []
    if initial_scope_issue is not None:
        gaps.append(f"原知识库范围不可用：{initial_scope_issue['message']}")

    local_queries = _extract_local_queries(
        goal=cp["goal"],
        next_step=next_step_text,
        hard_constraints=hard_constraints,
        message=req.message,
    )

    step1_auth: dict[str, Any] = {"allowed": False, "code": None, "reason": None}
    planned_queries: list[str] = []
    if initial_scope_issue is None and ctrl.can_call_model():
        with evidence.readonly_snapshot(conn):
            step1_auth = resume_model.authorize_resume_model(
                conn,
                source_id=task_source_id,
                asset_ids=saved_asset_ids,
            )
        if not step1_auth["allowed"]:
            if step1_auth.get("reason"):
                degrade_reasons.append(step1_auth["reason"])
        else:
            model_qs, err_code, err_reason = resume_model.plan_queries(
                conn,
                auth=step1_auth,
                budget=ctrl,
                message=req.message,
                goal=cp["goal"],
                next_step=next_step_text,
                hard_constraints=hard_constraints,
                saved_doc_names=saved_doc_names,
                gaps=gaps,
            )
            if model_qs:
                used_model = True
                planned_queries.extend(q_item["q"] for q_item in model_qs)
            elif err_reason:
                degrade_reasons.append(err_reason)

    # 合并检索序列：若任务有明确的本地下一步/硬约束，确保保留至少一次基于本地核心查询的检索机会，
    # 防止模型提出的查询完全抢占并挤掉明确下一步
    next_step_anchors = resume_model.extract_anchor_profile(
        [next_step_text, *hard_constraints] if (has_next_step or hard_constraints) else [cp["goal"]]
    )
    task_relevance_anchors = resume_model.extract_anchor_profile(
        [cp["goal"], progress_text, next_step_text, *hard_constraints, req.message]
    )

    search_queue: list[str] = []
    seen_q_fold: set[str] = set()
    if planned_queries and local_queries:
        first_model_covers_next = resume_model.text_matches_anchors(planned_queries[0], next_step_anchors)
        ordered_raw_queries = (
            [planned_queries[0], local_queries[0], *planned_queries[1:], *local_queries[1:]]
            if first_model_covers_next
            else [local_queries[0], *planned_queries, *local_queries[1:]]
        )
    else:
        ordered_raw_queries = [*planned_queries, *local_queries]
    for q in ordered_raw_queries:
        fold = q.casefold()
        if fold not in seen_q_fold:
            seen_q_fold.add(fold)
            search_queue.append(q)

    found_new: list[dict[str, Any]] = []
    found_keys: set[tuple[Any, ...]] = set()
    queries_tried: list[str] = []
    missed_queries: list[str] = []

    if initial_scope_issue is None:
        for query_text in search_queue:
            if not ctrl.can_retrieve():
                if ctrl.retrieval_calls == 0:
                    degrade_reasons.append("接近响应时间上限，已跳过补充检索并优先完成核验。")
                break
            ctrl.retrieval_calls += 1
            queries_tried.append(query_text)
            with evidence.readonly_snapshot(conn):
                try:
                    packet = evidence.collect_candidates(
                        conn,
                        CandidatesRequest(
                            goal=query_text,
                            hard_constraints=[],
                            task_id=resolved_task_id,
                            max_chars=4000,
                        ),
                    )
                except PaError as exc:
                    if exc.code != "scope_unavailable":
                        raise
                    initial_scope_issue = (exc.detail.get("scope_issue") if isinstance(exc.detail, dict) else None) or {
                        "code": "scope_unavailable",
                        "message": exc.message,
                    }
                    # 范围失效时立即剥离此前已收集的本轮及已保存正文，禁止后续模型或输出使用
                    for old_sv in saved_valid:
                        sv_ref = strict_ref_dict(old_sv["ref"])
                        sv_ident = evidence.ref_identity(sv_ref)
                        if sv_ident not in invalidated_keys:
                            invalidated_keys.add(sv_ident)
                            saved_non_current.append(
                                _project_non_current(
                                    origin="saved",
                                    name=old_sv["name"],
                                    state="unavailable",
                                    reason=initial_scope_issue["code"],
                                    saved_version_id=sv_ref["version_id"],
                                    current_version_id=None,
                                    page=old_sv.get("page"),
                                    sheet=old_sv.get("sheet"),
                                    ref=sv_ref,
                                )
                            )
                    saved_valid.clear()
                    found_new.clear()
                    found_keys.clear()
                    degrade_reasons.append(f"原知识库范围不可用（{exc.message}），已停止检索与模型调用。")
                    gaps.append(f"原知识库范围不可用：{exc.message}")
                    break
            new_added_this_call = 0
            for cand in packet.get("evidence") or []:
                raw_ref = cand.get("ref")
                if not isinstance(raw_ref, dict):
                    continue
                try:
                    clean_ref = strict_ref_dict(raw_ref)
                except Exception:
                    continue
                if task_source_id is not None and clean_ref["source_id"] != task_source_id:
                    continue
                if cand.get("pending_update"):
                    continue
                ident = evidence.ref_identity(clean_ref)
                if ident in saved_keys or ident in invalidated_keys or ident in found_keys:
                    continue
                snippet_text = str(cand.get("excerpt") or cand.get("snippet") or "").strip()
                if not snippet_text:
                    continue
                cand_name = Path(str(cand.get("name") or clean_ref["location_id"])).name
                # 候选相关性门禁：必须与当前任务目标/下一步/硬约束/问题存在实质词元重合，拒绝无关材料混入
                if not resume_model.text_matches_anchors(f"{cand_name} {snippet_text}", task_relevance_anchors):
                    continue
                found_keys.add(ident)
                found_new.append({
                    "origin": "found",
                    "name": cand_name,
                    "ext": cand.get("ext"),
                    "page": cand.get("page"),
                    "sheet": cand.get("sheet"),
                    "snippet": snippet_text,
                    "ref": clean_ref,
                    "matched_queries": [query_text],
                })
                new_added_this_call += 1

            if new_added_this_call > 0:
                # 已拿到此前未绑定的有效新材料，立即停止多余检索
                break
            missed_queries.append(query_text)

    if missed_queries and not found_new:
        gaps.append(
            f"在“{task_meta['source_label']}”中按{'、'.join(f'「{q}」' for q in missed_queries)}未检索到新的可绑定原文片段"
        )
    elif missed_queries:
        gaps.append(
            f"检索词{'、'.join(f'「{q}」' for q in missed_queries)}未新增材料（已在同范围更换查询补查）"
        )

    # 合并候选池（至多 8 条，为新找到的材料保留至多 4 个席位）
    if len(found_new) + len(saved_valid) > MAX_EVIDENCE_ITEMS:
        keep_found = found_new[: min(len(found_new), 4)]
        keep_saved = saved_valid[: MAX_EVIDENCE_ITEMS - len(keep_found)]
        merged_pool = keep_saved + keep_found
    else:
        merged_pool = saved_valid + found_new

    numbered_pool: list[dict[str, Any]] = []
    pre_step2_changes: list[dict[str, Any]] = []
    pre_step2_change_keys: set[tuple[Any, ...]] = {
        evidence.ref_identity(it["ref"]) for it in saved_non_current
    }

    # ------------------------------------------------------------ 阶段 4：第二步前实时重核 + 模型归纳（不把已撤出/变化材料送入第二步）
    skip_step2_due_to_review = False
    if initial_scope_issue is None and (merged_pool or has_next_step or decisions_list):
        if not ctrl.can_call_model():
            for idx, entry in enumerate(merged_pool[:MAX_EVIDENCE_ITEMS], start=1):
                numbered_pool.append({
                    **entry,
                    "id": f"E{idx}",
                    "origin_label": "上次使用" if entry["origin"] == "saved" else "这次找到",
                    "snippet": entry["snippet"][:280],
                })
            if not step1_auth.get("reason") and ctrl.remaining_work_s() <= 0.5:
                degrade_reasons.append("已接近 20 秒处理截止线，跳过模型归纳，保留已验证内容。")
        else:
            # 组装第二步模型输入前：独立短事务重核任务版本、范围、决定与每一条待送入引用的当前状态
            pre_refs = [RefInput(**entry["ref"]) for entry in merged_pool]
            with evidence.readonly_snapshot(conn):
                pre_review = tasks.review_selection(
                    conn,
                    ReviewRequest(
                        task_id=resolved_task_id,
                        base_revision=initial_revision,
                        references=pre_refs,
                    ),
                )
                if pre_review.get("stale_revision"):
                    raise PaError(
                        409,
                        "revision_conflict",
                        "任务在整理期间已更新至新版本，已放弃基于旧版本的整理结果，请刷新后重试。",
                        {"current_revision": pre_review.get("current_revision")},
                    )
                decisions_list, decisions_total = _load_decisions_safe(conn, resolved_task_id)
                initial_decision_sig = _decisions_fingerprint(decisions_list)

            pre_scope_issue = pre_review.get("scope_issue")
            pre_items = list(pre_review.get("items") or [])
            pre_mismatch = len(pre_items) != len(merged_pool) or any(
                evidence.ref_identity(v["ref"]) != evidence.ref_identity(src["ref"])
                for v, src in zip(pre_items, merged_pool)
            )
            if pre_scope_issue is not None or pre_mismatch:
                initial_scope_issue = pre_scope_issue or initial_scope_issue
                skip_step2_due_to_review = True
                for entry in merged_pool:
                    e_ref = strict_ref_dict(entry["ref"])
                    e_key = evidence.ref_identity(e_ref)
                    if e_key not in pre_step2_change_keys:
                        pre_step2_change_keys.add(e_key)
                        pre_step2_changes.append(
                            _project_non_current(
                                origin=entry["origin"],
                                name=entry["name"],
                                state="unavailable",
                                reason=(pre_scope_issue or {}).get("code") or "incomplete_review",
                                saved_version_id=e_ref["version_id"],
                                current_version_id=None,
                                page=entry.get("page"),
                                sheet=entry.get("sheet"),
                                ref=e_ref,
                            )
                        )
                degrade_reasons.append(
                    f"原知识库范围不可用（{pre_scope_issue['message']}），已终止模型分析并清理旧引用。"
                    if pre_scope_issue is not None
                    else "第二步前原文复核不完整，已暂停模型分析并保留安全状态。"
                )
            else:
                rebuilt_pool: list[dict[str, Any]] = []
                for entry, v_item in zip(merged_pool, pre_items):
                    v_ref = strict_ref_dict(v_item["ref"])
                    v_ident = evidence.ref_identity(v_ref)
                    v_state = str(v_item.get("state") or "unavailable")
                    v_name = Path(str(v_item.get("current_name") or v_item.get("name") or entry["name"])).name
                    if v_state == "current" and v_item.get("snippet"):
                        rebuilt_pool.append({
                            **entry,
                            "name": v_name,
                            "ext": v_item.get("ext") or entry.get("ext"),
                            "page": v_item.get("page"),
                            "sheet": v_item.get("sheet"),
                            "snippet": str(v_item["snippet"])[:280],
                            "ref": v_ref,
                        })
                        if entry["origin"] == "saved":
                            initial_saved_state_sig[v_ident] = (
                                v_state,
                                v_item.get("reason"),
                                v_ref["version_id"],
                                v_ref["quote_hash"],
                            )
                    else:
                        if v_ident not in pre_step2_change_keys:
                            pre_step2_change_keys.add(v_ident)
                            pre_step2_changes.append(
                                _project_non_current(
                                    origin=entry["origin"],
                                    name=v_name,
                                    state=v_state,
                                    reason=v_item.get("reason"),
                                    saved_version_id=v_item.get("saved_version_id") or v_ref["version_id"],
                                    current_version_id=v_item.get("current_version_id"),
                                    page=v_item.get("page"),
                                    sheet=v_item.get("sheet"),
                                    ref=v_ref,
                                )
                            )
                for idx, entry in enumerate(rebuilt_pool[:MAX_EVIDENCE_ITEMS], start=1):
                    numbered_pool.append({
                        **entry,
                        "id": f"E{idx}",
                        "origin_label": "上次使用" if entry["origin"] == "saved" else "这次找到",
                    })

            if not skip_step2_due_to_review:
                valid_pool_assets = list(dict.fromkeys(it["ref"]["asset_id"] for it in numbered_pool))
                with evidence.readonly_snapshot(conn):
                    step2_auth = resume_model.authorize_resume_model(
                        conn,
                        source_id=task_source_id,
                        asset_ids=valid_pool_assets,
                    )
                if not step2_auth["allowed"]:
                    if step2_auth.get("reason") and step2_auth["reason"] not in degrade_reasons:
                        degrade_reasons.append(step2_auth["reason"])
                else:
                    dec_summaries = [
                        f"{d['created_at'][:10]} {d['choice_label']}（理由：{'缺失' if d['rationale_missing'] else d['rationale']}）"
                        for d in decisions_list[:3]
                    ]
                    step2_res, err_code, err_reason = resume_model.synthesize_suggestion(
                        conn,
                        auth=step2_auth,
                        budget=ctrl,
                        message=req.message,
                        goal=cp["goal"],
                        progress=progress_text,
                        next_step=next_step_text,
                        decisions_summary=dec_summaries,
                        evidence_pool=numbered_pool,
                        gaps=gaps,
                    )
                    if step2_res is not None:
                        used_model = True
                        model_step2_result = step2_res
                    elif err_reason and err_reason not in degrade_reasons:
                        degrade_reasons.append(err_reason)
    else:
        for idx, entry in enumerate(merged_pool[:MAX_EVIDENCE_ITEMS], start=1):
            numbered_pool.append({
                **entry,
                "id": f"E{idx}",
                "origin_label": "上次使用" if entry["origin"] == "saved" else "这次找到",
                "snippet": entry["snippet"][:280],
            })

    # ------------------------------------------------------------ 阶段 5：返回前最终 review_selection 实时复核
    final_status = "ready"
    final_mode = "assisted" if (used_model and model_step2_result is not None) else "local"
    final_evidence: list[dict[str, Any]] = []
    final_changes: list[dict[str, Any]] = [*saved_non_current, *pre_step2_changes]
    final_change_keys: set[tuple[Any, ...]] = {
        evidence.ref_identity(it["ref"]) for it in final_changes
    }
    checked_at = store.now_iso_us()
    final_decisions = decisions_list
    final_decisions_total = decisions_total
    final_scope_issue = initial_scope_issue

    if (numbered_pool or model_step2_result is not None) and ctrl.remaining_total_s() <= 0.15:
        # 24s 总预算耗尽，来不及完成最终核验：丢弃模型建议和未复核摘录，返回安全 partial
        final_status = "partial"
        final_mode = "local"
        model_step2_result = None
        degrade_reasons.append("已达本次响应时限，未完成最终原文复核，暂不展示未复核摘录。")
        gaps.append("受响应时限限制，本次未返回原文摘录，可点击“重新整理”完成核验。")
    elif numbered_pool or initial_scope_issue is None:
        refs_to_verify = [RefInput(**entry["ref"]) for entry in numbered_pool]
        with evidence.readonly_snapshot(conn):
            final_review = tasks.review_selection(
                conn,
                ReviewRequest(
                    task_id=resolved_task_id,
                    base_revision=initial_revision,
                    references=refs_to_verify,
                ),
            )
            checked_at = final_review["checked_at"]
            final_scope_issue = final_review.get("scope_issue")
            if final_review.get("stale_revision"):
                raise PaError(
                    409,
                    "revision_conflict",
                    "任务在整理期间已更新至新版本，已放弃基于旧版本的整理结果，请刷新后重试。",
                    {"current_revision": final_review.get("current_revision")},
                )
            final_decisions, final_decisions_total = _load_decisions_safe(conn, resolved_task_id)

        final_dec_sig = _decisions_fingerprint(final_decisions)
        verified_items = list(final_review.get("items") or [])
        identity_mismatch = len(verified_items) != len(numbered_pool) or any(
            evidence.ref_identity(v["ref"]) != evidence.ref_identity(src["ref"])
            for v, src in zip(verified_items, numbered_pool)
        )

        if identity_mismatch:
            final_status = "partial"
            final_mode = "local"
            model_step2_result = None
            degrade_reasons.append("最终原文复核结果不完整或身份不一致，已清空缓存原文并停用模型建议。")
        else:
            drifted = (
                (final_scope_issue or {}).get("code") != (initial_scope_issue or {}).get("code")
                or final_dec_sig != initial_decision_sig
            )
            cited_by_model = set((model_step2_result or {}).get("selected_ids") or [])

            for pool_entry, v_item in zip(numbered_pool, verified_items):
                v_ref = strict_ref_dict(v_item["ref"])
                v_ident = evidence.ref_identity(v_ref)
                v_state = str(v_item.get("state") or "unavailable")
                v_reason = v_item.get("reason")
                v_name = Path(str(v_item.get("current_name") or v_item.get("name") or pool_entry["name"])).name

                if pool_entry["origin"] == "saved":
                    prev_sig = initial_saved_state_sig.get(v_ident)
                    cur_sig = (v_state, v_reason, v_ref["version_id"], v_ref["quote_hash"])
                    if prev_sig != cur_sig:
                        drifted = True

                if v_state == "current" and final_scope_issue is None and v_item.get("snippet"):
                    if (v_ref["version_id"], v_ref["quote_hash"]) != (
                        pool_entry["ref"]["version_id"],
                        pool_entry["ref"]["quote_hash"],
                    ):
                        drifted = True
                    final_evidence.append({
                        "id": pool_entry["id"],
                        "origin": pool_entry["origin"],
                        "origin_label": pool_entry["origin_label"],
                        "name": v_name,
                        "ext": v_item.get("ext") or pool_entry.get("ext"),
                        "page": v_item.get("page"),
                        "sheet": v_item.get("sheet"),
                        "snippet": str(v_item["snippet"])[:280],
                        "state": "current",
                        "state_label": state_label("current"),
                        "matched_queries": pool_entry.get("matched_queries") or [],
                        "model_selected": bool(model_step2_result is not None and pool_entry["id"] in cited_by_model),
                        "ref": v_ref,
                    })
                else:
                    # 只要本轮送入第二步的任一片段已撤出或状态变化，即便模型只复述其中事实而未标注编号，也必须丢弃旧模型输出
                    drifted = True
                    if v_ident not in final_change_keys:
                        final_change_keys.add(v_ident)
                        final_changes.append(
                            _project_non_current(
                                origin=pool_entry["origin"],
                                name=v_name,
                                state=v_state,
                                reason=v_reason,
                                saved_version_id=v_item.get("saved_version_id") or v_ref["version_id"],
                                current_version_id=v_item.get("current_version_id"),
                                page=v_item.get("page"),
                                sheet=v_item.get("sheet"),
                                ref=v_ref,
                            )
                        )

            final_valid_ids = {ev["id"] for ev in final_evidence}
            if model_step2_result is not None and not set(model_step2_result.get("selected_ids") or []).issubset(final_valid_ids):
                drifted = True

            if drifted and model_step2_result is not None:
                model_step2_result = None
                final_mode = "local"
                final_status = "partial"
                for ev in final_evidence:
                    ev["model_selected"] = False
                degrade_reasons.append("整理期间发给模型的依据、范围或历史决定状态发生变化，已放弃旧模型建议并退回最新复核结果。")

    # 合并最终建议
    if model_step2_result is not None and final_mode == "assisted":
        suggestion = {
            "source": "model",
            "action": model_step2_result["action"],
            "basis": model_step2_result["basis"],
            "evidence_ids": model_step2_result["selected_ids"],
            "insufficient_evidence": model_step2_result["insufficient_evidence"],
        }
        for extra_g in model_step2_result.get("gaps") or []:
            if extra_g not in gaps:
                gaps.append(extra_g)
        reason_text = None
    else:
        final_mode = "local"
        suggestion = _local_suggestion(
            has_next_step=has_next_step,
            next_step=next_step_text,
            evidence_items=final_evidence,
            evidence_changes=final_changes,
            decisions_list=final_decisions,
            scope_issue=final_scope_issue,
            source_label=task_meta["source_label"],
        )
        reason_text = "；".join(dict.fromkeys(degrade_reasons)) if degrade_reasons else "仅使用本地任务记忆与规则检索整理"

    if not final_evidence and final_changes and final_status == "ready":
        final_status = "partial"

    return {
        "status": final_status,
        "mode": final_mode,
        "reason": reason_text,
        "original_message": req.message,
        "scope": {
            "source_id": task_source_id,
            "source_label": scope_display,
            "scope_issue": final_scope_issue,
        },
        "candidates": [],
        "candidate_total": 0,
        "candidate_offset": 0,
        "has_more_candidates": False,
        "task": {
            "task_id": task_meta["task_id"],
            "source_id": task_source_id,
            "source_label": scope_display,
            "revision": initial_revision,
            "saved_at": cp["saved_at"],
            "updated_at": task_meta["updated_at"],
        },
        "checkpoint": {
            "goal": cp["goal"],
            "hard_constraints": hard_constraints,
            "progress": progress_text,
            "has_progress": has_progress,
            "next_step": next_step_text,
            "has_next_step": has_next_step,
            "saved_at": cp["saved_at"],
            "draft_notice": "基于上次保存，未包含当前草稿",
        },
        "history": history_items,
        "decisions": final_decisions,
        "decisions_total": final_decisions_total,
        "evidence": final_evidence,
        "evidence_changes": final_changes,
        "gaps": gaps,
        "suggestion": suggestion,
        "checked_at": checked_at,
        "stats": {
            "elapsed_ms": ctrl.elapsed_ms(),
            "retrieval_calls": ctrl.retrieval_calls,
            "model_calls": ctrl.model_calls,
            "queries_tried": queries_tried,
            "found_new_count": len([e for e in final_evidence if e["origin"] == "found"]),
            "saved_ref_count": len(initial_review.get("items") or []),
            "current_evidence_count": len(final_evidence),
            "changed_ref_count": len(final_changes),
        },
    }
