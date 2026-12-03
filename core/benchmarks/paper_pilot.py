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

from benchmarks import paper_questions, paper_sections, paper_tables  # noqa: E402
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
                                              "gold-import", "gold-merge", "tables"),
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
