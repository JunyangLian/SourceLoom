"""代理式检索：拆解复杂问题，全库分路检索、读原文，再综合成带引用的回答。

流程固定为「拆解 → 分路检索 → 选读 → 读原文 → 综合」，模型只在两处做判断
（拆解问题、挑选要读的片段），其余步骤由代码控制，避免多轮自由规划失控。
没有配置模型、项目禁止外发或模型输出不合法时，自动退化为
「检索 + 知识包 + 模板汇总」，保证离线也有可用结果。

对外只暴露 `run()`；它逐步产出事件字典，由接口层转成 SSE。
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from typing import Iterator

from . import intelligence, indexer, knowledge, knowledge_pack, model_settings, search

MAX_SUB_QUESTIONS = 4
MAX_SEARCHES_PER_SUB = 2
MAX_READS = 8
READ_CHARS = 4000
MAX_EVIDENCE_CHARS = 30_000
MAX_MODEL_CALLS = 6
# 推理型模型会把思维链也算进 max_tokens，低于这个值容易把 JSON 截断。
MODEL_MAX_TOKENS = 4000
DEFAULT_TIMEOUT = 120.0
CANDIDATES_PER_SEARCH = 10
MIN_HITS_PER_SUB = 3

PLAN_SYSTEM = (
    "你是资料检索规划助手。把用户的问题拆成 2–4 个可以独立检索的子问题，"
    "每个子问题给 1–2 个适合全文检索的关键词短语（不要写整句、不要标点）。"
    "如果用户的问题是在追问（含「那…呢」「这个」「它」等指代），"
    "先结合此前问答把指代补全，再拆成可以独立检索的子问题。"
    "问题本身简单、只需要查一个主题时，把 simple 设为 true 并只给一个子问题。\n"
    '只输出 JSON：{"simple": true, "sub_questions": '
    '[{"question": "子问题", "queries": ["关键词", "关键词"]}]}\n'
    "不要输出解释或 JSON 以外的内容。"
)

REWRITE_SYSTEM = (
    "你是问题改写助手。结合此前的问答，把用户的最新问题改写成不依赖上下文、"
    "包含具体对象名称的完整问题；只做改写，不要回答问题，不要保留"
    "「那」「它」「这个」「上述」等指代。\n"
    '只输出 JSON：{"question": "改写后的问题"}\n'
    "不要输出解释。"
)

PICK_SYSTEM = (
    "你是资料筛选助手。下面是若干子问题及其候选片段（下标、文件名、摘要）。"
    "为每个子问题挑选最能回答它的片段，每个子问题最多 2 个，全局最多 8 个。"
    "只挑与子问题直接相关的内容，宁缺毋滥。\n"
    '只输出 JSON：{"picks": [{"sub": 1, "indexes": [0, 2]}]}\n'
    "sub 是子问题序号（从 1 开始），indexes 是该子问题候选列表的下标（从 0 开始）。"
    "没有合适片段就输出空数组。不要输出解释。"
)

ANSWER_SYSTEM = (
    "你是知识库问答助手。只依据给定的证据回答，不得新增证据以外的内容。\n"
    "要求：\n"
    "1. 先给一段总结论，再按子问题分点回答；\n"
    "2. 每个结论句末标注证据编号，格式为 [1] 或 [1][3]，编号必须是给定证据的编号；\n"
    "3. 不同证据说法不一致时，单独写一段指出分歧；\n"
    "4. 某个子问题没有证据时，明确写「知识库中未找到」，不要编造；\n"
    "5. 用中文回答，不要使用 Markdown 表格。\n"
    '只输出 JSON：{"answer": [["小标题或空字符串", "段落文本"]], '
    '"gaps": ["没有证据的子问题"], "conflicts": ["不一致之处"]}\n'
    "如果无法输出上述 JSON，就直接输出纯文本回答，用「## 小标题」分段。"
    "不要输出解释。"
)

# 三种降级原因分开说明，避免把「检索为空」误报成「没有模型」。
NO_MODEL_NOTE = "未配置可用模型，以下为按检索结果整理的内容。"
MODEL_FAILED_NOTE = "模型这次没有返回可用回答，以下为按检索结果整理的内容。"
NO_EVIDENCE_NOTE = "没有检索到可用的原文证据，以下为检索概况。"

_CITE = re.compile(r"\[(\d{1,3})\]")
_PAGE_MARK = "—— 第 {page} 页 ——"


def _env_number(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return default
    return max(low, min(value, high))


def _limits() -> dict:
    return {
        "sub_questions": int(_env_number("SHIYUAN_AGENT_MAX_SUB", MAX_SUB_QUESTIONS, 1, 4)),
        "reads": int(_env_number("SHIYUAN_AGENT_MAX_READS", MAX_READS, 1, 16)),
        "chars": int(_env_number("SHIYUAN_AGENT_MAX_CHARS", MAX_EVIDENCE_CHARS, 4000, 60_000)),
        "timeout": _env_number("SHIYUAN_AGENT_TIMEOUT", DEFAULT_TIMEOUT, 10, 600),
    }


def _now() -> float:
    return time.perf_counter()


class _Budget:
    """单次请求的预算：调用次数、读取次数、证据字数与总耗时。"""

    def __init__(self, limits: dict) -> None:
        self.started = _now()
        self.deadline = self.started + limits["timeout"]
        self.steps = 0
        self.reads = 0
        self.chars = 0
        self.model_calls = 0

    def expired(self) -> bool:
        return _now() > self.deadline

    def usage(self) -> dict:
        return {
            "steps": self.steps,
            "reads": self.reads,
            "chars": self.chars,
            "ms": round((_now() - self.started) * 1000),
            "model_calls": self.model_calls,
        }


def _call(settings: dict, system: str, user: str, budget: _Budget, *,
          json_mode: bool = True, max_tokens: int | None = None) -> str:
    """调用模型；受总预算与耗时限制，超限直接抛错由调用方降级。"""
    if budget.model_calls >= MAX_MODEL_CALLS:
        raise RuntimeError("模型调用已达上限")
    if budget.expired():
        raise RuntimeError("已超过本次请求的时间上限")
    budget.model_calls += 1
    timeout = max(5.0, min(knowledge.timeout(), budget.deadline - _now()))
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
    return knowledge._request(settings, messages, timeout,
                              json_mode=json_mode,
                              max_tokens=max_tokens or MODEL_MAX_TOKENS)


def _json_call(settings: dict, system: str, user: str, budget: _Budget) -> dict | None:
    """解析失败重试一次；两次都失败返回 None，由调用方按无模型流程处理。"""
    for _ in range(2):
        try:
            return knowledge._parse_json(_call(settings, system, user, budget))
        except Exception:
            continue
    return None


def _history_text(history: list[dict] | None) -> str:
    """把最近几轮问答压缩成短文本，只用于理解追问里的指代。"""
    lines: list[str] = []
    for turn in (history or [])[-3:]:
        question = str(turn.get("question") or "").strip()[:200]
        answer = str(turn.get("answer") or "").strip()[:400]
        if question:
            lines.append(f"问：{question}")
        if answer:
            lines.append(f"答：{answer}")
    return "\n".join(lines)


def _rewrite(settings: dict, question: str, history: list[dict] | None,
             budget: _Budget) -> str | None:
    """把「那…呢」这类追问改写成独立问题；只尝试一次，失败就用原问题检索。"""
    context = _history_text(history)
    if not context:
        return None
    user = f"最新问题：{question}\n\n此前的问答：\n{context}"
    try:
        payload = knowledge._parse_json(
            _call(settings, REWRITE_SYSTEM, user, budget))
    except Exception:
        return None
    rewritten = str(payload.get("question") or "").strip()
    if not rewritten or rewritten == question:
        return None
    return rewritten[:400]


def _plan(settings: dict, question: str, history: list[dict] | None,
          budget: _Budget, limits: dict) -> list[dict] | None:
    """拆解问题；返回 None 表示沿用「整句当作一个子问题」。"""
    user = question
    context = _history_text(history)
    if context:
        user = f"{question}\n\n此前的问答（只用于理解指代）：\n{context}"
    payload = _json_call(settings, PLAN_SYSTEM, user, budget)
    if not payload or payload.get("simple"):
        return None
    subs: list[dict] = []
    for item in payload.get("sub_questions") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("question") or "").strip()
        queries = [str(value).strip() for value in (item.get("queries") or [])
                   if str(value).strip()]
        if not text:
            continue
        subs.append({"question": text[:200], "queries": queries[:2] or [text]})
        if len(subs) >= limits["sub_questions"]:
            break
    return subs or None


def _filters(source_id: str | None, ext: str | None,
             mtime_days: int | None) -> dict:
    mtime_after_ns = (
        time.time_ns() - max(1, min(mtime_days, 3650)) * 86_400_000_000_000
        if mtime_days else None
    )
    return {"source_id": source_id, "ext": ext, "mtime_after_ns": mtime_after_ns}


def _search(conn: sqlite3.Connection, query: str, filters: dict) -> list[dict]:
    result = search.search(
        conn, query, limit=CANDIDATES_PER_SEARCH,
        source_id=filters["source_id"], ext=filters["ext"],
        mtime_after_ns=filters["mtime_after_ns"], use_family=False)
    return result.get("items") or []


def _key(item: dict) -> tuple:
    """同一文件 + 同一分块视为同一条证据。"""
    return (item.get("location_id") or "", item.get("chunk_id") or "")


def _overlaps(left: dict, right: dict) -> bool:
    """同一文件内两个证据区间是否重叠；用于读取前去掉重复片段。"""
    if left.get("location_id") != right.get("location_id"):
        return False
    if left.get("chunk_id") and left.get("chunk_id") == right.get("chunk_id"):
        return True
    a, b = left.get("range") or {}, right.get("range") or {}
    if a.get("kind") == "page" and b.get("kind") == "page":
        return a.get("page") == b.get("page")
    if a.get("kind") == "text" and b.get("kind") == "text":
        return (int(a.get("startOffset") or 0) < int(b.get("endOffset") or 0)
                and int(b.get("startOffset") or 0) < int(a.get("endOffset") or 0))
    return False


def _window(full: str, item: dict, max_chars: int) -> str:
    """按命中位置截取原文窗口：优先定位摘要，其次字符区间，最后按页。"""
    start = -1
    snippet = (item.get("snippet") or "").strip()
    if snippet:
        start = full.find(snippet[:80])
        if start >= 0:
            start = max(0, start - 1200)
    if start < 0:
        span = item.get("range") or {}
        if span.get("kind") == "text":
            start = max(0, int(span.get("startOffset") or 0) - 1200)
        elif span.get("kind") == "page":
            marker = _PAGE_MARK.format(page=span.get("page"))
            start = full.find(marker)
            start = 0 if start < 0 else start
        else:
            start = 0
    end = min(len(full), start + max_chars)
    head = "…" if start > 0 else ""
    tail = "…" if end < len(full) else ""
    return head + full[start:end] + tail


def _pick(settings: dict, subs: list[dict], candidates: list[list[dict]],
          budget: _Budget, limits: dict) -> list[list[dict]]:
    """让模型挑选要读的片段；失败或超出预算时按排名取前两个。"""
    def ranked(sub_index: int) -> list[dict]:
        return candidates[sub_index][:2]

    if settings is None or not any(candidates):
        return [ranked(index) for index in range(len(subs))]

    lines: list[str] = []
    for index, items in enumerate(candidates):
        lines.append(f"子问题 {index + 1}：{subs[index]['question']}")
        for offset, item in enumerate(items[:6]):
            summary = (item.get("snippet") or "").replace("\n", " ")[:160]
            lines.append(f"  下标 {offset}｜{item.get('name')}｜{summary}")
    payload = _json_call(settings, PICK_SYSTEM, "\n".join(lines), budget)
    if not payload:
        return [ranked(index) for index in range(len(subs))]

    chosen: list[list[dict]] = [[] for _ in subs]
    read_total = 0
    for entry in payload.get("picks") or []:
        if not isinstance(entry, dict):
            continue
        try:
            sub_index = int(entry.get("sub")) - 1
        except (TypeError, ValueError):
            continue
        if sub_index < 0 or sub_index >= len(subs):
            continue
        for raw in entry.get("indexes") or []:
            try:
                offset = int(raw)
            except (TypeError, ValueError):
                continue
            if offset < 0 or offset >= len(candidates[sub_index]):
                continue
            if read_total >= limits["reads"]:
                break
            item = candidates[sub_index][offset]
            if any(_overlaps(item, kept) for kept in chosen[sub_index]):
                continue
            chosen[sub_index].append(item)
            read_total += 1
            if len(chosen[sub_index]) >= 2:
                break
    # 模型漏掉的子问题补上排名第一的片段，避免整段空着。
    for index, picked in enumerate(chosen):
        if not picked and candidates[index] and read_total < limits["reads"]:
            chosen[index].append(candidates[index][0])
            read_total += 1
    return chosen


def _evidence_text(subs: list[dict], windows: list[dict]) -> str:
    lines = ["子问题："]
    for index, sub in enumerate(subs):
        lines.append(f"{index + 1}. {sub['question']}")
    lines.append("")
    lines.append("证据：")
    for window in windows:
        head = f"[{window['n']}] {window['name']}"
        if window.get("page"):
            head += f" 第 {window['page']} 页"
        lines.append(head)
        lines.append(window["text"])
        lines.append("")
    return "\n".join(lines)


def _split_plain(text: str) -> list[list[str]]:
    """把纯文本回答按 Markdown 小标题拆成段落，供弱模型兜底使用。"""
    sections: list[list[str]] = []
    title = ""
    body: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if title or body:
                sections.append([title, "\n".join(body).strip()])
            title = stripped.lstrip("#").strip()
            body = []
        elif stripped:
            body.append(line.rstrip())
    if title or body:
        sections.append([title, "\n".join(body).strip()])
    return [[item_title, item_body] for item_title, item_body in sections if item_body]


def _sections_of(payload: dict) -> list[list[str]]:
    """兼容模型常见的几种回答结构：数组、纯字符串、对象或改写过的键名。"""
    raw = payload.get("answer")
    if raw is None:
        for key in ("sections", "answer_sections", "response", "text", "result"):
            if key in payload:
                raw = payload[key]
                break
    if isinstance(raw, str):
        return _split_plain(raw)
    if isinstance(raw, dict):
        raw = [raw]
    sections: list[list[str]] = []
    for entry in raw or []:
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            body = str(entry[1] or "").strip()
            if body:
                sections.append([str(entry[0] or "").strip(), body])
        elif isinstance(entry, dict):
            body = str(entry.get("text") or entry.get("body")
                       or entry.get("content") or "").strip()
            if body:
                sections.append([str(entry.get("title") or "").strip(), body])
        elif isinstance(entry, str) and entry.strip():
            sections.append(["", entry.strip()])
    return sections


def _compose(settings: dict, question: str, subs: list[dict],
             windows: list[dict], budget: _Budget) -> tuple | None:
    """一次生成跨文件回答；结构不合法时返回 None 交给模板汇总。"""
    user = f"用户的问题：{question}\n\n{_evidence_text(subs, windows)}"
    try:
        content = _call(settings, ANSWER_SYSTEM, user, budget,
                        max_tokens=max(MODEL_MAX_TOKENS,
                                       int(settings.get("max_tokens") or 0)))
    except Exception:
        return None
    payload = None
    try:
        payload = knowledge._parse_json(content)
    except Exception:
        payload = None
    sections = _sections_of(payload) if payload else []
    if not sections:
        # 弱模型可能直接输出纯文本，或返回空数组；纯文本按小标题拆段。
        text = (content or "").strip()
        if text and not text.startswith("{"):
            sections = _split_plain(text)
    if not sections:
        return None
    gaps = [str(value).strip() for value in ((payload or {}).get("gaps") or [])
            if str(value).strip()]
    conflicts = [str(value).strip() for value in ((payload or {}).get("conflicts") or [])
                 if str(value).strip()]
    return sections, gaps, conflicts


def _fallback(subs: list[dict], windows: list[dict],
              pack: dict | None, note: str) -> tuple:
    """无模型时的模板汇总：按子问题列出命中片段，附知识包的冲突与缺失。"""
    grouped: dict[int, list[dict]] = {}
    for window in windows:
        grouped.setdefault(window["sub"], []).append(window)
    sections: list[list[str]] = [["", note]]
    gaps: list[str] = []
    for index, sub in enumerate(subs):
        items = grouped.get(index + 1) or []
        if not items:
            gaps.append(sub["question"])
            sections.append([sub["question"], "知识库中未找到相关内容。"])
            continue
        parts: list[str] = []
        for window in items:
            snippet = (window.get("snippet") or window["text"])
            snippet = " ".join(snippet.split())[:200]
            parts.append(f"「{window['name']}」提到：{snippet} [{window['n']}]")
        sections.append([sub["question"], "\n".join(parts)])
    if pack:
        facts = [fact.get("statement") for fact in (pack.get("facts") or [])
                 if fact.get("statement")]
        if facts:
            sections.append(["知识包中的结构化事实",
                             "\n".join(f"- {fact}" for fact in facts[:6])])
        conflicts = [str(value) for value in (pack.get("conflicts") or []) if str(value)]
        if conflicts:
            sections.append(["知识包检测到的分歧",
                             "\n".join(f"- {value}" for value in conflicts[:4])])
    return sections, gaps, []


def _validate(sections: list[list[str]], total: int) -> tuple[list[list[str]], list[int]]:
    """删除不存在的引用编号，并按首次出现顺序重新编号。"""
    order: list[int] = []

    def replace(match: re.Match) -> str:
        number = int(match.group(1))
        if number < 1 or number > total:
            return ""
        if number not in order:
            order.append(number)
        return f"[{order.index(number) + 1}]"

    fixed = [[title, _CITE.sub(replace, body)] for title, body in sections]
    return fixed, order


def run(conn: sqlite3.Connection, question: str, *,
        source_id: str | None = None, ext: str | None = None,
        mtime_days: int | None = None,
        history: list[dict] | None = None) -> Iterator[dict]:
    """逐步产出事件：plan → step/step_done → answer → done；出错时产出 error。"""
    limits = _limits()
    budget = _Budget(limits)
    text = (question or "").strip()
    if not text:
        yield {"type": "error", "message": "问题不能为空"}
        return
    try:
        resolved = intelligence.resolve(conn, "agentic_rag")
        settings = model_settings.load_settings(conn) if resolved["allowed"] else None
        mode = "model" if settings is not None else "fallback"
        filters = _filters(source_id, ext, mtime_days)

        # 追问先改写成独立问题，否则「那它呢」这类指代会检索不到东西。
        search_text = text
        if settings is not None and history:
            try:
                search_text = _rewrite(settings, text, history, budget) or text
            except Exception:
                search_text = text

        subs = None
        if settings is not None:
            try:
                subs = _plan(settings, search_text, history, budget, limits)
            except Exception:
                subs = None
        if not subs:
            subs = [{"question": search_text, "queries": [search_text]}]
        yield {"type": "plan",
               "sub_questions": [{"question": sub["question"],
                                  "queries": sub["queries"]} for sub in subs],
               "rewritten": search_text if search_text != text else None,
               "mode": mode}

        # 分路检索：每个子问题独立检索，命中不足时用第二个检索词补一次。
        candidates: list[list[dict]] = []
        for index, sub in enumerate(subs):
            items: list[dict] = []
            keys: set[tuple] = set()
            for query in sub["queries"][:MAX_SEARCHES_PER_SUB]:
                if budget.expired():
                    break
                budget.steps += 1
                step_id = budget.steps
                yield {"type": "step", "id": step_id, "tool": "search",
                       "label": f"检索「{query}」", "sub": index + 1}
                started = _now()
                try:
                    found = _search(conn, query, filters)
                except Exception:
                    found = []
                for item in found:
                    key = _key(item)
                    if key in keys:
                        continue
                    keys.add(key)
                    items.append(item)
                yield {"type": "step_done", "id": step_id,
                       "summary": f"命中 {len(found)} 段",
                       "ms": round((_now() - started) * 1000),
                       "count": len(found)}
                if len(items) >= MIN_HITS_PER_SUB:
                    break
            candidates.append(items)

        # 选读：模型只决定读哪些片段，读取数量与字数由预算控制。
        try:
            picks = _pick(settings, subs, candidates, budget, limits)
        except Exception:
            picks = [items[:2] for items in candidates]

        windows: list[dict] = []
        for index, picked in enumerate(picks):
            for item in picked:
                if len(windows) >= limits["reads"] or budget.chars >= limits["chars"]:
                    break
                if any(_overlaps(item, window) for window in windows):
                    continue
                budget.steps += 1
                step_id = budget.steps
                yield {"type": "step", "id": step_id, "tool": "read",
                       "label": f"读取「{item.get('name') or '文件'}」", "sub": index + 1}
                started = _now()
                try:
                    document = indexer.location_text(conn, item["location_id"])
                    window_text = _window(document["text"], item, READ_CHARS)
                except Exception as exc:
                    yield {"type": "step_done", "id": step_id,
                           "summary": f"读取失败：{exc}",
                           "ms": round((_now() - started) * 1000), "count": 0}
                    continue
                budget.reads += 1
                budget.chars += len(window_text)
                windows.append({
                    "n": len(windows) + 1,
                    "sub": index + 1,
                    "location_id": item.get("location_id"),
                    "asset_id": item.get("asset_id"),
                    "name": item.get("name"),
                    "rel_path": item.get("rel_path"),
                    "ext": item.get("ext"),
                    "page": item.get("page"),
                    "range": item.get("range"),
                    "snippet": item.get("snippet"),
                    "text": window_text,
                })
                yield {"type": "step_done", "id": step_id,
                       "summary": f"{len(window_text)} 字",
                       "ms": round((_now() - started) * 1000), "count": 1}

        # 综合：有模型就让模型写，没有或失败就用模板汇总。
        composed = None
        note = None
        if windows and settings is not None:
            try:
                composed = _compose(settings, text, subs, windows, budget)
            except Exception:
                composed = None
        if composed:
            sections, gaps, conflicts = composed
            if not gaps:
                covered = {window["sub"] for window in windows}
                gaps = [sub["question"] for index, sub in enumerate(subs)
                        if index + 1 not in covered]
        else:
            mode = "fallback"
            note = (NO_MODEL_NOTE if settings is None
                    else MODEL_FAILED_NOTE if windows else NO_EVIDENCE_NOTE)
            try:
                pack = knowledge_pack.build(conn, text, limit=6, max_chars=4000)
            except Exception:
                pack = None
            sections, gaps, conflicts = _fallback(subs, windows, pack, note)

        sections, order = _validate(sections, len(windows))
        by_number = {window["n"]: window for window in windows}
        citations = []
        files: list[dict] = []
        counted: dict[str, dict] = {}
        for position, old in enumerate(order, 1):
            window = by_number.get(old)
            if window is None:
                continue
            citations.append({
                "n": position,
                "location_id": window["location_id"],
                "asset_id": window["asset_id"],
                "name": window["name"],
                "rel_path": window["rel_path"],
                "ext": window["ext"],
                "page": window["page"],
                "range": window["range"],
                "snippet": window["snippet"],
                "sub": window["sub"],
            })
            location_id = window["location_id"] or ""
            if location_id not in counted:
                counted[location_id] = {"name": window["name"],
                                        "rel_path": window["rel_path"],
                                        "ext": window["ext"],
                                        "location_id": location_id, "cited": 0}
                files.append(counted[location_id])
            counted[location_id]["cited"] += 1

        # 证据列表：返回所有读取过的片段，被回答引用的带上新编号，便于前端分组展示。
        cite_of = {old: position for position, old in enumerate(order, 1)}
        evidence = [{
            "n": window["n"],
            "cite": cite_of.get(window["n"]),
            "location_id": window["location_id"],
            "name": window["name"],
            "rel_path": window["rel_path"],
            "ext": window["ext"],
            "page": window["page"],
            "range": window["range"],
            "snippet": window["snippet"],
            "sub": window["sub"],
        } for window in windows]

        yield {"type": "answer", "mode": mode, "note": note, "answer": sections,
               "citations": citations, "evidence": evidence,
               "gaps": gaps, "conflicts": conflicts, "files": files}
        yield {"type": "done", "usage": budget.usage()}
    except Exception as exc:  # 流已经建立，错误只能作为事件返回
        yield {"type": "error", "message": str(exc) or type(exc).__name__}


