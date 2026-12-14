"""InduOCRBench 端到端基座评测：提取保真度（Track 1）+ PostgreSQL 检索影响（Track 2）。

使用 SourceLoom 真实生产链路（L1 extractors + L2 RapidOCR PP-OCRv6 + chunk_sections
+ PostgreSQL 全文索引与检索），在 InduOCRBench 12 类工业难例 PDF 上对比：
- Track 1：提取结果 vs 官方 Hybrid Markdown Ground Truth（TextEDS、CharF1、数字锚点、
  阅读顺序、表格单元格/行对齐、公式保真、疑似跳过 OCR 漏页诊断与耗时）；
- Track 2：在同一 PostgreSQL 检索引擎下对照 Arm A（Oracle GT Markdown）与
  Arm B（SourceLoom 实际提取 PDF），精确拆解「提取损失」与「检索损失」。
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import random
import re
import statistics
import sys
import tempfile
import time
import uuid
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import db, extractors, indexer, ocr, pg0_runtime, scanner, search, store  # noqa: E402

try:
    from rapidfuzz.distance import Levenshtein as _RFLevenshtein  # type: ignore
except ImportError:
    _RFLevenshtein = None

CATEGORIES = (
    "normal",
    "colourful_background",
    "cross_page_table",
    "font",
    "handwriting",
    "high_pixel",
    "history_book",
    "long",
    "multi_column",
    "style",
    "watermark",
    "wide",
)

_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MD_SYNTAX_RE = re.compile(r"(^|\n)\s{0,3}(?:#{1,6}\s+|\* |- |\+ |> )")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*%?")
_FORMULA_RE = re.compile(r"\$\$(.+?)\$\$|\$([^$\n]+)\$", re.DOTALL)
_FORMULA_TOKEN_RE = re.compile(r"[A-Za-z]+|\d+(?:\.\d+)?|[=+\-*/<>≤≥≠±∑∫√%]")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$", re.MULTILINE)


def infer_category(filename: str) -> str:
    stem = Path(filename).stem
    if "_watermark_" in stem or stem.startswith("watermark_"):
        return "watermark"
    for prefix in (
        "colourful_background",
        "cross_page_table",
        "high_pixel",
        "history_book",
        "multi_column",
        "handwriting",
        "style",
        "font",
        "long",
        "wide",
        "normal",
    ):
        if stem.startswith(prefix + "_") or stem == prefix:
            return prefix
    return "other"


def normalize_text(text: str) -> str:
    """将 Markdown / HTML / 纯文本归一化为可公平比较的纯内容串。"""
    if not text:
        return ""
    s = _MD_IMAGE_RE.sub(" ", text)
    # 保留 HTML 表格与标签内的真实文本
    if "<" in s and ">" in s:
        s = _HTML_TAG_RE.sub(" ", s)
    s = _MD_SYNTAX_RE.sub("\n", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    # 去掉常见表格边框符号，避免仅因 markdown | 符号扣分
    s = s.replace("|", " ")
    # 统一空白与全角空格
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def compact_text(text: str) -> str:
    """去空白紧凑字符串，适合中英文混合字符级编辑距离。"""
    return re.sub(r"\s+", "", normalize_text(text)).lower()


def text_eds(pred: str, gt: str) -> float:
    """归一化编辑距离相似度（0–1），与 TextEDS 语义对齐。"""
    a = compact_text(pred)
    b = compact_text(gt)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    if _RFLevenshtein is not None:
        return float(_RFLevenshtein.normalized_similarity(a, b))
    # 无 rapidfuzz 时，超长文本分段计算 SequenceMatcher 避免 O(N^2) 卡顿
    if max(len(a), len(b)) <= 15_000:
        return float(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio())
    # 分块对齐估算
    step = 4000
    n_blocks = max(1, math.ceil(max(len(a), len(b)) / step))
    scores = []
    for i in range(n_blocks):
        sa = a[i * len(a) // n_blocks:(i + 1) * len(a) // n_blocks]
        sb = b[i * len(b) // n_blocks:(i + 1) * len(b) // n_blocks]
        if sa or sb:
            scores.append(difflib.SequenceMatcher(None, sa, sb, autojunk=False).ratio())
    return sum(scores) / len(scores) if scores else 0.0


def char_prf(pred: str, gt: str) -> tuple[float, float, float]:
    """忽略顺序的字符多重集 Precision / Recall / F1（与 TextEDS 对照可拆分顺序错乱）。"""
    ca = Counter(compact_text(pred))
    cb = Counter(compact_text(gt))
    ta = sum(ca.values())
    tb = sum(cb.values())
    if ta == 0 and tb == 0:
        return 1.0, 1.0, 1.0
    if ta == 0 or tb == 0:
        return 0.0, 0.0, 0.0
    inter = sum((ca & cb).values())
    p = inter / ta
    r = inter / tb
    f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
    return p, r, f1


def number_recall(pred: str, gt: str) -> float | None:
    """关键数值/百分比/代码锚点召回率。"""
    gt_nums = Counter(_NUM_RE.findall(normalize_text(gt)))
    if not gt_nums:
        return None
    pred_nums = Counter(_NUM_RE.findall(normalize_text(pred)))
    inter = sum((gt_nums & pred_nums).values())
    return inter / sum(gt_nums.values())


def reading_order_score(pred: str, gt: str) -> float | None:
    """阅读顺序保真度（0–1）：检测 GT 内容块在预测文本中出现位置的成对顺序一致率。"""
    gt_clean = _MD_IMAGE_RE.sub("", gt or "")
    raw_blocks = [b.strip() for b in re.split(r"\n{2,}", gt_clean) if b.strip()]
    anchors: list[str] = []
    for block in raw_blocks:
        c = compact_text(block)
        if len(c) < 16:
            continue
        # 取前 24 字符作为唯一锚点
        anchor = c[:24]
        if anchor not in anchors:
            anchors.append(anchor)
    if len(anchors) < 3:
        return None
    # 采样最多 60 个锚点控制复杂度
    if len(anchors) > 60:
        step = len(anchors) / 60
        anchors = [anchors[int(i * step)] for i in range(60)]
    pred_c = compact_text(pred)
    positions: list[int] = []
    for anchor in anchors:
        pos = pred_c.find(anchor)
        if pos == -1 and len(anchor) >= 12:
            pos = pred_c.find(anchor[:12])
        if pos != -1:
            positions.append(pos)
    if len(positions) < 2:
        return 0.0
    concordant = 0
    total = 0
    for i in range(len(positions)):
        for j in range(i + 1, len(positions)):
            total += 1
            if positions[i] <= positions[j]:
                concordant += 1
    return concordant / total if total else None


def table_metrics(pred: str, gt: str) -> dict | None:
    """针对含 HTML <table> 的文档评测表格单元格召回与同行键值对齐率。"""
    if "<table" not in (gt or "").lower():
        return None
    soup = BeautifulSoup(gt, "lxml")
    tables = soup.find_all("table")
    if not tables:
        return None
    cells: list[str] = []
    row_pairs: list[tuple[str, str]] = []
    for table in tables:
        for tr in table.find_all("tr"):
            tds = [compact_text(td.get_text(" ", strip=True))
                   for td in tr.find_all(["td", "th"])]
            non_empty = [c for c in tds if len(c) >= 2]
            cells.extend(non_empty)
            if len(non_empty) >= 2:
                key = non_empty[0]
                for val in non_empty[1:4]:
                    if key != val:
                        row_pairs.append((key, val))
    if not cells:
        return None
    pred_c = compact_text(pred)
    cell_hits = sum(1 for c in cells if c in pred_c)
    cell_recall = cell_hits / len(cells)

    align_rate: float | None = None
    if row_pairs:
        # 抽样最多 150 对行键值，检验同行两单元格是否在 140 字符近邻窗口内共现
        sample_pairs = row_pairs[:150]
        aligned = 0
        for key, val in sample_pairs:
            idx = pred_c.find(key)
            ok = False
            while idx != -1:
                window = pred_c[max(0, idx - 60): idx + len(key) + 140]
                if val in window:
                    ok = True
                    break
                idx = pred_c.find(key, idx + len(key))
            if ok:
                aligned += 1
        align_rate = aligned / len(sample_pairs)

    return {
        "table_count": len(tables),
        "cell_count": len(cells),
        "cell_recall": cell_recall,
        "row_align": align_rate,
        "has_md_table": bool(_MD_TABLE_SEP_RE.search(pred or "")),
    }


def formula_recall(pred: str, gt: str) -> float | None:
    """含 LaTeX 公式文档的公式符号/变量/数值留存率。"""
    matches = _FORMULA_RE.findall(gt or "")
    if not matches:
        return None
    gt_tokens: Counter[str] = Counter()
    for block, inline in matches:
        expr = (block or inline or "").strip()
        # 去掉常见 LaTeX 排版宏名称，保留有语义的变量/数字/运算符
        cleaned = re.sub(r"\\[A-Za-z]+", " ", expr)
        for tok in _FORMULA_TOKEN_RE.findall(cleaned):
            if len(tok) >= 1:
                gt_tokens[tok.lower()] += 1
    if not gt_tokens:
        return None
    pred_tokens = Counter(t.lower() for t in _FORMULA_TOKEN_RE.findall(pred or ""))
    inter = sum((gt_tokens & pred_tokens).values())
    return inter / sum(gt_tokens.values())


def extract_pdf_sourceloom(pdf_path: Path, *, max_pages: int = 0) -> dict:
    """精确复现 SourceLoom v0.8.1 生产链路（L1 extractors + L2 RapidOCR PP-OCRv6）。"""
    import fitz

    with fitz.open(str(pdf_path)) as doc:
        total_pages = len(doc)

    # 当设定 max_pages 时仅用于快速分层评测；默认 0 表示全页。
    work_path = pdf_path
    tmp_dir_obj = None
    capped = False
    if max_pages > 0 and total_pages > max_pages:
        tmp_dir_obj = tempfile.TemporaryDirectory(prefix="induocr_cap_")
        work_path = Path(tmp_dir_obj.name) / pdf_path.name
        with fitz.open(str(pdf_path)) as src, fitz.open() as dst:
            dst.insert_pdf(src, from_page=0, to_page=max_pages - 1)
            dst.save(str(work_path))
        capped = True

    try:
        t0 = time.perf_counter()
        l1_error = None
        l1_sections = []
        try:
            l1_sections = extractors.extract(work_path, "pdf")
        except Exception as exc:
            l1_error = f"{type(exc).__name__}: {exc}"
        l1_ms = (time.perf_counter() - t0) * 1000.0

        l1_pages_text: dict[int, str] = {}
        for sec in l1_sections:
            if sec.page is not None and (sec.text or "").strip():
                l1_pages_text[sec.page] = sec.text

        # 按 indexer.py 真实规则：L1 有可用文本层的页放进 skip_pages，其余页走 L2 RapidOCR。
        l1_quality = extractors.quality_of(l1_sections) if l1_sections else "empty"
        skip_pages = set(l1_pages_text.keys()) if (l1_error is None and l1_quality != "low") else set()
        eval_pages = min(total_pages, max_pages) if capped else total_pages

        t1 = time.perf_counter()
        l2_error = None
        l2_pages_text: dict[int, str] = {}
        need_ocr = len(skip_pages) < eval_pages
        if need_ocr:
            try:
                l2_sections = ocr.extract_pdf_rapid(work_path, skip_pages=skip_pages)
                for sec in l2_sections:
                    if sec.page is not None and (sec.text or "").strip():
                        l2_pages_text[sec.page] = sec.text
            except Exception as exc:
                l2_error = f"{type(exc).__name__}: {exc}"
        l2_ms = (time.perf_counter() - t1) * 1000.0

        merged_pages: list[str] = []
        for p in range(1, eval_pages + 1):
            piece = l1_pages_text.get(p) or l2_pages_text.get(p) or ""
            if piece.strip():
                merged_pages.append(piece.strip())

        return {
            "text": "\n\n".join(merged_pages),
            "total_pages": total_pages,
            "eval_pages": eval_pages,
            "capped": capped,
            "l1_text_pages": len(l1_pages_text),
            "l2_ocr_pages": len(l2_pages_text),
            "empty_pages": eval_pages - len(set(l1_pages_text) | set(l2_pages_text)),
            "l1_quality": l1_quality,
            "l1_ms": l1_ms,
            "l2_ms": l2_ms,
            "l1_error": l1_error,
            "l2_error": l2_error,
            "page_texts": {p: (l1_pages_text.get(p) or l2_pages_text.get(p) or "") for p in range(1, eval_pages + 1)},
        }
    finally:
        if tmp_dir_obj is not None:
            tmp_dir_obj.cleanup()


def ensure_extracted_dataset(data_dir: Path) -> tuple[Path, Path, Path]:
    md_dir = data_dir / "md"
    pdf_dir = data_dir / "pdf"
    qa_path = data_dir / "QA_pairs.jsonl"

    if not md_dir.exists() or not any(md_dir.rglob("*.md")):
        print("Extracting md.zip...", flush=True)
        md_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(data_dir / "md.zip") as zf:
            zf.extractall(md_dir)
    if not pdf_dir.exists() or not any(pdf_dir.rglob("*.pdf")):
        print("Extracting pdf.zip...", flush=True)
        pdf_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(data_dir / "pdf.zip") as zf:
            zf.extractall(pdf_dir)
    return pdf_dir, md_dir, qa_path


def pair_documents(pdf_dir: Path, md_dir: Path) -> list[dict]:
    pdfs = {p.stem: p for p in pdf_dir.rglob("*.pdf")}
    mds = {m.stem: m for m in md_dir.rglob("*.md")}
    shared = sorted(set(pdfs) & set(mds))
    pairs = []
    for stem in shared:
        pairs.append({
            "stem": stem,
            "category": infer_category(stem + ".md"),
            "pdf": pdfs[stem],
            "md": mds[stem],
        })
    return pairs


def select_stratified(pairs: list[dict], qa_by_stem: dict[str, list[dict]],
                      per_category: int, seed: int) -> list[dict]:
    if per_category <= 0:
        return pairs
    rng = random.Random(seed)
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for item in pairs:
        by_cat[item["category"]].append(item)
    selected: list[dict] = []
    for cat in sorted(by_cat):
        items = list(by_cat[cat])
        # 优先抽既有 QA 对的文档，使 Track 1 与 Track 2 在同一批文档上严格对齐
        with_qa = [x for x in items if qa_by_stem.get(x["stem"])]
        without_qa = [x for x in items if not qa_by_stem.get(x["stem"])]
        rng.shuffle(with_qa)
        rng.shuffle(without_qa)
        chosen = (with_qa + without_qa)[:per_category]
        selected.extend(chosen)
    return selected


def _answer_parts(answer: str) -> list[str]:
    """把 InduOCRBench 复合答案（如 `6|上海汇晨柏航科技有限公司`）拆成可检验的关键片段。"""
    raw = (answer or "").strip()
    if not raw:
        return []
    parts = [p.strip() for p in re.split(r"[|｜\n;；]", raw) if p.strip()]
    return parts or [raw]


def answer_covered(text: str, answer: str, evidence: str = "") -> bool:
    """判断检索结果/索引正文是否覆盖答案关键信息。"""
    hay = compact_text(text)
    if not hay:
        return False
    parts = _answer_parts(answer)
    if parts:
        matched = sum(1 for p in parts if compact_text(p) and compact_text(p) in hay)
        if matched == len(parts):
            return True
        if len(parts) >= 2 and matched / len(parts) >= 0.75:
            return True
    # 若答案是解释性短句，额外检查与 evidence 关键字符的重合度
    ev_c = compact_text(evidence)
    if ev_c and len(ev_c) >= 12:
        if ev_c[:24] in hay:
            return True
    return False


def _connect_isolated_pg(schema_name: str):
    """在当前运行中的 pg0 PostgreSQL 上创建独立临时 schema，避免污染用户正式库。"""
    pg0_runtime.start()
    conn = db.connect()
    raw = conn._conn
    raw.execute(f'CREATE SCHEMA "{schema_name}"')
    raw.execute(f'SET search_path TO "{schema_name}", public')
    raw.commit()
    db.init_db(conn)
    return conn


def _drop_isolated_pg(conn, schema_name: str) -> None:
    try:
        raw = conn._conn
        raw.rollback()
        raw.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
        raw.commit()
    finally:
        conn.close()


def run_retrieval_arm(arm_name: str, docs: dict[str, str], qa_rows: list[dict]) -> dict:
    """将一组文本文档写入隔离的 PostgreSQL schema，执行真实 SourceLoom 索引与检索评测。"""
    schema_name = f"t_induocr_{arm_name}_{uuid.uuid4().hex[:8]}"
    conn = _connect_isolated_pg(schema_name)
    tmp_dir = tempfile.TemporaryDirectory(prefix=f"induocr_{arm_name}_")
    try:
        root = Path(tmp_dir.name)
        for stem, text in docs.items():
            # 剥离 NUL 字节以完成检索评测（真实 v0.8.1 入库缺陷已在 Track 1 显式统计）
            (root / f"{stem}.md").write_text((text or "").replace("\x00", ""), encoding="utf-8")

        t_idx = time.perf_counter()
        source = store.add_source(conn, root, label=f"InduOCR-{arm_name}")
        scanner.scan_source(conn, source["source_id"])
        indexer.index_pending(conn, source["source_id"], batch=max(1000, len(docs) + 10), ignore_budget=True)
        index_sec = time.perf_counter() - t_idx

        # 统计每个文档已入库 chunks 总文本，计算「答案是否幸存于索引正文」上界
        indexed_text_by_stem: dict[str, str] = {}
        rows = conn.execute(
            "SELECT l.path, c.text FROM chunks c"
            " JOIN asset_locations l ON l.asset_id = c.asset_id"
            " ORDER BY l.path, c.ordinal"
        ).fetchall()
        grouped: dict[str, list[str]] = defaultdict(list)
        for row in rows:
            grouped[Path(row["path"]).stem].append(row["text"] or "")
        for stem, pieces in grouped.items():
            indexed_text_by_stem[stem] = "\n".join(pieces)

        per_q: list[dict] = []
        by_cat: dict[str, list[dict]] = defaultdict(list)
        latencies: list[float] = []

        for qa in qa_rows:
            stem = Path(qa["filename"]).stem
            cat = qa.get("doc_type") or infer_category(qa["filename"])
            question = qa["question"]
            answer = str(qa.get("answer") or "")
            evidence = str(qa.get("evidence") or "")

            in_index = answer_covered(indexed_text_by_stem.get(stem, ""), answer, evidence)

            t0 = time.perf_counter()
            res = search.search(conn, question, limit=10)
            ms = (time.perf_counter() - t0) * 1000.0
            latencies.append(ms)

            items = res.get("items") or []
            doc_rank = None
            for idx, item in enumerate(items, start=1):
                if Path(item.get("name") or item.get("path") or "").stem == stem:
                    doc_rank = idx
                    break

            # 按检索实际命中的 chunk（主片段 + 同文档多片段 passages）核对上下文召回
            ev_rank = None
            for idx, item in enumerate(items[:10], start=1):
                snippets = [item.get("snippet") or ""]
                chunk_ids = []
                if item.get("chunk_id"):
                    chunk_ids.append(item["chunk_id"])
                for p in (item.get("passages") or []):
                    if p.get("snippet"):
                        snippets.append(p["snippet"])
                    if p.get("chunk_id") and p["chunk_id"] not in chunk_ids:
                        chunk_ids.append(p["chunk_id"])
                if any(answer_covered(s, answer, evidence) for s in snippets):
                    ev_rank = idx
                    break
                if chunk_ids:
                    marks = ",".join("?" for _ in chunk_ids)
                    chunk_rows = conn.execute(
                        f"SELECT text FROM chunks WHERE chunk_id IN ({marks})",
                        chunk_ids,
                    ).fetchall()
                    blob = "\n".join(r["text"] or "" for r in chunk_rows)
                    if answer_covered(blob, answer, evidence):
                        ev_rank = idx
                        break

            rec = {
                "stem": stem,
                "category": cat,
                "question_category": qa.get("question_category") or "",
                "in_index": in_index,
                "doc_rank": doc_rank,
                "ev_rank": ev_rank,
                "ms": ms,
            }
            per_q.append(rec)
            by_cat[cat].append(rec)

        def summarize(records: list[dict]) -> dict:
            n = len(records)
            if n == 0:
                return {"n": 0}
            return {
                "n": n,
                "answer_in_index": sum(1 for r in records if r["in_index"]) / n,
                "doc_r1": sum(1 for r in records if r["doc_rank"] == 1) / n,
                "doc_r5": sum(1 for r in records if r["doc_rank"] and r["doc_rank"] <= 5) / n,
                "doc_r10": sum(1 for r in records if r["doc_rank"] and r["doc_rank"] <= 10) / n,
                "doc_mrr": sum((1.0 / r["doc_rank"]) if r["doc_rank"] else 0.0 for r in records) / n,
                "ev_r5": sum(1 for r in records if r["ev_rank"] and r["ev_rank"] <= 5) / n,
                "ev_r10": sum(1 for r in records if r["ev_rank"] and r["ev_rank"] <= 10) / n,
            }

        lat_sorted = sorted(latencies)
        p50 = statistics.median(lat_sorted) if lat_sorted else 0.0
        p95 = lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))] if lat_sorted else 0.0

        return {
            "arm": arm_name,
            "docs": len(docs),
            "questions": len(per_q),
            "index_sec": round(index_sec, 2),
            "p50_ms": round(p50, 1),
            "p95_ms": round(p95, 1),
            "overall": summarize(per_q),
            "by_category": {cat: summarize(recs) for cat, recs in sorted(by_cat.items())},
        }
    finally:
        tmp_dir.cleanup()
        _drop_isolated_pg(conn, schema_name)


def _avg(values: list[float | None]) -> float | None:
    clean = [v for v in values if v is not None]
    return (sum(clean) / len(clean)) if clean else None


def _fmt_pct(v: float | None) -> str:
    return f"{v * 100:.1f}%" if v is not None else "—"


def build_markdown_report(summary: dict) -> str:
    t1 = summary["track1_extraction"]
    t2 = summary.get("track2_retrieval")
    lines = [
        "# SourceLoom v0.8.1 基座评测报告（InduOCRBench）",
        "",
        f"- 日期：{summary['generated_at']}",
        f"- 数据集：`InduOCRBench`（`per_category={summary['config']['per_category']}`，`max_pages={summary['config']['max_pages']}`，`seed={summary['config']['seed']}`）",
        f"- 评测规模：**{t1['doc_count']} 份 PDF / {t1['eval_pages']} 页**（覆盖 {len(t1['by_category'])} 类文档；其中 {t1['capped_docs']} 份超长文档按上限截断页数）",
        f"- 提取引擎：SourceLoom v0.8.1 真实生产链路（L1 PyMuPDF/pypdf + L2 RapidOCR PP-OCRv6 small）",
        "",
        "## 一、Track 1：文档提取准确度（vs 官方 Hybrid Markdown GT）",
        "",
        "### 1.1 总览指标",
        "",
        "| 指标 | 数值 | 说明 |",
        "| --- | ---: | --- |",
        f"| **TextEDS（编辑距离相似度）** | **{_fmt_pct(t1['overall']['text_eds'])}** | 字符与顺序综合保真度（与 InduOCRBench `Text^EDS` 对齐） |",
        f"| **Char F1（纯字符留存）** | **{_fmt_pct(t1['overall']['char_f1'])}** | 忽略阅读顺序的字符集 F1（与 TextEDS 的差值反映排版乱序） |",
        f"| **Char Recall / Precision** | {_fmt_pct(t1['overall']['char_recall'])} / {_fmt_pct(t1['overall']['char_precision'])} | 漏字率 vs 幻觉/冗余噪声率 |",
        f"| **数字锚点召回（NumRecall）** | **{_fmt_pct(t1['overall']['num_recall'])}** | 数值、百分比、日期、编号的留存率（直接影响 RAG 事实准确） |",
        f"| **阅读顺序保真（ReadOrder）** | **{_fmt_pct(t1['overall']['read_order'])}** | 多栏/复杂版面段落顺序一致率 |",
        f"| **表格单元格召回 / 同行对齐** | **{_fmt_pct(t1['overall']['table_cell_recall'])} / {_fmt_pct(t1['overall']['table_row_align'])}** | 仅统计含表格文档（{t1['overall']['table_docs']} 份）；Markdown 表格产出率 {_fmt_pct(t1['overall']['table_md_rate'])} |",
        f"| **公式符号留存（Formula）** | {_fmt_pct(t1['overall']['formula_recall'])} | 仅统计含 LaTeX 公式文档（{t1['overall']['formula_docs']} 份） |",
        f"| **低召回事故率（CharRecall < 50%）** | {_fmt_pct(t1['overall']['low_recall_rate'])} | {t1['overall']['low_recall_docs']} / {t1['doc_count']} 份文档丢失超过一半正文 |",
        f"| **疑似页眉/水印跳过 OCR 事故** | {t1['overall']['suspected_skipped_ocr_docs']} 份 | L1 判定有文本层而未走 OCR，但实际字符召回 < 60% |",
        f"| **含 NUL (`0x00`) 字节文档（PG 入库崩溃隐患）** | {t1['overall']['nul_byte_docs']} 份 | PyMuPDF 提取文本含 `\\x00`，v0.8.1 写 PostgreSQL 会触发 `psycopg.DataError` |",
        f"| **平均处理耗时** | L1 {t1['overall']['avg_l1_ms']:.0f} ms/doc · L2 OCR {t1['overall']['avg_l2_ms']:.0f} ms/doc | 全量 {t1['eval_pages']} 页（L1 产出 {t1['l1_text_pages']} 页，L2 OCR {t1['l2_ocr_pages']} 页，空页 {t1['empty_pages']} 页） |",
        "",
        "### 1.2 分文档类型细粒度拆解",
        "",
        "| 文档类型 | 篇数 | 页数 | TextEDS | CharF1 | 数字召回 | 阅读顺序 | 表格单元格 | 表格行对齐 | L1页/OCR页 | 低召回篇 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cat, m in sorted(t1["by_category"].items()):
        lines.append(
            f"| `{cat}` | {m['docs']} | {m['pages']} | {_fmt_pct(m['text_eds'])} | "
            f"{_fmt_pct(m['char_f1'])} | {_fmt_pct(m['num_recall'])} | {_fmt_pct(m['read_order'])} | "
            f"{_fmt_pct(m['table_cell_recall'])} | {_fmt_pct(m['table_row_align'])} | "
            f"{m['l1_pages']}/{m['l2_pages']} | {m['low_recall_docs']} |"
        )

    worst = t1.get("worst_cases") or []
    if worst:
        lines += [
            "",
            "### 1.3 典型提取失败样本（Top 10 最低 TextEDS）",
            "",
            "| 文档 | 类型 | 页数 | L1/OCR页 | TextEDS | CharRecall | 数字召回 | 诊断标签 |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
        for w in worst[:10]:
            lines.append(
                f"| `{w['stem']}` | `{w['category']}` | {w['eval_pages']} | "
                f"{w['l1_text_pages']}/{w['l2_ocr_pages']} | {_fmt_pct(w['text_eds'])} | "
                f"{_fmt_pct(w['char_recall'])} | {_fmt_pct(w['num_recall'])} | {w['diagnosis']} |"
            )

    if t2:
        a = t2["arm_gt"]
        b = t2["arm_extracted"]
        oa, ob = a["overall"], b["overall"]
        lines += [
            "",
            "## 二、Track 2：PostgreSQL 检索端到端影响（Oracle GT vs SourceLoom 实际提取）",
            "",
            f"- 配套问答对：**{a['questions']} 题**（来自 `QA_pairs.jsonl`，覆盖已评测文档）",
            f"- 检索延迟：Oracle GT P50 `{a['p50_ms']} ms` / P95 `{a['p95_ms']} ms`；实际提取 P50 `{b['p50_ms']} ms` / P95 `{b['p95_ms']} ms`",
            "",
            "| 指标 | Arm A（官方 GT Markdown） | Arm B（SourceLoom 实际提取） | 提取造成的衰减（B − A） |",
            "| --- | ---: | ---: | ---: |",
            f"| 答案幸存于索引正文（提取上界） | {_fmt_pct(oa['answer_in_index'])} | {_fmt_pct(ob['answer_in_index'])} | {(ob['answer_in_index'] - oa['answer_in_index']) * 100:+.1f} pts |",
            f"| 文档级 Recall@1 | {_fmt_pct(oa['doc_r1'])} | {_fmt_pct(ob['doc_r1'])} | {(ob['doc_r1'] - oa['doc_r1']) * 100:+.1f} pts |",
            f"| 文档级 Recall@5 | {_fmt_pct(oa['doc_r5'])} | {_fmt_pct(ob['doc_r5'])} | {(ob['doc_r5'] - oa['doc_r5']) * 100:+.1f} pts |",
            f"| 文档级 Recall@10 | {_fmt_pct(oa['doc_r10'])} | {_fmt_pct(ob['doc_r10'])} | {(ob['doc_r10'] - oa['doc_r10']) * 100:+.1f} pts |",
            f"| 文档级 MRR | {oa['doc_mrr']:.4f} | {ob['doc_mrr']:.4f} | {ob['doc_mrr'] - oa['doc_mrr']:+.4f} |",
            f"| **证据/答案上下文 Recall@5** | **{_fmt_pct(oa['ev_r5'])}** | **{_fmt_pct(ob['ev_r5'])}** | **{(ob['ev_r5'] - oa['ev_r5']) * 100:+.1f} pts** |",
            f"| **证据/答案上下文 Recall@10** | **{_fmt_pct(oa['ev_r10'])}** | **{_fmt_pct(ob['ev_r10'])}** | **{(ob['ev_r10'] - oa['ev_r10']) * 100:+.1f} pts** |",
            "",
            "### 2.1 分类型检索对比（Context Recall@5）",
            "",
            "| 文档类型 | 题数 | GT 答案在库 | 提取答案在库 | GT DocR@5 | 提取 DocR@5 | GT EvR@5 | 提取 EvR@5 | 提取衰减 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for cat in sorted(a["by_category"]):
            ca = a["by_category"][cat]
            cb = b["by_category"].get(cat, {"n": 0})
            if not ca.get("n") or not cb.get("n"):
                continue
            gap = (cb["ev_r5"] - ca["ev_r5"]) * 100
            lines.append(
                f"| `{cat}` | {ca['n']} | {_fmt_pct(ca['answer_in_index'])} | {_fmt_pct(cb['answer_in_index'])} | "
                f"{_fmt_pct(ca['doc_r5'])} | {_fmt_pct(cb['doc_r5'])} | "
                f"{_fmt_pct(ca['ev_r5'])} | {_fmt_pct(cb['ev_r5'])} | {gap:+.1f} pts |"
            )

    return "\n".join(lines) + "\n"


def diagnose_doc(rec: dict) -> str:
    tags = []
    if rec.get("l1_error"):
        tags.append("L1异常")
    if rec.get("l2_error"):
        tags.append("L2_OCR异常")
    if rec["l1_text_pages"] > 0 and rec["l2_ocr_pages"] == 0 and rec["char_recall"] < 0.6:
        tags.append("疑似文本残片跳过OCR")
    if rec["char_f1"] - rec["text_eds"] > 0.15:
        tags.append("阅读顺序/排版错乱")
    if rec["char_recall"] < 0.5:
        tags.append("严重漏字")
    elif rec["char_precision"] < 0.65:
        tags.append("水印/冗余噪声过多")
    t_align = rec.get("table_row_align")
    if t_align is not None and t_align < 0.5:
        tags.append("表格结构错位")
    if rec.get("capped"):
        tags.append("超长页数截断")
    return "、".join(tags) or "正常"


def main() -> int:
    parser = argparse.ArgumentParser(description="SourceLoom InduOCRBench 提取与检索评测")
    parser.add_argument("--data-dir", type=Path, default=Path(r"D:\ShiyuanData\evals\InduOCRBench"))
    parser.add_argument("--per-category", type=int, default=3, help="每类抽样文档数；0 表示全量 570 篇")
    parser.add_argument("--max-pages", type=int, default=10, help="单篇评测页数上限；0 表示全页")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--skip-retrieval", action="store_true")
    parser.add_argument("--save-preds", type=Path, default=None)
    parser.add_argument("--reuse-preds", type=Path, default=None, help="复用已有提取文本目录（跳过耗时 OCR，仅补齐 L1 元数据）")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--report-out", type=Path, default=None)
    args = parser.parse_args()

    pdf_dir, md_dir, qa_path = ensure_extracted_dataset(args.data_dir)
    all_pairs = pair_documents(pdf_dir, md_dir)
    qa_rows = [
        json.loads(line)
        for line in qa_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    qa_by_stem: dict[str, list[dict]] = defaultdict(list)
    for row in qa_rows:
        qa_by_stem[Path(row["filename"]).stem].append(row)

    selected = select_stratified(all_pairs, qa_by_stem, args.per_category, args.seed)
    print(f"Selected {len(selected)} / {len(all_pairs)} documents across {len({x['category'] for x in selected})} categories", flush=True)

    if args.save_preds:
        args.save_preds.mkdir(parents=True, exist_ok=True)

    doc_records: list[dict] = []
    gt_docs: dict[str, str] = {}
    ext_docs: dict[str, str] = {}

    for i, item in enumerate(selected, start=1):
        stem = item["stem"]
        cat = item["category"]
        gt_text = item["md"].read_text(encoding="utf-8", errors="replace")
        cached_pred = (args.reuse_preds / f"{stem}.md") if args.reuse_preds else None
        if cached_pred is not None and cached_pred.exists():
            import fitz

            pred_text = cached_pred.read_text(encoding="utf-8", errors="replace")
            with fitz.open(str(item["pdf"])) as d:
                tp = len(d)
                l1_p = sum(1 for pg in d if extractors._usable_pdf_text(pg.get_text("text") or ""))
            ext = {
                "text": pred_text,
                "total_pages": tp,
                "eval_pages": tp,
                "capped": False,
                "l1_text_pages": l1_p,
                "l2_ocr_pages": max(0, tp - l1_p),
                "empty_pages": 0,
                "l1_ms": 0.0,
                "l2_ms": 0.0,
                "l1_error": None,
                "l2_error": None,
            }
        else:
            ext = extract_pdf_sourceloom(item["pdf"], max_pages=args.max_pages)
            pred_text = ext["text"]

        gt_docs[stem] = gt_text
        ext_docs[stem] = pred_text

        if args.save_preds:
            (args.save_preds / f"{stem}.md").write_text(pred_text, encoding="utf-8")

        eds = text_eds(pred_text, gt_text)
        cp, cr, cf1 = char_prf(pred_text, gt_text)
        nr = number_recall(pred_text, gt_text)
        ro = reading_order_score(pred_text, gt_text)
        tm = table_metrics(pred_text, gt_text)
        fr = formula_recall(pred_text, gt_text)

        rec = {
            "stem": stem,
            "category": cat,
            "total_pages": ext["total_pages"],
            "eval_pages": ext["eval_pages"],
            "capped": ext["capped"],
            "l1_text_pages": ext["l1_text_pages"],
            "l2_ocr_pages": ext["l2_ocr_pages"],
            "empty_pages": ext["empty_pages"],
            "l1_ms": round(ext["l1_ms"], 1),
            "l2_ms": round(ext["l2_ms"], 1),
            "l1_error": ext["l1_error"],
            "l2_error": ext["l2_error"],
            "text_eds": round(eds, 4),
            "char_precision": round(cp, 4),
            "char_recall": round(cr, 4),
            "char_f1": round(cf1, 4),
            "num_recall": round(nr, 4) if nr is not None else None,
            "read_order": round(ro, 4) if ro is not None else None,
            "table_cell_recall": round(tm["cell_recall"], 4) if tm else None,
            "table_row_align": round(tm["row_align"], 4) if (tm and tm["row_align"] is not None) else None,
            "has_md_table": tm["has_md_table"] if tm else None,
            "formula_recall": round(fr, 4) if fr is not None else None,
            "gt_chars": len(compact_text(gt_text)),
            "pred_chars": len(compact_text(pred_text)),
            "has_nul_bytes": "\x00" in pred_text,
        }
        rec["diagnosis"] = diagnose_doc(rec)
        doc_records.append(rec)
        print(
            f"[{i}/{len(selected)}] {cat:20s} {stem:32s} p={ext['eval_pages']:2d} "
            f"(L1={ext['l1_text_pages']}/OCR={ext['l2_ocr_pages']}) "
            f"EDS={eds*100:5.1f}% F1={cf1*100:5.1f}% Num={_fmt_pct(nr):>6s} "
            f"t={ext['l1_ms']+ext['l2_ms']:.0f}ms",
            flush=True,
        )

    # 汇总 Track 1（注：跳过被 max_pages 截断的文档以免人工截断污染 GT 全文 TextEDS）
    full_recs = [r for r in doc_records if not r["capped"]]
    eval_recs = full_recs if full_recs else doc_records

    def agg(recs: list[dict]) -> dict:
        table_recs = [r for r in recs if r["table_cell_recall"] is not None]
        formula_recs = [r for r in recs if r["formula_recall"] is not None]
        return {
            "docs": len(recs),
            "pages": sum(r["eval_pages"] for r in recs),
            "l1_pages": sum(r["l1_text_pages"] for r in recs),
            "l2_pages": sum(r["l2_ocr_pages"] for r in recs),
            "text_eds": _avg([r["text_eds"] for r in recs]),
            "char_precision": _avg([r["char_precision"] for r in recs]),
            "char_recall": _avg([r["char_recall"] for r in recs]),
            "char_f1": _avg([r["char_f1"] for r in recs]),
            "num_recall": _avg([r["num_recall"] for r in recs]),
            "read_order": _avg([r["read_order"] for r in recs]),
            "table_docs": len(table_recs),
            "table_cell_recall": _avg([r["table_cell_recall"] for r in table_recs]),
            "table_row_align": _avg([r["table_row_align"] for r in table_recs]),
            "table_md_rate": (
                sum(1 for r in table_recs if r["has_md_table"]) / len(table_recs)
                if table_recs else None
            ),
            "formula_docs": len(formula_recs),
            "formula_recall": _avg([r["formula_recall"] for r in formula_recs]),
            "low_recall_docs": sum(1 for r in recs if r["char_recall"] < 0.5),
            "low_recall_rate": (sum(1 for r in recs if r["char_recall"] < 0.5) / len(recs)) if recs else 0.0,
            "suspected_skipped_ocr_docs": sum(
                1 for r in recs
                if r["l1_text_pages"] > 0 and r["l2_ocr_pages"] == 0 and r["char_recall"] < 0.6
            ),
            "nul_byte_docs": sum(1 for r in recs if r.get("has_nul_bytes")),
            "avg_l1_ms": sum(r["l1_ms"] for r in recs) / len(recs) if recs else 0.0,
            "avg_l2_ms": sum(r["l2_ms"] for r in recs) / len(recs) if recs else 0.0,
        }

    by_cat_recs: dict[str, list[dict]] = defaultdict(list)
    for r in eval_recs:
        by_cat_recs[r["category"]].append(r)

    track1_summary = {
        "doc_count": len(eval_recs),
        "total_selected": len(doc_records),
        "capped_docs": len(doc_records) - len(full_recs),
        "eval_pages": sum(r["eval_pages"] for r in eval_recs),
        "l1_text_pages": sum(r["l1_text_pages"] for r in eval_recs),
        "l2_ocr_pages": sum(r["l2_ocr_pages"] for r in eval_recs),
        "empty_pages": sum(r["empty_pages"] for r in eval_recs),
        "overall": agg(eval_recs),
        "by_category": {cat: agg(recs) for cat, recs in sorted(by_cat_recs.items())},
        "worst_cases": sorted(eval_recs, key=lambda r: r["text_eds"])[:15],
        "documents": doc_records,
    }

    track2_summary = None
    if not args.skip_retrieval:
        eval_stems = {r["stem"] for r in eval_recs}
        matched_qa = [row for row in qa_rows if Path(row["filename"]).stem in eval_stems]
        print(f"Running Track 2 PostgreSQL retrieval benchmark on {len(matched_qa)} QA pairs...", flush=True)
        if matched_qa:
            arm_gt = run_retrieval_arm("gt", {s: gt_docs[s] for s in eval_stems}, matched_qa)
            arm_ext = run_retrieval_arm("ext", {s: ext_docs[s] for s in eval_stems}, matched_qa)
            track2_summary = {"arm_gt": arm_gt, "arm_extracted": arm_ext}

    summary = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "config": {
            "data_dir": str(args.data_dir),
            "per_category": args.per_category,
            "max_pages": args.max_pages,
            "seed": args.seed,
        },
        "track1_extraction": track1_summary,
        "track2_retrieval": track2_summary,
    }

    report = build_markdown_report(summary)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(report, encoding="utf-8")
    print("\n" + report, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
