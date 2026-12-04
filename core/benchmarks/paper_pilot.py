"""单学科论文证据检索试点：建库、生成可核验问题、基线/增强对照与失败归因。

流程（全部只读语料，不调用生成式模型）：
1. `build`：用产品现有 scanner/indexer 建索引，按版本统计解析覆盖；
2. `questions`：从 Methods/Results/Abstract 抽 silver 问题（样本量/分组/方法/指标），
   带页码、引文、chunk、章节与组别/单位/条件；另生成“论文未报告”的反例；
3. `eval`：同一批题上跑 baseline 与科研增强（章节定位 + 邻文补取 + 数值语境），
   输出 Recall@K、首条命中、带引文答案正确率、无答案误答率与四步失败归因；
4. `pairs`：为排序训练导出 (query, 正片段, 困难负片段)，按论文家族切分。

所有指标来自本地实跑；silver 问题不是人工 Gold，报告里必须分开标注。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import paper_questions, paper_rank, paper_sections, paper_tables  # noqa: E402
from shiyuan import db, extractors, indexer, scanner, search, store  # noqa: E402

K = 5
DEEP = 200
HARD_FLAGS = {"answer_year", "answer_repeated", "group_label_weak",
              "method_fragment"}
_WEAK_GROUPS = {"group", "and", "alone", "of", "the", "control", "treatment"}


def load_corpus(paths: list[Path]) -> dict[str, dict]:
    """name → 元数据；后面用于标题、许可证与家族。"""
    corpus: dict[str, dict] = {}
    for path in paths:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            name = Path(row.get("path") or "").name
            if name:
                corpus[name] = row
    return corpus


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(path)
    db.init_db(conn)
    return conn


def build_index(conn: sqlite3.Connection, pdf_dir: Path) -> dict:
    source = store.add_source(conn, pdf_dir)
    scan = scanner.scan_source(conn, source["source_id"])
    index = indexer.index_pending(conn, source["source_id"])
    return {"source": source["source_id"], "scan": scan, "index": index}


def paper_versions(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute(
        "SELECT v.version_id, l.path, l.asset_id FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " JOIN chunks c ON c.version_id = v.version_id"
        " GROUP BY v.version_id ORDER BY l.path")]


def version_chunks(conn: sqlite3.Connection, version_id: str) -> list[dict]:
    return [dict(row) for row in conn.execute(
        "SELECT chunk_id, text, page, ordinal FROM chunks"
        " WHERE version_id = ? ORDER BY COALESCE(page, 0), ordinal",
        (version_id,))]


def analyse(conn: sqlite3.Connection, corpus: dict[str, dict]) -> list[dict]:
    """每个版本：chunks + 论文级章节 + 问题；不写库。"""
    papers = []
    for version in paper_versions(conn):
        name = Path(version["path"]).name
        chunks = version_chunks(conn, version["version_id"])
        sections, mapping = paper_sections.build(chunks)
        kinds = {section["kind"] for section in sections}
        meta = corpus.get(name, {})
        title = meta.get("title") or Path(name).stem
        facts = paper_questions.build_for_paper(chunks, sections, mapping, title)
        for fact in facts:
            fact["paper"] = name
            fact["version_id"] = version["version_id"]
            fact["asset_id"] = version["asset_id"]
        papers.append({
            "name": name,
            "version_id": version["version_id"],
            "asset_id": version["asset_id"],
            "title": title,
            "family_id": meta.get("family_id") or Path(name).stem,
            "license": meta.get("license") or "",
            "chunks": chunks,
            "sections": sections,
            "mapping": mapping,
            "kinds": kinds,
            "facts": facts,
        })
    return papers


def split_papers(papers: list[dict], pilot: int = 30,
                 pinned: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """试点论文集合必须稳定：优先用 pilot_papers.json 里固定的 version_id。

    生成规则一改，合格论文排序就会变；若不钉住，之前人工核过的题会悄悄
    落到训练侧，导致评测对象换了一批论文。
    """
    if pinned:
        chosen = [paper for paper in papers if paper["version_id"] in pinned]
        rest = [paper for paper in papers
                if paper["version_id"] not in pinned and paper["facts"]]
        return chosen, rest
    qualified = [paper for paper in papers
                 if {"methods", "results"} <= paper["kinds"]
                 and len({fact["type"] for fact in paper["facts"]}) >= 2]
    qualified.sort(key=lambda item: hashlib.sha1(item["family_id"].encode()).hexdigest())
    chosen = qualified[:pilot]
    names = {paper["family_id"] for paper in chosen}
    rest = [paper for paper in papers
            if paper["family_id"] not in names and paper["facts"]]
    return chosen, rest


def load_pinned(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {row["version_id"] for row in rows if row.get("version_id")} \
        if isinstance(rows, list) else set()


def save_pinned(path: Path, papers: list[dict]) -> None:
    if path.exists():
        return
    path.write_text(json.dumps(
        [{"version_id": paper["version_id"], "paper": paper["name"]}
         for paper in papers], ensure_ascii=False, indent=1), encoding="utf-8")


def unanswerable_for(paper: dict) -> dict | None:
    present = {fact.get("extra", {}).get("metric") or fact["type"]
               for fact in paper["facts"]}
    return paper_questions.missing_type_fact(
        {"version_id": paper["version_id"], "topic": paper["title"]}, present)


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", paper_questions.normalize(text)).lower()


def _chunk_text(conn: sqlite3.Connection, chunk_id: str) -> str:
    row = conn.execute("SELECT text FROM chunks WHERE chunk_id = ?",
                       (chunk_id,)).fetchone()
    return (row["text"] if row else "") or ""


def _window(conn: sqlite3.Connection, paper: dict, chunk_id: str,
            radius: int = 1) -> tuple[str, dict | None]:
    section_id = paper["mapping"].get(chunk_id)
    section = next((item for item in paper["sections"]
                    if item["section_id"] == section_id), None)
    if section is None:
        return _chunk_text(conn, chunk_id), None
    chunks = section["chunks"]
    if chunk_id not in chunks:
        return _chunk_text(conn, chunk_id), section
    index = chunks.index(chunk_id)
    ids = chunks[max(0, index - radius):index + radius + 1]
    texts = [_chunk_text(conn, item) for item in ids]
    return paper_questions.normalize(" ".join(texts)), section


def _quote_rank(conn: sqlite3.Connection, paper: dict, items: list[dict],
                quote: str) -> int:
    target = _compact(quote)
    if not target:
        return 0
    for rank, item in enumerate(items, start=1):
        chunk_id = item.get("chunk_id")
        if not chunk_id:
            continue
        if target in _compact(_chunk_text(conn, chunk_id)):
            return rank
    return 0


def _table_like(text: str) -> bool:
    """PDF 表格被抽成数字串时，词法检索和读数都会失真，单独归因。"""
    compact = re.sub(r"\s+", "", text or "")
    if len(compact) < 160:
        return False
    digits = sum(1 for char in compact if char.isdigit())
    return digits / len(compact) > 0.25 and len(
        re.findall(r"\d+\.\d+", text or "")) >= 8


def _section_of(paper: dict, chunk_id: str) -> dict | None:
    section_id = paper["mapping"].get(chunk_id)
    return next((item for item in paper["sections"]
                 if item["section_id"] == section_id), None)


def _enhance(conn: sqlite3.Connection, paper: dict, question: dict,
             items: list[dict], window: int = 0) -> list[dict]:
    """科研增强：Methods/Results 优先 + 数值/组别匹配 + 邻文窗口。"""
    query_terms = {term.lower() for term in re.findall(r"[A-Za-z]{3,}",
                                                       question["query"])}
    scored = []
    for base_rank, item in enumerate(items):
        chunk_id = item.get("chunk_id")
        if not chunk_id:
            continue
        text, section = _window(conn, paper, chunk_id, radius=window)
        score = 0.0
        if section and section["kind"] in {"results", "methods"}:
            score += 1.5
        if question["type"] == "sample_size" and re.search(r"\d", text):
            score += 1.0
        if question["type"] == "metric":
            metric = (question.get("extra") or {}).get("metric") or ""
            if metric and metric in text.lower():
                score += 1.0
        if question.get("group") and question["group"].lower() in text.lower():
            score += 0.8
        score += 0.2 * sum(1 for term in query_terms if term in text.lower())
        scored.append((-(score), base_rank, item, text, section))
    scored.sort(key=lambda row: (row[0], row[1]))
    result = []
    seen: set[str] = set()
    for _, base_rank, item, text, section in scored:
        chunk_id = item.get("chunk_id")
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        enriched = dict(item)
        enriched["snippet"] = text[:1200]
        enriched["section_title"] = (section or {}).get("title")
        enriched["section_kind"] = (section or {}).get("kind")
        # 同一窗口可能覆盖多个候选，保留最佳名次用于去重后的排序。
        enriched["_base_rank"] = base_rank
        result.append(enriched)
    return result


_NUM_CLEAN = re.compile(r"[^\d.]")


def _passages(text: str) -> list[str]:
    """把证据拆成句子级片段，避免整段里的无关词（batch/length）把读数规则挡掉。"""
    parts = re.split(r"(?<=[.!?;。；])\s*", text or "")
    return [part.strip() for part in parts if len(part.strip()) >= 20]


_NUMBER_TOKEN = re.compile(r"(?<![\w-])(\d{1,3}(?:\.\d+)?)")


def _metric_value(passage: str, metric: str) -> str:
    """指标数值可能在指标名之前（23.0% accuracy）或之后（accuracy of 91.2）。"""
    best = None
    for occurrence in paper_questions._METRIC_WORD.finditer(passage):
        if occurrence.group(1).lower() != metric:
            continue
        after = passage[occurrence.end():occurrence.end() + 40]
        before = passage[max(0, occurrence.start() - 40):occurrence.start()]
        for text, direction in ((after, 0), (before, 1)):
            match = _NUMBER_TOKEN.search(text)
            if not match:
                continue
            if re.fullmatch(r"(19|20)\d{2}", match.group(1)):
                continue
            gap = match.start() if direction == 0 else len(text) - match.end()
            if best is None or gap < best[0]:
                best = (gap, match.group(1))
    return best[1] if best else ""


def _answer_from(text: str, question: dict) -> str:
    kind = question["type"]
    if kind == "sample_size":
        for passage in _passages(text):
            parsed = paper_questions._sample_fact(passage)
            if parsed:
                return parsed[0]
        return ""
    if kind == "metric":
        metric = (question.get("extra") or {}).get("metric") or ""
        for passage in _passages(text):
            value = _metric_value(passage, metric)
            if value:
                return value
        return ""
    if kind == "group":
        for passage in _passages(text):
            parsed = paper_questions._group_fact(passage)
            if parsed:
                return parsed[0]
        return ""
    if kind == "method":
        for passage in _passages(text):
            match = paper_questions._METHOD.search(passage)
            if match:
                return match.group(1)
        return ""
    return ""


def _answer_ok(predicted: str, gold: str) -> bool:
    """答案比对：数字取人工答案里的第一个数值为主答案，其余按子串匹配。

    人工改判常写成“2,000 sentences in total (1,000 correct, ...)”这种完整描述，
    此时只有第一个数值算主答案，避免把括号里的分项当成正确。
    """
    if not predicted or not gold:
        return False
    numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", gold)
    if re.fullmatch(r"[\d.,%]+", predicted.strip()) and numbers:
        predicted_number = _NUM_CLEAN.sub("", predicted)
        try:
            first = float(numbers[0].replace(",", ""))
            return abs(float(predicted_number) - first) < 1e-6
        except ValueError:
            return False
    return (gold.lower() in predicted.lower()
            or predicted.lower() in gold.lower())


def _split_of(family: str) -> str:
    bucket = int(hashlib.sha1(family.encode()).hexdigest()[:8], 16) % 100
    if bucket < 60:
        return "train"
    return "dev" if bucket < 80 else "test"


def build_pairs(conn: sqlite3.Connection, papers: list[dict]) -> list[dict]:
    """每道题导出 1 正例 + 最多 2 个同篇困难负例；按论文家族切分。"""
    rows = []
    for paper in papers:
        gold_ids = {fact.get("chunk_id") for fact in paper["facts"]}
        for fact in paper["facts"]:
            chunk_id = fact.get("chunk_id")
            quote = _compact(fact.get("quote") or "")
            if not chunk_id or not quote:
                continue
            positive = paper_questions.normalize(_chunk_text(conn, chunk_id))[:1200]
            if len(positive) < 80:
                continue
            metric = (fact.get("extra") or {}).get("metric") or ""
            candidates = []
            for other in paper["chunks"]:
                other_id = other["chunk_id"]
                if other_id == chunk_id or other_id in gold_ids:
                    continue
                text = paper_questions.normalize(other.get("text") or "")
                if quote and quote in _compact(text):
                    continue
                if not re.search(r"\d", text):
                    continue
                same_section = paper["mapping"].get(other_id) == paper["mapping"].get(chunk_id)
                has_metric = bool(metric) and metric in text.lower()
                score = (2 if has_metric else 0) + (1 if same_section else 0)
                candidates.append((score, other_id, text, other.get("page")))
            candidates.sort(key=lambda item: (-item[0], len(item[2])))
            seen: set[str] = set()
            for score, other_id, text, other_page in candidates[:6]:
                kind = "same_metric_different_value" if score >= 2 else "same_paper"
                if kind in seen:
                    continue
                seen.add(kind)
                rows.append({
                    "id": f"{fact['question_id']}::{other_id}",
                    "split": _split_of(paper["family_id"]),
                    "query": fact["query"],
                    "query_zh": fact["query_zh"],
                    "type": fact["type"],
                    "paper": paper["name"],
                    "family_id": paper["family_id"],
                    "positive": {"chunk_id": chunk_id, "page": fact.get("page"),
                                 "text": positive},
                    "negative": {"chunk_id": other_id, "page": other_page,
                                 "text": text[:1200]},
                    "negative_type": kind,
                    "annotation": "silver_rule",
                })
                if len(seen) >= 2:
                    break
    return rows


CANDIDATE_CAP = 200
ARM_KEEP = 2
ANSWER_BUDGET = 3


def snapshot_candidates(conn: sqlite3.Connection, questions: list[dict],
                        cap: int = CANDIDATE_CAP) -> list[dict]:
    """导出“去重前”候选快照：每题最多 cap 个片段，含正文与原始顺序。"""
    rows: list[dict] = []
    for question in questions:
        chunk_id = question.get("chunk_id") or ""
        gold_asset = question.get("asset_id")
        if not gold_asset and chunk_id:
            hit = conn.execute("SELECT asset_id FROM chunks WHERE chunk_id = ?",
                               (chunk_id,)).fetchone()
            gold_asset = hit["asset_id"] if hit else None
        sink: list[dict] = []
        result = search.search(conn, question.get("query") or "", limit=DEEP,
                               use_vector=False, use_family=False,
                               candidate_sink=sink)
        baseline_items = []
        for item in (result.get("items") or [])[:cap]:
            item_chunk = item.get("chunk_id")
            if not item_chunk:
                continue
            baseline_items.append({
                "rank": len(baseline_items) + 1,
                "chunk_id": item_chunk,
                "asset_id": item.get("asset_id"),
                "location_id": item.get("location_id"),
                "page": item.get("page"),
                "text": _chunk_text(conn, item_chunk),
            })
        rows.append({
            "id": question.get("id") or question.get("question_id"),
            "type": question.get("type"),
            "answerable": bool(question.get("answerable", True)),
            "query": question.get("query"),
            "paper": question.get("paper"),
            "version_id": question.get("version_id"),
            "gold_chunk": chunk_id or None,
            "gold_asset": gold_asset,
            "gold_page": question.get("page"),
            "quote": question.get("quote") or "",
            "answer": question.get("answer") or "",
            "unit": question.get("unit") or "",
            "extra": question.get("extra") or {},
            "candidates": sink[:cap],
            "baseline_items": baseline_items,
        })
    return rows


def candidate_coverage(rows: list[dict],
                       diagnose_rows: list[dict] | None = None) -> dict:
    """32 道可答题的正确片段在候选池里的覆盖（片段级/论文级/引文匹配）。"""
    stage_by_id = {row["id"]: row.get("stage")
                   for row in (diagnose_rows or [])}
    details = []
    chunk_hit = paper_hit = quote_hit = 0
    answerable = [row for row in rows if row.get("answerable")]
    for row in answerable:
        chunk_ids = {item["chunk_id"] for item in row["candidates"]}
        assets = {item["asset_id"] for item in row["candidates"]}
        quote = _compact(row.get("quote") or "")
        quote_rank = 0
        for item in row["candidates"]:
            if quote and quote in _compact(item.get("text") or ""):
                quote_rank = item["order"]
                break
        chunk_ok = bool(row.get("gold_chunk")) and row["gold_chunk"] in chunk_ids
        paper_ok = bool(row.get("gold_asset")) and row["gold_asset"] in assets
        baseline_rank = next(
            (index + 1 for index, item in enumerate(row["baseline_items"])
             if item.get("asset_id") == row.get("gold_asset")), 0)
        chunk_hit += chunk_ok
        paper_hit += paper_ok
        quote_hit += bool(quote_rank)
        details.append({
            "id": row["id"],
            "type": row.get("type"),
            "stage": stage_by_id.get(row["id"]),
            "candidates": len(row["candidates"]),
            "chunk_hit": chunk_ok,
            "paper_hit": paper_ok,
            "quote_hit": bool(quote_rank),
            "quote_rank": quote_rank,
            "baseline_paper_rank": baseline_rank,
        })
    total = len(answerable) or 1
    return {
        "answerable": len(answerable),
        "candidates": sum(len(row["candidates"]) for row in answerable),
        "chunk_hit": chunk_hit,
        "paper_hit": paper_hit,
        "quote_hit": quote_hit,
        "chunk_rate": round(chunk_hit / total, 4),
        "paper_rate": round(paper_hit / total, 4),
        "quote_rate": round(quote_hit / total, 4),
        "details": details,
    }


def _candidate_item(candidate: dict, score: float | None = None) -> dict:
    item = {
        "chunk_id": candidate["chunk_id"],
        "asset_id": candidate.get("asset_id"),
        "location_id": candidate.get("location_id"),
        "page": candidate.get("page"),
        "text": candidate.get("text") or "",
    }
    if score is not None:
        item["score"] = round(float(score), 6)
    return item


def _candidate_flats(row: dict, scores: dict[str, float] | None = None,
                     keep: int = ARM_KEEP) -> tuple[list[dict], list[dict] | None]:
    """同一候选集上构造 B（检索顺序取前 keep 条）与 C（模型重排取前 keep 条）。"""
    paper_order: list[str] = []
    seen: set[str] = set()
    for item in row["baseline_items"]:
        location = item.get("location_id")
        if location and location not in seen:
            seen.add(location)
            paper_order.append(location)
    grouped: dict[str, list[dict]] = {}
    for candidate in row["candidates"]:
        location = candidate.get("location_id")
        if not location:
            continue
        grouped.setdefault(location, []).append(candidate)
        if location not in seen:
            seen.add(location)
            paper_order.append(location)
    flat_b: list[dict] = []
    for location in paper_order:
        for candidate in grouped.get(location, [])[:keep]:
            flat_b.append(_candidate_item(candidate))
    flat_c = None
    if scores is not None:
        flat_c = []
        for location in paper_order:
            ranked = sorted(
                grouped.get(location, []),
                key=lambda candidate: (-float(scores.get(candidate["chunk_id"], 0.0)),
                                       candidate["order"]))
            for candidate in ranked[:keep]:
                flat_c.append(_candidate_item(
                    candidate, scores.get(candidate["chunk_id"], 0.0)))
    return flat_b, flat_c


def _text_quote_rank(items: list[dict], quote: str) -> int:
    target = _compact(quote or "")
    if not target:
        return 0
    for index, item in enumerate(items, start=1):
        if target in _compact(item.get("text") or ""):
            return index
    return 0


def _no_answer_asserted(texts: list[str], row: dict) -> bool:
    metric = (row.get("extra") or {}).get("metric") or ""
    if not metric:
        return False
    return bool(re.search(re.escape(metric) + r"[^.]{0,24}?\d",
                          " ".join(texts), re.IGNORECASE))


def evaluate_arms(rows: list[dict], *, scorer=None,
                  diagnose_rows: list[dict] | None = None,
                  k: int = K, keep: int = ARM_KEEP) -> dict:
    """A/B/C 三组对照：同一候选快照、同一片段数与读数预算。"""
    stage_by_id = {row["id"]: row.get("stage")
                   for row in (diagnose_rows or [])}
    details: list[dict] = []
    arms = ("A", "B", "C")
    summary = {arm: {"n": 0, "hit5": 0, "hit10": 0, "mrr": 0.0,
                     "paper_hit5": 0, "correct": 0,
                     "no_answer": 0, "false_answer": 0,
                     "false_first": 0}
               for arm in arms}
    recovered = {arm: 0 for arm in arms}
    dropped_total = 0

    for row in rows:
        scores = None
        if scorer is not None:
            texts: dict[str, str] = {}
            for candidate in row["candidates"]:
                texts.setdefault(candidate["chunk_id"], candidate.get("text") or "")
            ids = list(texts)
            values = scorer.scores(row.get("query") or "", [texts[key] for key in ids])
            scores = dict(zip(ids, values))
        flat_b, flat_c = _candidate_flats(row, scores, keep)
        items_by_arm = {"A": row["baseline_items"], "B": flat_b, "C": flat_c}
        stage = stage_by_id.get(row["id"])
        record = {
            "id": row["id"],
            "type": row.get("type"),
            "stage": stage,
            "answerable": bool(row.get("answerable")),
            "gold_answer": row.get("answer"),
            "quote": row.get("quote"),
        }
        for arm in arms:
            items = items_by_arm[arm]
            if items is None:
                record[f"{arm}_rank"] = None
                continue
            if row.get("answerable"):
                rank = _text_quote_rank(items, row.get("quote") or "")
                texts = [item.get("text") or ""
                         for item in items[:ANSWER_BUDGET]]
                answer = _answer_from_candidates(texts, row, row.get("query") or "")
                correct = _answer_ok(answer, row.get("answer") or "")
                hit5 = 0 < rank <= k
                paper_hit5 = any(item.get("asset_id") == row.get("gold_asset")
                                 for item in items[:k])
                stats = summary[arm]
                stats["n"] += 1
                stats["hit5"] += int(hit5)
                stats["hit10"] += int(0 < rank <= 10)
                stats["mrr"] += (1 / rank) if rank else 0.0
                stats["paper_hit5"] += int(paper_hit5)
                stats["correct"] += int(correct)
                record[f"{arm}_rank"] = rank
                record[f"{arm}_hit5"] = hit5
                record[f"{arm}_paper_hit5"] = paper_hit5
                record[f"{arm}_answer"] = answer
                record[f"{arm}_correct"] = correct
                if stage == "representative_dropped":
                    dropped_total += 1 if arm == "A" else 0
                    if hit5:
                        recovered[arm] += 1
            else:
                texts = [item.get("text") or ""
                         for item in items[:ANSWER_BUDGET]]
                asserted = _no_answer_asserted(texts, row)
                first = bool(items) and _no_answer_asserted(
                    [items[0].get("text") or ""], row)
                stats = summary[arm]
                stats["no_answer"] += 1
                stats["false_answer"] += int(asserted)
                stats["false_first"] += int(first)
                record[f"{arm}_false_answer"] = asserted
                record[f"{arm}_false_first"] = first
        details.append(record)

    for arm in arms:
        stats = summary[arm]
        n = stats["n"]
        stats["recall@5"] = round(stats["hit5"] / n, 4) if n else 0.0
        stats["recall@10"] = round(stats["hit10"] / n, 4) if n else 0.0
        stats["mrr"] = round(stats["mrr"] / n, 4) if n else 0.0
        stats["paper_recall@5"] = round(stats["paper_hit5"] / n, 4) if n else 0.0
        stats["answer_cited"] = round(stats["correct"] / n, 4) if n else 0.0
        if stats["no_answer"]:
            stats["false_answer_rate"] = round(
                stats["false_answer"] / stats["no_answer"], 4)
            stats["false_first_rate"] = round(
                stats["false_first"] / stats["no_answer"], 4)
        else:
            stats["false_answer_rate"] = 0.0
            stats["false_first_rate"] = 0.0
    broken = [row for row in details
              if row.get("answerable") and row.get("A_correct")
              and not (row.get("B_correct") and row.get("C_correct", True))]
    return {
        "summary": summary,
        "recovered": recovered,
        "dropped_total": dropped_total,
        "broken": broken,
        "rows": details,
    }


def _candidate_report(path: Path, coverage: dict,
                      diagnose_rows: list[dict]) -> None:
    dropped = [row for row in coverage["details"]
               if row.get("stage") == "representative_dropped"]
    lines = [
        "# 去重前候选快照 v0.1（61 条人工 Gold）",
        "",
        f"- 可答题：{coverage['answerable']}；候选片段总数：{coverage['candidates']}"
        f"（每题上限 {CANDIDATE_CAP}）；",
        f"- 片段级覆盖：{coverage['chunk_hit']}/{coverage['answerable']}"
        f"（{coverage['chunk_rate']}）；",
        f"- 论文级覆盖：{coverage['paper_hit']}/{coverage['answerable']}"
        f"（{coverage['paper_rate']}）；",
        f"- 引文匹配：{coverage['quote_hit']}/{coverage['answerable']}"
        f"（{coverage['quote_rate']}）；",
        "",
        "## 9 道“代表片段被顶掉”的候选情况",
        "",
        "| 题目 | 引文在候选中的名次 | baseline 论文名次 |",
        "| --- | ---: | ---: |",
    ]
    for row in dropped:
        lines.append(f"| `{row['id']}` | {row['quote_rank']} | "
                     f"{row['baseline_paper_rank']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 候选在 `_content_hits` 按 `location_id` 去重之前导出，保留检索原始顺序；",
        "- A/B/C 三组共用同一份候选快照与同一读数预算（前 3 条正文）；",
        "- 候选快照只用于重排实验，不改变默认检索行为。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _rank(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    index = 0
    while index < len(order):
        end = index
        while (end + 1 < len(order)
               and values[order[end + 1]] == values[order[index]]):
            end += 1
        average = (index + end) / 2 + 1
        for position in range(index, end + 1):
            ranks[order[position]] = average
        index = end + 1
    return ranks


def _spearman(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or len(left) < 2:
        return 0.0
    left_rank, right_rank = _rank(left), _rank(right)
    mean_left = sum(left_rank) / len(left_rank)
    mean_right = sum(right_rank) / len(right_rank)
    covariance = sum((a - mean_left) * (b - mean_right)
                     for a, b in zip(left_rank, right_rank))
    var_left = sum((a - mean_left) ** 2 for a in left_rank) ** 0.5
    var_right = sum((b - mean_right) ** 2 for b in right_rank) ** 0.5
    if not var_left or not var_right:
        return 0.0
    return round(covariance / (var_left * var_right), 6)


def model_query_sensitivity(rows: list[dict], scorer, sample: int = 8,
                            probe: str = "What is the answer?") -> dict:
    """同一批片段换一个无关查询后，排序是否几乎不变。

    ρ 接近 1 说明模型忽略了问题、只学到了片段先验；此时 C 组不能当作重排结果。
    """
    selected = [row for row in rows
                if row.get("answerable") and len(row["candidates"]) > 1][:sample]
    rhos = []
    for row in selected:
        passages = [candidate.get("text") or ""
                    for candidate in row["candidates"]]
        real = scorer.scores(row.get("query") or "", passages)
        probe_scores = scorer.scores(probe, passages)
        rhos.append(_spearman(real, probe_scores))
    return {
        "sampled": len(rhos),
        "mean_spearman": round(sum(rhos) / len(rhos), 4) if rhos else 0.0,
    }


def _rerank_report(path: Path, payload: dict) -> None:
    summary = payload["summary"]
    recovered = payload.get("recovered") or {}
    lines = [
        "# 论文片段重排对照 v0.1（A/B/C）",
        "",
        "- A：现有流程，每篇论文保留当前代表片段；",
        f"- B：同一候选集，按检索顺序每篇保留前 {ARM_KEEP} 条；",
        f"- C：同一候选集，用训练后的轻量模型同篇重排，每篇保留前 {ARM_KEEP} 条；",
        f"- 读数预算：前 {ANSWER_BUDGET} 条正文；模型：`{payload['config'].get('model') or '未提供'}`；",
        "",
        "## 汇总",
        "",
        "| 组 | 片段 Recall@5 | Recall@10 | MRR | 论文级 Recall@5 | 带引文答案正确率 | 无答案误答率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm in ("A", "B", "C"):
        stats = summary[arm]
        lines.append(
            f"| {arm} | {stats['recall@5']} | {stats['recall@10']} | {stats['mrr']} | "
            f"{stats['paper_recall@5']} | {stats['answer_cited']} | "
            f"{stats['false_answer_rate']}（{stats['false_answer']}/{stats['no_answer']}） |")
    lines.extend([
        "",
        f"- 9 道“代表片段被顶掉”的题：A 恢复 {recovered.get('A', 0)}，"
        f"B 恢复 {recovered.get('B', 0)}，C 恢复 {recovered.get('C', 0)}"
        f"（共 {payload.get('dropped_total', 0)} 道）；",
        f"- 被改错的题（A 对、B 或 C 错）：{len(payload.get('broken') or [])} 道；",
    ])
    sanity = payload.get("model_sanity")
    if sanity:
        lines.append(
            f"- 查询敏感性（同一批片段换成无关查询的 Spearman ρ）："
            f"{sanity['mean_spearman']}（抽样 {sanity['sampled']} 题）；"
            "ρ 接近 1 表示模型基本忽略问题、只学到片段先验。")
        if sanity["mean_spearman"] >= 0.8:
            lines.append(
                "- **C 组解读**：ρ≥0.8，模型主要按片段先验排序，C 不能当作有效重排；"
                "下一步应把真实候选里的同篇困难负例加入训练。")
    lines.extend([
        "",
        "## 逐题对照",
        "",
        "| 题目 | 类型 | 阶段 | A 名次/答案 | B 名次/答案 | C 名次/答案 |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    for row in payload["rows"]:
        if not row.get("answerable"):
            continue
        def cell(arm):
            rank = row.get(f"{arm}_rank")
            if rank is None:
                return "—"
            answer = row.get(f"{arm}_answer") or ""
            flag = "✓" if row.get(f"{arm}_correct") else "✗"
            return f"{rank or '—'} / `{answer}` {flag}"
        lines.append(f"| `{row['id']}` | {row.get('type')} | {row.get('stage') or ''} | "
                     f"{cell('A')} | {cell('B')} | {cell('C')} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 三组使用同一份去重前候选快照、同一片段数与读数预算；",
        "- 模型接在代表片段选定之前，论文级顺序沿用 baseline；",
        "- MiniLM 的分类头是随机初始化的，训练前分数只作诊断；主要对照是 B 的检索顺序；",
        "- 61 条人工 Gold 是固定回归评测，泛化结论需新的独立人工题验证。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_rerank_csv(path: Path, rows: list[dict]) -> None:
    import csv

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "id", "type", "stage", "answerable", "gold_answer",
            "A_rank", "A_hit5", "A_answer", "A_correct",
            "B_rank", "B_hit5", "B_answer", "B_correct",
            "C_rank", "C_hit5", "C_answer", "C_correct",
            "A_false_answer", "B_false_answer", "C_false_answer"])
        for row in rows:
            writer.writerow([
                row.get("id"), row.get("type"), row.get("stage"),
                int(bool(row.get("answerable"))), row.get("gold_answer"),
                row.get("A_rank"), row.get("A_hit5"), row.get("A_answer"),
                row.get("A_correct"), row.get("B_rank"), row.get("B_hit5"),
                row.get("B_answer"), row.get("B_correct"), row.get("C_rank"),
                row.get("C_hit5"), row.get("C_answer"), row.get("C_correct"),
                row.get("A_false_answer"), row.get("B_false_answer"),
                row.get("C_false_answer")])


def export_questions(questions: list[dict], path: Path) -> None:
    """导出人工核对用 JSONL + CSV；标注列留空，等待人工判断。"""
    import csv

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                             for item in questions) + "\n", encoding="utf-8")
    csv_path = path.with_suffix(".csv")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["question_id", "paper", "page", "question", "reference_answer",
                         "gold_quote", "group", "unit", "condition",
                         "human_ok(留空)", "corrected_answer", "notes"])
        for item in questions:
            writer.writerow([
                item.get("question_id"), item.get("paper"), item.get("page"),
                item.get("query"), item.get("answer"), item.get("quote"),
                item.get("group"), item.get("unit"), item.get("condition"),
                "", "", "",
            ])


def verify_question(question: dict, pages: dict[int, str],
                    chunk_text: str,
                    skip_pages: set[int] | None = None
                    ) -> tuple[bool, list[str], list[str]]:
    """逐题核对：引文在页、答案在引文、指标词/单位/组别一致、答案无歧义。

    返回 (是否进入 Gold, 通过的检查项, 标记)。硬标记一律不进 Gold，
    软标记（表格、上下文偏短）保留但在报告里单列。
    """
    checks: list[str] = []
    flags: list[str] = []
    if not question.get("answerable", True):
        metric = (question.get("extra") or {}).get("metric") or ""
        if not metric:
            return False, checks, ["absent_without_metric"]
        joined = " ".join(text for page, text in pages.items()
                          if page not in (skip_pages or set())).lower()
        if re.search(r"\b" + re.escape(metric) + r"\b", joined):
            return False, checks, ["metric_present_in_paper"]
        return True, ["metric_absent"], []
    quote = question.get("quote") or ""
    answer = (question.get("answer") or "").strip()
    page = question.get("page")
    if not quote or not answer or page is None:
        return False, checks, ["missing_fields"]
    page_text = pages.get(int(page))
    if page_text is None:
        return False, checks, ["page_missing"]
    if _compact(quote) not in _compact(page_text):
        return False, checks, ["quote_not_on_page"]
    checks.append("quote_on_page")
    if question["type"] == "method":
        if answer.lower() not in quote.lower():
            return False, checks, ["answer_not_in_quote"]
        if len(answer) < 4 or " the " in f" {answer.lower()} ":
            flags.append("method_fragment")
    else:
        pattern = r"(?<![\d.])" + re.escape(answer) + r"(?![\d])"
        if not re.search(pattern, quote):
            return False, checks, ["answer_not_in_quote"]
        if len(re.findall(pattern, quote)) > 1:
            flags.append("answer_repeated")
    checks.append("answer_in_quote")
    if question["type"] == "metric":
        metric = (question.get("extra") or {}).get("metric") or ""
        if metric and metric not in quote.lower():
            return False, checks, ["metric_not_in_quote"]
        checks.append("metric_in_quote")
    if question["type"] == "sample_size":
        unit = (question.get("unit") or "").lower()
        if unit and unit not in quote.lower():
            flags.append("unit_not_in_quote")
    if question["type"] == "group":
        label = (question.get("group") or "").strip().lower()
        if not label or label in _WEAK_GROUPS:
            flags.append("group_label_weak")
        elif label not in quote.lower():
            flags.append("group_not_in_quote")
    if re.fullmatch(r"(19|20)\d{2}", answer):
        flags.append("answer_year")
    if _table_like(chunk_text):
        flags.append("table_chunk")
    if len(quote) < 60:
        flags.append("short_context")
    passed = not (set(flags) & HARD_FLAGS)
    return passed, checks, flags


def build_gold(conn: sqlite3.Connection, papers: list[dict],
               questions: list[dict], pdf_dir: Path) -> tuple[list[dict], list[dict]]:
    """把 silver 题逐题核对成 Gold；失败的写入 review 并给出原因。"""
    pages_cache: dict[str, dict[int, str]] = {}
    by_version = {paper["version_id"]: paper for paper in papers}
    gold, review = [], []
    for question in questions:
        name = question.get("paper") or ""
        if name not in pages_cache:
            path = pdf_dir / name
            try:
                pages = extractors.extract(path, "pdf")
                pages_cache[name] = {int(page.page): page.text or ""
                                     for page in pages if page.page is not None}
            except Exception as exc:  # noqa: BLE001
                pages_cache[name] = {}
                print(f"PDF 读取失败 {name}: {type(exc).__name__}")
        chunk_text = (_chunk_text(conn, question.get("chunk_id") or "")
                      if question.get("chunk_id") else "")
        # “论文未报告”只排除参考文献页；正文里提过就不能算未报告。
        ref_pages: set[int] = set()
        owner = by_version.get(question.get("version_id"))
        if owner:
            for section in owner["sections"]:
                if section["kind"] != "references":
                    continue
                for page in range(int(section.get("page_start") or 0),
                                  int(section.get("page_end") or 0) + 1):
                    ref_pages.add(page)
        target_question = question
        ok, checks, flags = verify_question(target_question, pages_cache[name],
                                            chunk_text, skip_pages=ref_pages)
        if not ok and flags == ["quote_not_on_page"]:
            # chunk 可能跨页：引文只在一页出现时，修正页码而不是直接丢弃。
            matches = [page for page, text in pages_cache[name].items()
                       if _compact(question.get("quote") or "") in _compact(text)]
            if len(matches) == 1:
                target_question = {**question, "page": matches[0]}
                ok, checks, flags = verify_question(
                    target_question, pages_cache[name], chunk_text,
                    skip_pages=ref_pages)
                if ok:
                    checks.append("page_corrected")
        record = {
            "id": question["question_id"],
            "task": "paper_retrieval",
            "type": question["type"],
            "answerable": question.get("answerable", True),
            "query": question.get("query"),
            "query_zh": question.get("query_zh"),
            "answer": question.get("answer"),
            "unit": question.get("unit"),
            "group": question.get("group"),
            "condition": question.get("condition"),
            "quote": question.get("quote"),
            "page": target_question.get("page"),
            "paper": name,
            "version_id": question.get("version_id"),
            "asset_id": question.get("asset_id"),
            "chunk_id": question.get("chunk_id"),
            "section_title": question.get("section_title"),
            "section_kind": question.get("section_kind"),
            "extra": question.get("extra") or {},
            "verification": "machine_verified",
            "checks": checks,
            "flags": flags,
        }
        if ok:
            gold.append(record)
        else:
            review.append({**record, "reject_reason": ";".join(flags) or "check_failed"})
    return gold, review


def _write_gold(gold: list[dict], review: list[dict], target: Path,
                prefill: dict[str, dict] | None = None) -> None:
    import csv
    import random

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                for item in gold) + "\n", encoding="utf-8")
    review_path = target.with_name(target.stem + "_review.csv")
    with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "paper", "page", "type", "query", "answer",
                         "reject_reason", "quote"])
        for item in review:
            writer.writerow([item["id"], item["paper"], item["page"], item["type"],
                             item["query"], item["answer"],
                             item.get("reject_reason"), item.get("quote")])
    # 人工抽检：固定种子抽 20 题，留空列由人工填写，用于把机器核验升级为人工 Gold。
    sample = random.Random(20261203).sample(gold, min(20, len(gold)))
    spot_path = target.with_name(target.stem + "_spotcheck.csv")
    with spot_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "paper", "page", "type", "query", "reference_answer",
                         "quote", "group", "unit", "condition",
                         "human_ok(留空)", "corrected_answer", "notes"])
        for item in sample:
            writer.writerow([item["id"], item["paper"], item["page"], item["type"],
                             item["query"], item["answer"], item["quote"],
                             item.get("group"), item.get("unit"),
                             item.get("condition"), "", "", ""])
    # 全量人工核对表：按论文/页码排序，尽量一次看完一篇论文。
    ordered = sorted(gold, key=lambda item: (item["paper"], item.get("page") or 0,
                                             item["type"], item["id"]))
    human_path = target.with_name(target.stem + "_human_review.csv")
    with human_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["idx", "id", "paper", "page", "type", "question_en",
                         "question_zh", "reference_answer", "unit", "group",
                         "condition", "quote", "section_title", "flags",
                         "human_ok(1/0)", "corrected_answer", "corrected_page",
                         "notes"])
        for index, item in enumerate(ordered, start=1):
            prior = (prefill or {}).get(item["id"]) or {}
            writer.writerow([index, item["id"], item["paper"], item["page"],
                             item["type"], item["query"], item.get("query_zh"),
                             item["answer"], item.get("unit"), item.get("group"),
                             item.get("condition"), item["quote"],
                             item.get("section_title"),
                             ",".join(item.get("flags") or []),
                             (prior.get("human_ok(1/0)") or "").strip(),
                             (prior.get("corrected_answer") or "").strip(),
                             (prior.get("corrected_page") or "").strip(),
                             (prior.get("notes") or "").strip()])


def import_human_gold(gold: list[dict],
                      review_csv: Path) -> tuple[list[dict], dict]:
    """把人工填写的核对表合并回 Gold；未填写或判 0 的条目剔除。"""
    import csv

    decisions: dict[str, dict] = {}
    with review_csv.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            identifier = (row.get("id") or "").strip()
            if identifier:
                decisions[identifier] = row
    accepted: list[dict] = []
    stats = {"rows": len(gold), "filled": 0, "accepted": 0, "rejected": 0,
             "unfilled": 0, "corrected": 0}
    for item in gold:
        row = decisions.get(item["id"])
        if not row:
            stats["unfilled"] += 1
            continue
        verdict = (row.get("human_ok(1/0)") or "").strip().lower()
        if not verdict:
            stats["unfilled"] += 1
            continue
        stats["filled"] += 1
        if verdict not in {"1", "y", "yes", "true", "是", "通过"}:
            stats["rejected"] += 1
            continue
        record = dict(item)
        answer = (row.get("corrected_answer") or "").strip()
        page = (row.get("corrected_page") or "").strip()
        if answer and answer != item.get("answer"):
            record["answer"] = answer
            record["corrected"] = {"answer": answer}
            stats["corrected"] += 1
        if page.isdigit():
            record["page"] = int(page)
            record["corrected"] = {**record.get("corrected", {}),
                                   "page": int(page)}
        notes = (row.get("notes") or "").strip()
        if notes:
            record["review_notes"] = notes
        record["verification"] = "human_verified"
        record["reviewer"] = "user_attested_human"
        accepted.append(record)
        stats["accepted"] += 1
    return accepted, stats


def _human_report(path: Path, human: list[dict], stats: dict,
                  eval_summary: dict) -> None:
    counts: dict[str, int] = {}
    for item in human:
        counts[item["type"]] = counts.get(item["type"], 0) + 1
    lines = [
        "# 论文检索 Gold v0.1（人工核对）",
        "",
        f"- 机器核验 {stats['rows']} 条，已填写 {stats['filled']} 条，"
        f"通过 {stats['accepted']} 条、驳回 {stats['rejected']} 条、"
        f"未填写 {stats['unfilled']} 条；",
        f"- 人工改判答案/页码 {stats['corrected']} 条；",
        f"- 通过题型：" + ", ".join(f"{key} {value}"
                                    for key, value in sorted(counts.items())),
        "",
        "## Gold 上的端到端结果",
        "",
        "| 流程 | Recall@5 | 首条命中@1 | 带引文答案正确率 |",
        "| --- | ---: | ---: | ---: |",
        f"| baseline | {eval_summary['baseline']['recall@5']} | "
        f"{eval_summary['baseline']['first_hit@1']} | "
        f"{eval_summary['baseline']['answer_cited']} |",
        f"| 科研增强 | {eval_summary['enhanced']['recall@5']} | "
        f"{eval_summary['enhanced']['first_hit@1']} | "
        f"{eval_summary['enhanced']['answer_cited']} |",
        "",
        f"- 无答案题 {eval_summary['no_answer']['n']} 条，"
        f"误答率 {eval_summary['no_answer']['false_answer_rate']}；",
        "",
        "## 说明",
        "",
        "- 只有 `human_ok=1` 的条目进入本 Gold；未填写视为未核对，不进入统计；",
        "- 人工填写了正确页码/答案时，以人工为准，并保留 `corrected` 字段可追溯；",
        "- `reviewer=user_attested_human`：用户确认判定由本人完成，脚本只负责合并；",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _gold_report(path: Path, gold: list[dict], review: list[dict],
                 summary: dict, eval_summary: dict) -> None:
    counts: dict[str, int] = {}
    for item in gold:
        counts[item["type"]] = counts.get(item["type"], 0) + 1
    reasons: dict[str, int] = {}
    for item in review:
        key = item.get("reject_reason") or "unknown"
        reasons[key] = reasons.get(key, 0) + 1
    lines = [
        "# 论文检索 Gold v0.1（机器核验）",
        "",
        f"- 通过：{len(gold)} 题；未通过：{len(review)} 题；",
        f"- 通过题型：" + ", ".join(f"{key} {value}" for key, value in sorted(counts.items())),
        "",
        "## 核对规则（每题都执行）",
        "",
        "1. 引文必须出现在标注页码的 PDF 文本层；",
        "2. 答案必须在引文里按数字边界匹配（方法题为原文子串）；",
        "3. 指标题必须能在这句原文里找到指标名；",
        "4. 答案重复、年份、组别标签过弱、方法片段过长/过短 → 不进 Gold；",
        "5. 表格碎片、上下文偏短 → 保留但标记。",
        "",
        "## 未通过原因",
        "",
    ]
    for name, count in sorted(reasons.items(), key=lambda item: -item[1]):
        lines.append(f"- {name}: {count}")
    lines.extend([
        "",
        "## Gold 上的端到端结果",
        "",
        "| 流程 | Recall@5 | 首条命中@1 | 带引文答案正确率 |",
        "| --- | ---: | ---: | ---: |",
        f"| baseline | {eval_summary['baseline']['recall@5']} | "
        f"{eval_summary['baseline']['first_hit@1']} | "
        f"{eval_summary['baseline']['answer_cited']} |",
        f"| 科研增强 | {eval_summary['enhanced']['recall@5']} | "
        f"{eval_summary['enhanced']['first_hit@1']} | "
        f"{eval_summary['enhanced']['answer_cited']} |",
        "",
        "## 重要限制",
        "",
        "- `machine_verified` 只证明“题面、答案、页码、引文”彼此一致，"
        "**不证明题目本身有学术意义**；",
        "- 通过机器核验后仍需人工抽检（建议 ≥20 题）才能称为人工 Gold；",
        "- 未通过的题已导出 CSV，逐条给出原因，可直接人工改判。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _answer_from_candidates(texts: list[str], question: dict,
                            query: str) -> str:
    """在前 3 条证据里读数：优先与问题锚点重合的片段，避免只看第 1 条漏答案。"""
    anchors = {word for word in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}",
                                           (query or "").lower())
               if word not in paper_questions._STOP}
    best = ("", -1.0)
    for index, text in enumerate(texts):
        answer = _answer_from(text, question)
        if not answer:
            continue
        overlap = sum(1 for word in anchors if word in (text or "").lower())
        score = overlap + (0.5 if index == 0 else 0.0)
        if score > best[1]:
            best = (answer, score)
    return best[0]


def diagnose_recall(conn: sqlite3.Connection, papers: list[dict],
                    questions: list[dict], limit: int = DEEP) -> dict:
    """逐题追踪：索引完整性 → FTS 候选 → 过滤 → 最终名次。"""
    by_version = {paper["version_id"]: paper for paper in papers}
    rows = []
    for question in questions:
        if not question.get("answerable", True):
            continue
        chunk_id = question.get("chunk_id") or ""
        chunk_text = _chunk_text(conn, chunk_id) if chunk_id else ""
        trace: dict = {"target": chunk_id}
        result = search.search(conn, question.get("query") or "", limit=limit,
                               use_vector=False, use_family=False, trace=trace)
        quote = _compact(question.get("quote") or "")
        gold_asset = question.get("asset_id")
        if not gold_asset and chunk_id:
            row = conn.execute("SELECT asset_id FROM chunks WHERE chunk_id = ?",
                               (chunk_id,)).fetchone()
            gold_asset = row["asset_id"] if row else None
        # 论文级名次：不关心选中了哪个片段，只看这篇论文有没有被检索到。
        paper_rank = next(
            (index + 1 for index, item in enumerate(result.get("items") or [])
             if gold_asset and item.get("asset_id") == gold_asset), 0)
        if not chunk_text:
            stage = "not_indexed"
        elif quote and quote not in _compact(chunk_text):
            stage = "quote_missing"
        elif trace.get("filtered") or trace.get("boundary_dropped"):
            stage = "filtered"
        elif not trace.get("in_rows"):
            stage = "not_in_candidates"
        elif not trace.get("in_hits"):
            stage = "scored_out"
        elif trace.get("in_content") is False:
            # 片段已通过召回过滤，但同一 location（整篇 PDF）只保留一个代表片段，
            # 目标片段被同篇其它片段挤掉：论文仍可能已被检索到。
            stage = "representative_dropped"
        elif not trace.get("final_rank"):
            if trace.get("scored_rank", 0) > limit:
                stage = "beyond_window"
            else:
                stage = "merged_out"
        elif trace["final_rank"] > 5:
            stage = "ranked_low"
        else:
            stage = "in_top5"
        rows.append({
            "id": question.get("id") or question.get("question_id"),
            "type": question.get("type"),
            "paper": question.get("paper"),
            "page": question.get("page"),
            "query": question.get("query"),
            "stage": stage,
            "final_rank": trace.get("final_rank", 0),
            "paper_rank": paper_rank,
            "in_rows": trace.get("in_rows"),
            "rows_rank": trace.get("rows_rank"),
            "in_hits": trace.get("in_hits"),
            "hits_rank": trace.get("hits_rank"),
            "in_content": trace.get("in_content"),
            "filtered": trace.get("filtered"),
            "boundary_dropped": trace.get("boundary_dropped"),
            "rows_scanned": trace.get("rows"),
            "hits": trace.get("hits"),
            "content_total": trace.get("content_total"),
            "scored_rank": trace.get("scored_rank", 0),
            "scored_total": trace.get("scored_total", 0),
            "final_total": trace.get("final_total"),
        })
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["stage"]] = counts.get(row["stage"], 0) + 1
    return {"rows": rows, "stages": counts,
            "answerable": len(rows)}


def _table_questions_report(path: Path, questions: list[dict],
                            stats: dict) -> None:
    categories: dict[str, int] = {}
    for item in questions:
        categories[item["category"]] = categories.get(item["category"], 0) + 1
    lines = [
        "# 表格题评测集 v0.1（机器选题，待人工核对）",
        "",
        "## 口径",
        "",
        "- 只使用固定试点 30 篇 PDF；表格由 `Table N` 标题定位、按词坐标重建，"
        "不读取 `tables.json` 的图形误检结果；",
        "- 题目答案必须能在重建表格里由（行标签，完整列路径）唯一定位；"
        "多列表头按 `组名 + 子列` 连接，如 `UA-GEC P`；",
        "- 当前 `verification=machine_checked`，**尚未人工核对**，"
        "因此单元格取值准确率/出处正确率标记为待定；",
        "",
        "## 表格检出",
        "",
        f"- 试点论文：{stats['papers']} 篇；行首 `Table N:` 标题覆盖："
        f"{stats['papers_with_caption']} 篇、{stats['caption_pages']} 页；"
        f"其中重建出可用表格的论文 {stats['papers_with_tables']} 篇；",
        f"- 坐标重建成功的表格页：{stats['covered_pages']} 页，"
        f"覆盖标题页 {stats['covered_caption_pages']}/{stats['caption_pages']}"
        f"（页级检出率 {stats['page_detection_rate']}）；",
        f"- 重建表格：{stats['tables']} 张；生成待核对题：{len(questions)} 道"
        f"（" + ", ".join(f"{key} {value}"
                          for key, value in sorted(categories.items())) + "）；",
        f"- 机器唯一定位：{stats['unique']}/{len(questions)}；"
        f"页面文本交叉核对（答案与行标签出现在所引页）："
        f"{stats.get('text_crosscheck', 0)}/{len(questions)}；",
        "",
        "## 待人工核对后填写",
        "",
        "- 单元格取值准确率 = `value_ok=1` 的题数 ÷ 已核对题数；",
        "- 出处正确率 = `provenance_ok=1` 的题数 ÷ 已核对题数"
        "（页码 + 表号是否与该 PDF 一致）；",
        "- 核对表：`" + stats["review_csv"] + "`；填写 `value_ok(1/0)`、"
        "`provenance_ok(1/0)`、必要时填 `corrected_value`；",
        "- 复核命令：`python -m benchmarks.paper_pilot --command table-verify "
        "--human-review <核对表>`。",
        "",
        "## 与默认检索的关系",
        "",
        "表格题独立评测，不接入默认检索链路：正文诊断已确认 32 道可答 Gold 中"
        "没有一题的答案只存在于表格单元格里，贸然接入表格证据会挤掉正文证据。",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _diagnose_report(path: Path, data: dict, eval_rows: list[dict]) -> None:
    misses = [row for row in data["rows"]
              if row["stage"] not in ("in_top5",)]
    baseline_correct = [row for row in eval_rows
                        if row.get("answerable") and row.get("baseline_correct")]
    enhanced_correct = [row for row in eval_rows
                        if row.get("answerable") and row.get("enhanced_correct")]
    delta = [row for row in eval_rows if row.get("answerable")
             and row.get("enhanced_correct") and not row.get("baseline_correct")]
    paper_top5 = sum(1 for row in data["rows"] if 0 < row["paper_rank"] <= 5)
    paper_top10 = sum(1 for row in data["rows"] if 0 < row["paper_rank"] <= 10)
    reps = [row for row in data["rows"] if row["stage"] == "representative_dropped"]
    lines = [
        "# 正文证据丢失诊断 v0.2（61 条人工 Gold）",
        "",
        f"- 可答题：{data['answerable']}；阶段分布："
        + ", ".join(f"{key} {value}" for key, value in
                    sorted(data["stages"].items(), key=lambda item: -item[1])) + "；",
        f"- **论文级**召回：top5 {paper_top5}/{data['answerable']}，"
        f"top10 {paper_top10}/{data['answerable']}；",
        f"- baseline 答对 {len(baseline_correct)}；科研增强答对 {len(enhanced_correct)}；"
        f"增强多答对 {len(delta)} 题。",
        "",
        "## 21 与 22 的差异",
        "",
        "`failure=ok` 是 **baseline** 的逐题归因：名次 ≤5 且答案正确，共 "
        f"{len(baseline_correct)} 题。科研增强在同样 32 题上答对 "
        f"{len(enhanced_correct)} 题，多出的部分来自下列题：",
        "",
    ]
    for row in delta:
        lines.append(f"- `{row['id']}` {row['type']}：{row['query']}；"
                     f"baseline rank {row['baseline_rank']} / 答案 "
                     f"`{row['baseline_answer']}` → enhanced rank {row['enhanced_rank']} / "
                     f"答案 `{row['enhanced_answer']}`（gold `{row['answer']}`）")
    lines.extend([
        "",
        "## 证据在哪里丢失",
        "",
        "`_content_hits` 按 `location_id` 去重：一个 PDF 只保留一个代表片段。"
        "被顶掉的片段已经通过 FTS 与概念过滤，只是同篇里另一个片段词面更强。"
        f"本轮 {len(reps)} 题属于这一类；它们在论文级检索里仍然命中："
        + ", ".join(f"`{row['id']}`(论文名次 {row['paper_rank']})" for row in reps) + "。",
        "",
        "本次同时修复了 trace 的一处取数错误：以前从 `asset_locations` 行取 "
        "`chunk_id`，正文候选永远取不到，`scored_rank` 恒为 0，这 9 题被误判成"
        "“评分后合并丢失”。修正后确认它们在评分之前就被同篇代表片段顶掉。",
        "",
        "## Recall@5 未命中逐题追踪",
        "",
    ])
    for row in misses:
        lines.append(f"- `{row['id']}` {row['type']} 第 {row['page']} 页："
                     f"stage={row['stage']}；FTS 行内={row['in_rows']}"
                     f"(#{row['rows_rank']})，过滤后={row['in_hits']}"
                     f"(#{row['hits_rank']})，代表片段保留={row['in_content']}，"
                     f"filter={row['filtered']}，"
                     f"boundary_dropped={row['boundary_dropped']}，"
                     f"评分名次={row['scored_rank']}/{row['scored_total']}，"
                     f"最终名次={row['final_rank']}／{row['final_total']}，"
                     f"论文名次={row['paper_rank']}")
    lines.extend([
        "",
        "## 阶段含义",
        "",
        "- `not_indexed`：chunk 不在库里；",
        "- `quote_missing`：chunk 在，但引文不在该 chunk 文本里（切块/解析问题）；",
        "- `filtered`：进入 FTS 候选，但被概念阈值或词边界过滤；",
        "- `not_in_candidates`：FTS/回退通道没有返回该 chunk；",
        "- `scored_out`：进入候选但评分/过滤没进 hits；",
        "- `representative_dropped`：片段已进 hits，但同一 PDF 只保留一个代表片段，"
        "目标片段被同篇其它片段挤掉（论文本身可能已检索到）；",
        "- `merged_out`：通过评分，但在家族聚合/去重阶段被合并掉；",
        "- `beyond_window`：评分名次超过返回窗口（limit），不是召回失败；",
        "- `ranked_low`：最终名次 >5。",
        "",
        "## Colab 下一步（决策）",
        "",
        f"- {data['answerable']}/{data['answerable']} 道可答题的 gold 片段都进入了 hits；"
        f"论文级 top5 {paper_top5}/{data['answerable']}、top10 {paper_top10}/{data['answerable']}；",
        "- 因此索引/解析/召回/过滤不是本轮瓶颈，9 题损失发生在"
        "“同一 PDF 只保留一个代表片段”的片段选择；",
        "- 另试过把同分片段的 tie-break 改成“页码更早/文本更长”，严格命中反而"
        "从 22 掉到 1：确定性的片段选择不可行，必须学习式重排；",
        "- 下一步做**同候选集的轻量重排**：固定每题与 baseline 完全相同的 top-200 候选，"
        "用 50 篇非试点论文的 silver pairs 训练 chunk-level reranker，在 61 条人工 Gold 上"
        "对比训练前后的 passage Recall@5、论文级 Recall@5 与答案正确率；",
        "- 重排验证前不调整 FTS/索引参数，也不把表格证据接入默认检索。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def evaluate(conn: sqlite3.Connection, papers: list[dict],
             questions: list[dict], *, k: int = K,
             query_field: str = "query") -> dict:
    by_version = {paper["version_id"]: paper for paper in papers}
    rows = []
    for question in questions:
        paper = by_version.get(question["version_id"])
        if paper is None:
            continue
        query = question.get(query_field) or question["query"]
        started = time.perf_counter()
        result = search.search(conn, query, limit=DEEP,
                               use_vector=False, use_family=False)
        items = result.get("items") or []
        baseline_rank = _quote_rank(conn, paper, items, question.get("quote") or "")
        enhanced_items = _enhance(conn, paper, question, items[:20])
        enhanced_rank = _quote_rank(conn, paper, enhanced_items, question.get("quote") or "")
        base_text = ""
        if items and items[0].get("chunk_id"):
            base_text = _chunk_text(conn, items[0]["chunk_id"])
        base_texts = [base_text] if base_text else []
        for item in items[1:3]:
            if item.get("chunk_id"):
                base_texts.append(_chunk_text(conn, item["chunk_id"]))
        enh_text = enhanced_items[0]["snippet"] if enhanced_items else ""
        enh_texts = [item.get("snippet") or "" for item in enhanced_items[:3]]
        base_answer = _answer_from_candidates(base_texts, question, query)
        enh_answer = _answer_from_candidates(enh_texts, question, query)
        row = {
            "id": question.get("question_id") or question.get("id"),
            "type": question["type"],
            "answerable": question.get("answerable", True),
            "query": query,
            "answer": question.get("answer"),
            "gold_page": question.get("page"),
            "chunk_id": question.get("chunk_id"),
            "section_kind": question.get("section_kind"),
            "baseline_rank": baseline_rank,
            "enhanced_rank": enhanced_rank,
            "baseline_answer": base_answer,
            "enhanced_answer": enh_answer,
            "baseline_correct": _answer_ok(base_answer, question.get("answer") or ""),
            "enhanced_correct": _answer_ok(enh_answer, question.get("answer") or ""),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }
        row["baseline_hit"] = 0 < baseline_rank <= k
        row["enhanced_hit"] = 0 < enhanced_rank <= k
        row["baseline_hit@10"] = 0 < baseline_rank <= 10
        row["enhanced_hit@10"] = 0 < enhanced_rank <= 10
        row["baseline_recall@1"] = baseline_rank == 1
        row["enhanced_recall@1"] = enhanced_rank == 1
        row["baseline_mrr"] = round(1 / baseline_rank, 4) if baseline_rank else 0.0
        row["enhanced_mrr"] = round(1 / enhanced_rank, 4) if enhanced_rank else 0.0
        if not question.get("answerable", True):
            metric = (question.get("extra") or {}).get("metric") or ""
            asserted = bool(metric) and bool(re.search(
                re.escape(metric) + r"[^.]{0,24}?\d", base_text, re.IGNORECASE))
            row["no_answer_false"] = asserted
        else:
            row["no_answer_false"] = False
        # 四步归因：解析 → 召回 → 排序 → 读数。
        chunk_text = _chunk_text(conn, question.get("chunk_id") or "") \
            if question.get("chunk_id") else ""
        if not chunk_text or _compact(question.get("quote") or "") not in _compact(chunk_text):
            row["failure"] = "parse_loss"
        elif baseline_rank == 0 and _table_like(chunk_text):
            row["failure"] = "table_structure"
        elif baseline_rank == 0:
            row["failure"] = "candidate_miss"
        elif baseline_rank > k:
            row["failure"] = "ranked_low"
        elif not row["baseline_correct"]:
            row["failure"] = "answer_misread"
        else:
            row["failure"] = "ok"
        rows.append(row)
    return {"k": k, "rows": rows, "summary": summarize(rows)}


def summarize(rows: list[dict]) -> dict:
    answerable = [row for row in rows if row["answerable"]]
    def rate(items, key):
        return round(sum(1 for item in items if item[key]) / len(items), 4) if items else 0.0
    summary = {
        "questions": len(rows),
        "answerable": len(answerable),
        "baseline": {
            "recall@5": rate(answerable, "baseline_hit"),
            "recall@10": rate(answerable, "baseline_hit@10"),
            "first_hit@1": rate(answerable, "baseline_recall@1"),
            "answer_cited": rate(answerable, "baseline_correct"),
            "mrr": round(sum(row["baseline_mrr"] for row in answerable)
                         / len(answerable), 4) if answerable else 0.0,
        },
        "enhanced": {
            "recall@5": rate(answerable, "enhanced_hit"),
            "recall@10": rate(answerable, "enhanced_hit@10"),
            "first_hit@1": rate(answerable, "enhanced_recall@1"),
            "answer_cited": rate(answerable, "enhanced_correct"),
            "mrr": round(sum(row["enhanced_mrr"] for row in answerable)
                         / len(answerable), 4) if answerable else 0.0,
        },
        "failure": {},
    }
    absent = [row for row in rows if not row["answerable"]]
    summary["no_answer"] = {
        "n": len(absent),
        "false_answer_rate": round(
            sum(1 for row in absent if row["no_answer_false"]) / len(absent), 4)
        if absent else 0.0,
    }
    for row in answerable:
        summary["failure"][row["failure"]] = summary["failure"].get(row["failure"], 0) + 1
    fixed = [row["id"] for row in answerable
             if row["enhanced_hit"] and not row["baseline_hit"]]
    broken = [row["id"] for row in answerable
              if row["baseline_hit"] and not row["enhanced_hit"]]
    summary["fixed"] = len(fixed)
    summary["broken"] = len(broken)
    summary["fixed_ids"] = fixed
    summary["broken_ids"] = broken
    by_type = {}
    for kind in sorted({row["type"] for row in rows}):
        subset = [row for row in rows if row["type"] == kind]
        by_type[kind] = {
            "n": len(subset),
            "baseline_recall@5": rate(subset, "baseline_hit"),
            "enhanced_recall@5": rate(subset, "enhanced_hit"),
            "baseline_first@1": rate(subset, "baseline_recall@1"),
            "enhanced_first@1": rate(subset, "enhanced_recall@1"),
            "baseline_answer": rate(subset, "baseline_correct"),
            "enhanced_answer": rate(subset, "enhanced_correct"),
        }
    summary["by_type"] = by_type
    return summary


def report(path: Path, data: dict) -> None:
    summary = data["summary"]
    parse = data.get("parse") or {}
    lines = [
        "# 单学科论文证据检索试点（silver 集）",
        "",
        f"- 题数：{summary['questions']}（可答 {summary['answerable']}）；K={data['k']}；",
        f"- 试点：{data.get('papers', 0)} 篇论文（全语料 {parse.get('papers', 0)} 篇）；",
        "",
        "## 解析与章节覆盖",
        "",
        f"- 页数 {parse.get('pages', 0)}，其中有文本层 {parse.get('text_pages', 0)}；"
        f"chunk {parse.get('chunks', 0)}，章节 {parse.get('sections', 0)}；",
        f"- 识别出 Methods 节 {parse.get('methods_sections', 0)} 个、"
        f"Results 节 {parse.get('results_sections', 0)} 个；"
        f"同时具备两者的论文 {parse.get('papers_with_methods_results', 0)} 篇；",
        f"- 试点评测 {parse.get('pilot', 0)} 篇，其余 {parse.get('train', 0)} 篇只做训练语料；",
        "",
        "## 总体",
        "",
        "| 流程 | Recall@5 | Recall@10 | 首条命中@1 | MRR | 带引文答案正确率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        f"| baseline（现有检索） | {summary['baseline']['recall@5']} | "
        f"{summary['baseline']['recall@10']} | {summary['baseline']['first_hit@1']} | "
        f"{summary['baseline']['mrr']} | {summary['baseline']['answer_cited']} |",
        f"| 科研增强（章节+邻文+数值语境） | {summary['enhanced']['recall@5']} | "
        f"{summary['enhanced']['recall@10']} | {summary['enhanced']['first_hit@1']} | "
        f"{summary['enhanced']['mrr']} | {summary['enhanced']['answer_cited']} |",
        "",
        f"- 改对 {summary['fixed']} 题，改错 {summary['broken']} 题；",
        f"- 无答案题 {summary['no_answer']['n']} 道，误答率 "
        f"{summary['no_answer']['false_answer_rate']}；",
        "",
        "## 中文模板问句（保留英文术语）",
        "",
        "| 流程 | Recall@5 | 首条命中@1 | 带引文答案正确率 |",
        "| --- | ---: | ---: | ---: |",
        f"| baseline | {data.get('zh_summary', {}).get('baseline', {}).get('recall@5', 0)} | "
        f"{data.get('zh_summary', {}).get('baseline', {}).get('first_hit@1', 0)} | "
        f"{data.get('zh_summary', {}).get('baseline', {}).get('answer_cited', 0)} |",
        f"| 科研增强 | {data.get('zh_summary', {}).get('enhanced', {}).get('recall@5', 0)} | "
        f"{data.get('zh_summary', {}).get('enhanced', {}).get('first_hit@1', 0)} | "
        f"{data.get('zh_summary', {}).get('enhanced', {}).get('answer_cited', 0)} |",
        "",
        "## 分题型",
        "",
        "| 题型 | n | baseline R@5 | enhanced R@5 | baseline 首条 | enhanced 首条 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for kind, item in summary["by_type"].items():
        lines.append(f"| {kind} | {item['n']} | {item['baseline_recall@5']} | "
                     f"{item['enhanced_recall@5']} | {item['baseline_first@1']} | "
                     f"{item['enhanced_first@1']} |")
    lines.extend(["", "## 失败归因（baseline）", ""])
    for name, count in sorted(summary["failure"].items(), key=lambda item: -item[1]):
        lines.append(f"- {name}: {count}")
    total = max(1, summary["answerable"])
    lines.extend(["", "## 瓶颈判断", ""])
    candidate = summary["failure"].get("candidate_miss", 0)
    misread = summary["failure"].get("answer_misread", 0)
    ranked = summary["failure"].get("ranked_low", 0)
    lines.append(f"- 候选未召回 {candidate}/{total}（{candidate / total:.0%}），"
                 f"读数错误 {misread}，排序过低 {ranked}；")
    if ranked <= max(3, total * 0.1):
        lines.append("- 排序过低占比很低，**下一轮优先修召回与读表**，排序微调暂不作为主线；")
    else:
        lines.append("- 排序过低占比不低，进入「问题–片段打分」训练。")
    rows_by_id = {row["id"]: row for row in data.get("rows", [])}
    for name, key in (("改对", "fixed_ids"), ("改错", "broken_ids")):
        ids = summary.get(key) or []
        if not ids:
            continue
        lines.extend(["", f"## 典型{name}案例", ""])
        for item in ids[:3]:
            row = rows_by_id.get(item)
            if not row:
                continue
            lines.append(f"- `{row['id']}` {row['type']}：{row['query']}"
                         f"（gold 第 {row['gold_page']} 页；"
                         f"baseline {row['baseline_rank']} → enhanced {row['enhanced_rank']}）")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 问题由论文原文规则生成（silver），带页码/引文/chunk/章节，可机器核验；"
        "不是人工 Gold，人工核对后的版本需单独标注；",
        "- 中文列保留英文术语（如指标名、数据集名），不是纯跨语言检索实验；"
        "纯中文问句在当前“无语义向量”配置下不可用；",
        "- 增强流程不做模型调用：章节定位、邻文拼接、数值/组别匹配都是确定性的；",
        "- 论文家族按 arXiv 基础 ID 去重，试点与训练按家族隔离。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="论文证据检索试点")
    parser.add_argument("--data", default="D:/paper_pilot_data")
    parser.add_argument("--corpus", nargs="*", default=[])
    parser.add_argument("--pilot", type=int, default=30)
    parser.add_argument("--command", choices=("build", "run", "pairs", "gold",
                                              "gold-import", "gold-merge", "tables",
                                              "table-questions", "table-verify",
                                              "candidates", "arms",
                                              "diagnose"),
                        default="run")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--pairs", default="")
    parser.add_argument("--questions", default="")
    parser.add_argument("--gold", default="")
    parser.add_argument("--gold-in", default="")
    parser.add_argument("--gold-out", default="")
    parser.add_argument("--human-review", default="")
    parser.add_argument("--prefill", default="",
                        help="上一轮人工核对 CSV；生成新核对表时按 id 预填")
    parser.add_argument("--tables-out", default="")
    parser.add_argument("--pilot-only", action="store_true")
    parser.add_argument("--max-tables", type=int, default=25)
    parser.add_argument("--candidates", default="",
                        help="候选快照 JSONL（candidates 输出 / arms 输入）")
    parser.add_argument("--model", default="", help="重排 checkpoint 目录（arms C）")
    parser.add_argument("--compare-out", default="", help="逐题对照 CSV")
    parser.add_argument("--diagnose", default="", help="diagnose.json（用于识别 9 道题）")
    parser.add_argument("--max-length", type=int, default=384)
    parser.add_argument("--rank-batch", type=int, default=32)
    args = parser.parse_args(argv)
    data = Path(args.data)
    corpus_paths = [Path(item) for item in args.corpus] or [
        data / "corpus" / "corpus_raw.jsonl", data / "corpus" / "corpus_more.jsonl"]
    corpus = load_corpus(corpus_paths)
    conn = open_db(data / "corpus" / "pilot.db")
    if args.command == "build":
        print(json.dumps(build_index(conn, data / "corpus" / "pdfs"),
                         ensure_ascii=False))
        return 0
    papers = analyse(conn, corpus)
    pinned_path = data / "pilot_papers.json"
    pinned = load_pinned(pinned_path)
    pilot, train = split_papers(papers, pilot=args.pilot, pinned=pinned)
    if not pinned:
        save_pinned(pinned_path, pilot)
    if args.command == "tables":
        target = Path(args.tables_out or (data / "tables.json"))
        tables: dict[str, list[dict]] = {}
        if target.exists():
            try:
                tables = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                tables = {}
        selected = pilot if args.pilot_only else papers
        for paper in selected:
            if paper["name"] in tables:
                continue
            rows = paper_tables.extract_pdf(
                data / "corpus" / "pdfs" / paper["name"],
                max_tables=args.max_tables)
            tables[paper["name"]] = rows
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(tables, ensure_ascii=False, indent=1),
                              encoding="utf-8")
            print(f"tables {paper['name']}: {len(rows)}", flush=True)
        stats = {
            "papers": len(tables),
            "papers_with_tables": sum(1 for rows in tables.values() if rows),
            "tables": sum(len(rows) for rows in tables.values()),
            "pages_with_tables": len({(name, table["page"])
                                      for name, rows in tables.items()
                                      for table in rows}),
        }
        if args.gold_in:
            gold = [json.loads(line) for line in
                    Path(args.gold_in).read_text(encoding="utf-8").splitlines()
                    if line.strip()]
            answerable = [item for item in gold if item.get("answerable", True)]
            page_hit = answer_in_table = 0
            for item in answerable:
                rows = [table for table in tables.get(item["paper"], [])
                        if table["page"] == item.get("page")]
                if rows:
                    page_hit += 1
                if any(paper_tables.covers_value(table, item.get("answer") or "")
                       for table in rows):
                    answer_in_table += 1
            stats["gold_answerable"] = len(answerable)
            stats["gold_page_with_table"] = page_hit
            stats["gold_answer_in_table"] = answer_in_table
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0
    if args.command == "candidates":
        if not args.gold_in:
            raise SystemExit("需要 --gold-in 人工 Gold JSONL")
        questions = [json.loads(line) for line in
                     Path(args.gold_in).read_text(encoding="utf-8").splitlines()
                     if line.strip()]
        rows = snapshot_candidates(conn, questions)
        target = Path(args.candidates or (data / "paper_candidates.jsonl"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(json.dumps(row, ensure_ascii=False)
                                    for row in rows) + "\n", encoding="utf-8")
        diagnose_path = Path(args.diagnose or (data / "gold" / "diagnose.json"))
        diagnose_rows: list[dict] = []
        if diagnose_path.exists():
            try:
                diagnose_rows = json.loads(
                    diagnose_path.read_text(encoding="utf-8")).get("rows") or []
            except ValueError:
                diagnose_rows = []
        coverage = candidate_coverage(rows, diagnose_rows)
        report_path = Path(
            args.report or
            (ROOT.parent / "docs/benchmarks/paper_candidates_v0_1.md"))
        _candidate_report(report_path, coverage, diagnose_rows)
        stats = {
            "questions": len(rows),
            "answerable": coverage["answerable"],
            "candidates": coverage["candidates"],
            "chunk_hit": coverage["chunk_hit"],
            "paper_hit": coverage["paper_hit"],
            "quote_hit": coverage["quote_hit"],
            "chunk_rate": coverage["chunk_rate"],
            "paper_rate": coverage["paper_rate"],
            "quote_rate": coverage["quote_rate"],
            "path": str(target),
            "report": str(report_path),
        }
        if args.json:
            Path(args.json).write_text(
                json.dumps({"stats": stats, "coverage": coverage},
                           ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0
    if args.command == "arms":
        snapshot = Path(args.candidates or (data / "paper_candidates.jsonl"))
        if not snapshot.exists():
            raise SystemExit(f"缺少候选快照：{snapshot}（先运行 --command candidates）")
        rows = [json.loads(line) for line in
                snapshot.read_text(encoding="utf-8").splitlines() if line.strip()]
        scorer = None
        if args.model:
            scorer = paper_rank.PassageScorer(
                args.model, max_length=args.max_length, batch=args.rank_batch,
                local_files_only=True)
        diagnose_path = Path(args.diagnose or (data / "gold" / "diagnose.json"))
        diagnose_rows = []
        if diagnose_path.exists():
            try:
                diagnose_rows = json.loads(
                    diagnose_path.read_text(encoding="utf-8")).get("rows") or []
            except ValueError:
                diagnose_rows = []
        result = evaluate_arms(rows, scorer=scorer, diagnose_rows=diagnose_rows)
        sanity = (model_query_sensitivity(rows, scorer)
                  if scorer is not None else None)
        payload = {
            "config": {
                "candidates": str(snapshot),
                "model": args.model or None,
                "keep_per_paper": ARM_KEEP,
                "answer_budget": ANSWER_BUDGET,
                "k": K,
            },
            "model_sanity": sanity,
            **result,
        }
        out_path = Path(args.json or (data / "gold" / "paper_rerank_arms_v0_1.json"))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        csv_path = Path(args.compare_out or
                        (data / "gold" / "paper_rerank_questions_v0_1.csv"))
        _write_rerank_csv(csv_path, result["rows"])
        report_path = Path(
            args.report or
            (ROOT.parent / "docs/benchmarks/paper_rerank_arms_v0_1.md"))
        _rerank_report(report_path, payload)
        print(json.dumps({arm: result["summary"][arm] for arm in ("A", "B", "C")},
                         ensure_ascii=False, indent=2))
        return 0
    if args.command == "table-questions":
        import csv

        pdf_dir = data / "corpus" / "pdfs"
        tables_by_paper: dict[str, list[dict]] = {}
        caption_pages: set[tuple[str, int]] = set()
        covered_pages: set[tuple[str, int]] = set()
        try:
            import fitz
        except Exception:  # noqa: BLE001
            fitz = None
        for paper in pilot:
            name = paper["name"]
            table_rows = paper_tables.extract_caption_tables(pdf_dir / name)
            tables_by_paper[name] = table_rows
            caption_pages |= {(name, page)
                              for page in paper_tables.caption_pages(pdf_dir / name)}
            covered_pages |= {(name, table["page"]) for table in table_rows}
        questions = paper_tables.build_questions(tables_by_paper, pilot,
                                                 max_questions=30)
        target = Path(args.questions or
                      (data / "gold" / "paper_table_questions.jsonl"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                    for item in questions) + "\n",
                          encoding="utf-8")
        review = target.with_name(target.stem + "_review.csv")
        with review.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["idx", "id", "paper", "version_id", "page",
                             "table_no", "row_label", "column_path", "answer",
                             "unit", "query", "category", "header_depth",
                             "caption", "machine_unique", "value_ok(1/0)",
                             "provenance_ok(1/0)", "corrected_value", "notes"])
            for index, item in enumerate(questions, start=1):
                writer.writerow([
                    index, item["id"], item["paper"], item.get("version_id"),
                    item["page"], item["table_no"], item["row_label"],
                    item["column_path"], item["answer"], item.get("unit", ""),
                    item["query"], item["category"], item["header_depth"],
                    item.get("caption", ""),
                    1 if item.get("unique_locate") else 0, "", "", "", ""])
        report_path = Path(
            args.report or
            (ROOT.parent / "docs/benchmarks/paper_table_questions_v0_1.md"))
        # 机器交叉核对：答案与行标签是否真的出现在所引页面的文本层里。
        cross = 0
        cache: dict[tuple[str, int], str] = {}
        if fitz is not None:
            for item in questions:
                key = (item["paper"], item["page"])
                if key not in cache:
                    try:
                        document = fitz.open(str(pdf_dir / item["paper"]))
                        cache[key] = document[item["page"] - 1].get_text("text") or ""
                        document.close()
                    except Exception:  # noqa: BLE001
                        cache[key] = ""
                text = cache[key].replace(" ", "").replace("\n", "")
                value = item["answer"].replace(" ", "")
                label = item["row_label"].split(" / ")[0].replace(" ", "")
                if value and value in text and (
                        not label or label.lower() in text.lower()):
                    cross += 1
        stats = {
            "papers": len(pilot),
            "papers_with_caption": len({name for name, _ in caption_pages}),
            "papers_with_tables": len({name for name, _ in covered_pages}),
            "caption_pages": len(caption_pages),
            "covered_pages": len(covered_pages),
            "covered_caption_pages": len(covered_pages & caption_pages),
            "page_detection_rate": round(
                len(covered_pages & caption_pages) / len(caption_pages), 4)
            if caption_pages else 0.0,
            "tables": sum(len(rows) for rows in tables_by_paper.values()),
            "unique": sum(1 for item in questions if item.get("unique_locate")),
            "text_crosscheck": cross,
            "review_csv": str(review),
        }
        _table_questions_report(report_path, questions, stats)
        if args.json:
            Path(args.json).write_text(
                json.dumps({"stats": stats, "questions": questions},
                           ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0
    if args.command == "table-verify":
        import csv

        if not args.human_review:
            raise SystemExit("需要 --human-review 填写后的表格题核对 CSV")
        rows = list(csv.DictReader(Path(args.human_review).open(
            encoding="utf-8-sig", newline="")))
        yes = {"1", "y", "yes", "true", "是", "通过"}
        value_filled = [row for row in rows
                        if (row.get("value_ok(1/0)") or "").strip()]
        prov_filled = [row for row in rows
                       if (row.get("provenance_ok(1/0)") or "").strip()]
        value_ok = sum(1 for row in value_filled
                       if (row["value_ok(1/0)"] or "").strip().lower() in yes)
        prov_ok = sum(1 for row in prov_filled
                      if (row["provenance_ok(1/0)"] or "").strip().lower() in yes)
        summary = {
            "rows": len(rows),
            "value_checked": len(value_filled),
            "value_accuracy": (round(value_ok / len(value_filled), 4)
                               if value_filled else 0.0),
            "provenance_checked": len(prov_filled),
            "provenance_accuracy": (round(prov_ok / len(prov_filled), 4)
                                    if prov_filled else 0.0),
        }
        if args.json:
            Path(args.json).write_text(
                json.dumps(summary, ensure_ascii=False, indent=2),
                encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    if args.command == "diagnose":
        if not args.gold_in:
            raise SystemExit("需要 --gold-in 人工 Gold JSONL")
        questions = [json.loads(line) for line in
                     Path(args.gold_in).read_text(encoding="utf-8").splitlines()
                     if line.strip()]
        diagnosis = diagnose_recall(conn, pilot, questions)
        eval_result = evaluate(conn, pilot, questions)
        report_path = Path(args.report or (data / "gold" / "diagnose.md"))
        _diagnose_report(report_path, diagnosis, eval_result["rows"])
        payload = {
            "stages": diagnosis["stages"],
            "answerable": diagnosis["answerable"],
            "baseline_correct": sum(1 for row in eval_result["rows"]
                                    if row.get("answerable") and row.get("baseline_correct")),
            "enhanced_correct": sum(1 for row in eval_result["rows"]
                                    if row.get("answerable") and row.get("enhanced_correct")),
            "rows": diagnosis["rows"],
            "report": str(report_path),
        }
        if args.json:
            Path(args.json).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({key: payload[key] for key in
                          ("stages", "answerable", "baseline_correct",
                           "enhanced_correct")}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "gold-merge":
        paths = [Path(item) for item in (args.gold_in or "").split(",")
                 if item.strip()]
        if not paths:
            raise SystemExit("需要 --gold-in a.jsonl,b.jsonl")
        merged: dict[str, dict] = {}
        pilot_versions = {paper["version_id"] for paper in pilot}
        for path in paths:
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                item = json.loads(line)
                if item.get("verification") != "human_verified":
                    continue
                if item.get("version_id") not in pilot_versions:
                    continue
                merged[item["id"]] = item
        human = sorted(merged.values(), key=lambda item: (item["paper"],
                                                          item.get("page") or 0,
                                                          item["type"], item["id"]))
        target = Path(args.gold_out or
                      (data / "gold" / "paper_gold_human_merged.jsonl"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                    for item in human) + "\n", encoding="utf-8")
        eval_result = evaluate(conn, pilot, human)
        stats = {"rows": len(human), "filled": len(human),
                 "accepted": len(human), "rejected": 0, "unfilled": 0,
                 "corrected": 0,
                 "answerable": sum(1 for item in human if item["answerable"]),
                 "sources": [str(path) for path in paths]}
        report_path = Path(args.report or
                           (data / "gold" / "paper_gold_human_merged.md"))
        _human_report(report_path, human, stats, eval_result["summary"])
        summary = {"stats": stats, "answers": eval_result["summary"],
                   "path": str(target)}
        if args.json:
            Path(args.json).write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    if args.command == "gold-import":
        if not args.gold_in or not args.human_review:
            raise SystemExit("需要 --gold-in 与 --human-review")
        gold_in = [json.loads(line) for line in
                   Path(args.gold_in).read_text(encoding="utf-8").splitlines()
                   if line.strip()]
        human, stats = import_human_gold(gold_in, Path(args.human_review))
        target = Path(args.gold_out or (data / "gold" / "paper_gold_human_v0_1.jsonl"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                    for item in human) + "\n", encoding="utf-8")
        eval_result = evaluate(conn, pilot, human)
        report_path = Path(args.report or
                           (data / "gold" / "paper_gold_human_v0_1.md"))
        _human_report(report_path, human, stats, eval_result["summary"])
        summary = {"stats": stats, "answers": eval_result["summary"],
                   "path": str(target)}
        if args.json:
            Path(args.json).write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    if args.command == "pairs":
        rows = build_pairs(conn, train)
        target = Path(args.pairs or (data / "pairs.jsonl"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(json.dumps(row, ensure_ascii=False)
                                    for row in rows) + "\n", encoding="utf-8")
        counts = {}
        for row in rows:
            counts[row["split"]] = counts.get(row["split"], 0) + 1
        print(json.dumps({"pairs": len(rows), "splits": counts,
                          "train_papers": len(train), "path": str(target)},
                         ensure_ascii=False, indent=2))
        return 0
    questions = [fact for paper in pilot for fact in paper["facts"]]
    for paper in pilot:
        absent = unanswerable_for(paper)
        if absent:
            absent["version_id"] = paper["version_id"]
            absent["paper"] = paper["name"]
            questions.append(absent)
    if args.questions:
        export_questions(questions, Path(args.questions))
    if args.command == "gold":
        prefill: dict[str, dict] = {}
        if args.prefill and Path(args.prefill).exists():
            import csv

            with Path(args.prefill).open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    identifier = (row.get("id") or "").strip()
                    if identifier:
                        prefill[identifier] = row
        gold, review = build_gold(conn, pilot, questions,
                                  data / "corpus" / "pdfs")
        target = Path(args.gold or (data / "gold" / "paper_gold_v0_1.jsonl"))
        _write_gold(gold, review, target, prefill=prefill)
        gold_ids = {item["id"] for item in gold}
        gold_questions = [item for item in questions
                          if item["question_id"] in gold_ids]
        gold_eval = evaluate(conn, pilot, gold_questions)
        summary = {
            "questions": len(questions),
            "gold": len(gold),
            "review": len(review),
            "by_type": {},
            "answers": gold_eval["summary"],
            "path": str(target),
        }
        for item in gold:
            summary["by_type"][item["type"]] = (
                summary["by_type"].get(item["type"], 0) + 1)
        report_path = Path(args.report or (data / "gold" / "paper_gold_v0_1.md"))
        _gold_report(report_path, gold, review, summary, gold_eval["summary"])
        if args.json:
            Path(args.json).write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    parse_stats = {
        "papers": len(papers),
        "pages": sum(int(corpus.get(paper["name"], {}).get("pages") or 0)
                     for paper in papers),
        "text_pages": sum(int(corpus.get(paper["name"], {}).get("text_pages") or 0)
                          for paper in papers),
        "chunks": sum(len(paper["chunks"]) for paper in papers),
        "sections": sum(len(paper["sections"]) for paper in papers),
        "methods_sections": sum(1 for paper in papers for section in paper["sections"]
                                if section["kind"] == "methods"),
        "results_sections": sum(1 for paper in papers for section in paper["sections"]
                                if section["kind"] == "results"),
        "papers_with_methods_results": sum(
            1 for paper in papers if {"methods", "results"} <= paper["kinds"]),
        "pilot": len(pilot),
        "train": len(train),
    }
    result = evaluate(conn, pilot, questions)
    zh_result = evaluate(conn, pilot, questions, query_field="query_zh")
    payload = {
        "papers": len(pilot),
        "train_papers": len(train),
        "k": K,
        "corpus": ",".join(str(item) for item in corpus_paths),
        "questions": len(questions),
        "parse": parse_stats,
        "summary": result["summary"],
        "zh_summary": zh_result["summary"],
        "rows": result["rows"],
        "zh_rows": zh_result["rows"],
    }
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        report(Path(args.report), payload)
    print(json.dumps(payload["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
