"""READoc 三层评测脚本（L1 科研/技术 PDF 结构化提取 + L2 跨文档检索 + L3 智能问答）。

针对 lazyc/READoc（arXiv 科研论文 + GitHub 技术文档真实 PDF 与官方 Markdown 真值）：
- Layer 1：调用 SourceLoom 真实 L1 PyMuPDF（+ 空页 L2 RapidOCR 兜底）解析 50 篇 PDF，
  计算拾源自定义的 TextEDS、Word F1、阅读顺序、标题召回、代码/公式/表格单元召回与耗时；
- Layer 2：从官方 Markdown 真值章节确定性抽取跨文档检索题（标题+正文锚点/代码/公式问题），
  对比 Arm A（官方 GT MD）vs Arm B（拾源实际提取）的 Recall@1/5、MRR 与片段覆盖；
- Layer 3（可选 --run-qa）：用大模型跑双臂 agent.run() 端到端问答 + 无答案拒答专项。
"""

from __future__ import annotations

import argparse
import bisect
import difflib
import hashlib
import json
import os
import random
import re
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import agent, db, extractors, indexer, model_settings, ocr, privacy_gate, scanner, search, store

_STOP_EN = {
    "the", "and", "for", "that", "with", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "their", "they", "them",
    "your", "you", "our", "into", "over", "under", "about", "more", "than",
    "also", "such", "when", "where", "which", "what", "how", "does", "did",
    "between", "through", "during", "within", "without", "using", "used",
    "each", "other", "these", "those", "been", "being", "may", "must", "should",
    "section", "figure", "table", "appendix", "references", "introduction",
    "conclusion", "abstract", "acknowledgments", "acknowledgements", "contents",
}
_ABSTAIN_RE = re.compile(
    r"(知识库中未找到|未找到相关|没有找到|无法确定|无法回答|无法判断|未提及|未包含|没有提供|not found|no relevant|cannot determine)",
    re.IGNORECASE,
)


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _strip_md(text: str) -> str:
    t = text or ""
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"(?m)^\s*\|?[\s:\-|]+\|?\s*$", " ", t)
    t = re.sub(r"[#*_`>|]", " ", t)
    return _norm_ws(t)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[.\-_][a-z0-9]+)*", (text or "").lower())


def _numbers(text: str) -> list[str]:
    return re.findall(r"\d+(?:[.,]\d+)?%?", text or "")


def _text_eds(gt: str, pred: str) -> float:
    a = _strip_md(gt).lower()[:12000]
    b = _strip_md(pred).lower()[:12000]
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    try:
        from rapidfuzz.distance import Levenshtein
        return float(Levenshtein.normalized_similarity(a, b))
    except ImportError:
        return difflib.SequenceMatcher(None, a[:4000], b[:4000], autojunk=True).ratio()


def _word_f1(gt: str, pred: str) -> tuple[float, float, float]:
    gw = Counter(_words(_strip_md(gt)))
    pw = Counter(_words(_strip_md(pred)))
    if not gw and not pw:
        return 1.0, 1.0, 1.0
    if not gw or not pw:
        return 0.0, 0.0, 0.0
    inter = sum((gw & pw).values())
    prec = inter / max(1, sum(pw.values()))
    rec = inter / max(1, sum(gw.values()))
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return prec, rec, f1


def _num_recall(gt: str, pred: str) -> float | None:
    gn = Counter(_numbers(_strip_md(gt)))
    if not gn:
        return None
    pn = Counter(_numbers(_strip_md(pred)))
    return sum((gn & pn).values()) / max(1, sum(gn.values()))


def _reading_order(gt: str, pred: str) -> float:
    gw = _words(_strip_md(gt))
    pw = _words(_strip_md(pred))
    if len(gw) < 5 or len(pw) < 5:
        return 1.0 if gw == pw else 0.0
    step = max(1, len(gw) // 120)
    sampled = gw[::step][:120]
    pos_map: dict[str, list[int]] = defaultdict(list)
    for idx, w in enumerate(pw):
        pos_map[w].append(idx)
    seq: list[int] = []
    last = -1
    for w in sampled:
        positions = pos_map.get(w)
        if not positions:
            continue
        chosen = next((p for p in positions if p > last), positions[0])
        seq.append(chosen)
        if chosen > last:
            last = chosen
    if not seq:
        return 0.0
    tails: list[int] = []
    for val in seq:
        i = bisect.bisect_left(tails, val)
        if i == len(tails):
            tails.append(val)
        else:
            tails[i] = val
    return len(tails) / len(sampled)


def _heading_recall(gt: str, pred: str) -> float | None:
    headings = []
    for line in (gt or "").splitlines():
        m = re.match(r"^\s*#{1,4}\s+(.+)$", line)
        if not m:
            continue
        title = _strip_md(m.group(1)).strip()
        if len(title) >= 4:
            headings.append(title)
    if not headings:
        return None
    pred_low = _strip_md(pred).lower()
    hits = 0
    for h in headings:
        toks = [w for w in _words(h) if len(w) >= 3]
        if not toks:
            if h.lower() in pred_low:
                hits += 1
        else:
            matched = sum(1 for w in toks if w in pred_low)
            if matched / len(toks) >= 0.7:
                hits += 1
    return hits / len(headings)


def _code_recall(gt: str, pred: str) -> float | None:
    blocks = re.findall(r"```[a-zA-Z0-9_+-]*\n(.*?)```", gt or "", flags=re.S)
    inlines = re.findall(r"`([^`\n]{3,40})`", gt or "")
    tokens = Counter()
    for b in blocks:
        for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", b):
            tokens[tok.lower()] += 1
    for inl in inlines:
        for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", inl):
            tokens[tok.lower()] += 1
    if not tokens:
        return None
    pred_low = (pred or "").lower()
    hits = sum(1 for tok in tokens if tok in pred_low)
    return hits / len(tokens)


_MATH = re.compile(
    r"\\\[(.*?)\\\]|\\\((.*?)\\\)|\$\$(.*?)\$\$|(?<!\\)\$([^$\n]+?)(?<!\\)\$",
    re.S,
)


def _formula_recall(gt: str, pred: str) -> float | None:
    """Formula token presence only, not equation reconstruction accuracy."""
    tokens = set()
    for match in _MATH.finditer(gt or ""):
        expr = next(group for group in match.groups() if group is not None)
        tokens.update(re.findall(r"[a-z]{2,}|\d+(?:\.\d+)?", expr.lower()))
    tokens -= {"frac", "text", "mathrm", "mathbf", "left", "right", "begin",
               "end", "sqrt", "sum", "int", "cdot", "times", "mathcal", "operatorname"}
    observed = set(re.findall(r"[a-z]{2,}|\d+(?:\.\d+)?", pred.lower()))
    return len(tokens & observed) / len(tokens) if tokens else None


def _table_cells(gt: str) -> list[str]:
    """Only accept Markdown with a separator row or explicit tabular environments."""
    cells = []
    latex = re.compile(r"\\begin\{tabular\}\s*\{(?:[^{}]|\{[^{}]*\})*\}(.*?)\\end\{tabular\}", re.S)
    for table in latex.finditer(gt):
        body = re.sub(r"\\(?:hline|toprule|midrule|bottomrule)\b", " ", table[1])
        for row in re.split(r"\\\\", body):
            cols = re.split(r"(?<!\\)&", row)
            if len(cols) >= 2:
                cells.extend(cols)
    lines = latex.sub("\n", gt).splitlines()
    def columns(line):
        return re.split(r"(?<!\\)\|", line.strip().strip("|"))
    for i in range(1, len(lines)):
        sep = columns(lines[i])
        if len(sep) < 2 or not all(re.fullmatch(r"\s*:?-{3,}:?\s*", s) for s in sep):
            continue
        header = columns(lines[i - 1])
        if len(header) != len(sep):
            continue
        cells.extend(header)
        for line in lines[i + 1:]:
            row = columns(line)
            if len(row) != len(sep):
                break
            cells.extend(row)
    cleaned = [re.sub(r"\\(?:textbf|textit|mathrm|mathbf)\{([^{}]*)\}", r"\1", c)
               for c in cells]
    return [s for cell in cleaned if (s := _strip_md(cell.replace("$", "")).casefold())]


def _table_cell_recall(gt: str, pred: str) -> float | None:
    cells = _table_cells(gt)
    if not cells:
        return None
    pred_low = _strip_md(pred).casefold()
    numeric = set(re.findall(r"[+-]?\d+(?:\.\d+)?%?", pred_low))
    hits = sum(c in numeric if re.fullmatch(r"[+-]?\d+(?:\.\d+)?%?", c) else c in pred_low
               for c in cells)
    return hits / len(cells)


def _extract_pdf_full(pdf_path: Path, max_pages: int = 25) -> tuple[str, dict]:
    """调用 SourceLoom 真实 L1 PyMuPDF（+ 空页 L2 RapidOCR 兜底），与生产入库一致。"""
    import fitz

    t0 = time.perf_counter()
    doc = fitz.open(str(pdf_path))
    total_pages = len(doc)
    doc.close()

    l1_pages = 0
    l2_pages = 0
    empty_pages = 0
    err = None
    sections = []
    try:
        sections = extractors._read_pdf(pdf_path)
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
    l1_ms = (time.perf_counter() - t0) * 1000

    # 限制超长论文最多评测前 max_pages 页，与 InduOCRBench 一致
    eval_secs = sections[:max_pages]
    parts: list[str] = []
    missing_pages: list[int] = []
    for sec in eval_secs:
        if (sec.text or "").strip():
            parts.append(sec.text)
            l1_pages += 1
        else:
            missing_pages.append(sec.page or 0)

    l2_ms = 0.0
    if missing_pages:
        t1 = time.perf_counter()
        try:
            ocr_secs = ocr.ocr_pdf_pages(pdf_path, [p for p in missing_pages if p > 0], engine="rapidocr")
            by_page = {s.page: s.text for s in ocr_secs if (s.text or "").strip()}
            for p in missing_pages:
                if p in by_page:
                    parts.append(by_page[p])
                    l2_pages += 1
                else:
                    empty_pages += 1
        except Exception:
            empty_pages += len(missing_pages)
        l2_ms = (time.perf_counter() - t1) * 1000

    text = "\n\n".join(parts)
    return text, {
        "total_pages": total_pages,
        "eval_pages": len(eval_secs),
        "capped": total_pages > max_pages,
        "l1_pages": l1_pages,
        "l2_pages": l2_pages,
        "empty_pages": empty_pages,
        "l1_ms": round(l1_ms, 1),
        "l2_ms": round(l2_ms, 1),
        "error": err,
        "has_nul": "\x00" in text,
    }


def _cached_extract(pdf: Path, out_md: Path, max_pages: int, reuse: bool):
    # Do not invent page counts or timings for legacy caches.
    meta = out_md.with_suffix(".meta.json")
    source = hashlib.sha256(pdf.read_bytes()).hexdigest()
    key = [source, max_pages, indexer.PARSER_SIGNATURE]
    if reuse and out_md.exists() and meta.exists():
        try:
            cached = json.loads(meta.read_text(encoding="utf-8"))
            if (cached["key"] == key and not cached["info"]["error"]
                    and hashlib.sha256(out_md.read_bytes()).hexdigest() == cached["sha256"]):
                return out_md.read_text(encoding="utf-8"), {**cached["info"], "cache_hit": True}
        except (KeyError, TypeError, ValueError):
            pass
    text, info = _extract_pdf_full(pdf, max_pages=max_pages)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_bytes(text.encode("utf-8"))
    meta.write_text(json.dumps({"key": key, "info": info,
                                "sha256": hashlib.sha256(out_md.read_bytes()).hexdigest()}),
                    encoding="utf-8")
    return text, {**info, "cache_hit": False}


def _discover_readoc(data_root: Path) -> list[dict]:
    docs: list[dict] = []
    for split in ("arxiv", "github"):
        pdf_dir = data_root / "pdf" / split
        md_dir = data_root / "md" / split
        if not pdf_dir.is_dir():
            continue
        for pdf_path in sorted(pdf_dir.glob("*.pdf")):
            md_path = md_dir / f"{pdf_path.stem}.md"
            if md_path.exists():
                docs.append({
                    "doc_key": f"{split}/{pdf_path.stem}",
                    "split": split,
                    "stem": pdf_path.stem,
                    "pdf_path": pdf_path,
                    "md_path": md_path,
                })
    return docs


def _build_section_queries(docs: list[dict], *, per_doc: int = 3, seed: int = 42) -> list[dict]:
    """从 READoc 官方 Markdown 真值确定性构造真实信息检索问题（按章节标题 + 核心论述）。"""
    rng = random.Random(seed)
    queries: list[dict] = []
    for doc in docs:
        gt = doc["md_path"].read_text(encoding="utf-8", errors="replace")
        # 提取文档标题（首个非空 # 标题或首行）
        doc_title = doc["stem"]
        for line in gt.splitlines()[:25]:
            m = re.match(r"^\s*#\s+(.+)$", line)
            if m and len(_strip_md(m.group(1))) >= 4:
                doc_title = _strip_md(m.group(1))[:90]
                break

        # 按 ## / ### 切分章节，挑出含实质内容与显著实词的段落
        chunks: list[tuple[str, str]] = []
        cur_heading = doc_title
        buf: list[str] = []
        for line in gt.splitlines():
            m = re.match(r"^\s*#{1,4}\s+(.+)$", line)
            if m:
                if buf:
                    body = _strip_md("\n".join(buf))
                    if len(body) >= 120:
                        chunks.append((cur_heading, body))
                cur_heading = _strip_md(m.group(1))[:80]
                buf = []
            else:
                buf.append(line)
        if buf:
            body = _strip_md("\n".join(buf))
            if len(body) >= 120:
                chunks.append((cur_heading, body))

        # 过滤掉纯参考文献/目录/致谢段
        good = []
        for h, body in chunks:
            hl = h.lower()
            if any(skip in hl for skip in ("reference", "acknowledg", "license", "table of contents", "bibliography")):
                continue
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if 45 <= len(s.strip()) <= 260]
            if not sents:
                continue
            good.append((h, sents[0]))
        if not good:
            continue
        rng.shuffle(good)
        for h, sent in good[:per_doc]:
            # 提取显著关键词作为模拟用户查询，避免直接复制整句
            sig_words = [
                w for w in _words(sent)
                if len(w) >= 4 and w not in _STOP_EN and not w.isdigit()
            ]
            # 去重保序取前 6 个特征词
            uniq = list(dict.fromkeys(sig_words))[:6]
            if len(uniq) < 3:
                continue
            q_text = f"In {doc_title} ({h}), what is stated about {' '.join(uniq[:5])}?"
            queries.append({
                "doc_key": doc["doc_key"],
                "split": doc["split"],
                "doc_title": doc_title,
                "heading": h,
                "query": q_text,
                "supporting_facts": [sent],
            })
    return queries


def _fact_overlap(fact_texts: list[str], candidate_text: str) -> float:
    gt_tokens = [
        w for ft in fact_texts for w in _words(_strip_md(ft))
        if (len(w) >= 3 and w not in _STOP_EN) or any(ch.isdigit() for ch in w)
    ]
    if not gt_tokens:
        return 0.0
    uniq = list(dict.fromkeys(gt_tokens))
    low = (candidate_text or "").lower()
    return sum(1 for tok in uniq if tok in low) / len(uniq)


def _eval_retrieval(conn, queries: list[dict], path_to_key: dict[str, str], label: str) -> dict:
    r1 = r5 = r10 = 0
    mrr_sum = 0.0
    fact_hit5 = 0
    latencies: list[float] = []
    by_split: dict[str, list[dict]] = defaultdict(list)
    misses: list[dict] = []

    for q in queries:
        target = q["doc_key"]
        t0 = time.perf_counter()
        res = search.search(conn, q["query"], limit=10)
        latencies.append((time.perf_counter() - t0) * 1000)
        items = res.get("items") or []
        rank = 0
        top5_snips: list[str] = []
        for idx, item in enumerate(items, 1):
            rel = str(item.get("rel_path") or "").replace("\\", "/").lower()
            dk = path_to_key.get(rel)
            if idx <= 5:
                top5_snips.append(str(item.get("snippet") or ""))
                for extra in item.get("passages") or []:
                    top5_snips.append(str(extra.get("snippet") or ""))
            if dk == target and rank == 0:
                rank = idx
        hit1 = rank == 1
        hit5 = 1 <= rank <= 5
        hit10 = 1 <= rank <= 10
        rr = (1.0 / rank) if rank > 0 else 0.0
        fcov = _fact_overlap(q["supporting_facts"], "\n".join(top5_snips))
        fok = hit5 and fcov >= 0.30
        r1 += int(hit1)
        r5 += int(hit5)
        r10 += int(hit10)
        mrr_sum += rr
        fact_hit5 += int(fok)
        rec = {"split": q["split"], "doc_key": target, "rank": rank, "hit1": hit1, "hit5": hit5, "rr": rr, "fok": fok, "query": q["query"]}
        by_split[q["split"]].append(rec)
        if not hit5:
            misses.append(rec)

    n = max(1, len(queries))
    lat_sorted = sorted(latencies)
    split_agg = {}
    for sp, rows in sorted(by_split.items()):
        m = len(rows)
        split_agg[sp] = {
            "count": m,
            "r1": round(sum(x["hit1"] for x in rows) / m, 4),
            "r5": round(sum(x["hit5"] for x in rows) / m, 4),
            "mrr": round(sum(x["rr"] for x in rows) / m, 4),
            "fact_hit5": round(sum(x["fok"] for x in rows) / m, 4),
        }
    return {
        "arm": label,
        "total_queries": len(queries),
        "r1": round(r1 / n, 4),
        "r5": round(r5 / n, 4),
        "r10": round(r10 / n, 4),
        "mrr": round(mrr_sum / n, 4),
        "fact_hit5": round(fact_hit5 / n, 4),
        "p50_ms": round(lat_sorted[len(lat_sorted) // 2], 1) if lat_sorted else 0.0,
        "p95_ms": round(lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))], 1) if lat_sorted else 0.0,
        "by_split": split_agg,
        "misses": misses[:10],
    }


def _eval_qa(conn, queries: list[dict], unanswerable: list[dict], path_to_key: dict[str, str], label: str) -> dict:
    all_items = [{**q, "unanswerable": False} for q in queries] + [{**q, "unanswerable": True} for q in unanswerable]
    records: list[dict] = []
    for idx, q in enumerate(all_items, 1):
        t0 = time.perf_counter()
        windows = []
        events = list(agent.run(conn, q["query"], audit_windows=windows))
        ms = (time.perf_counter() - t0) * 1000
        ans_ev = next((e for e in events if e.get("type") == "answer"), {})
        done_ev = next((e for e in events if e.get("type") == "done"), {})
        sections = ans_ev.get("answer") or []
        pred = "\n".join(f"{t}\n{b}".strip() for t, b in sections).strip()
        mode = ans_ev.get("mode") or "error"
        evidence = ans_ev.get("evidence") or []
        citations = ans_ev.get("citations") or []

        cited_nums = [int(m) for m in re.findall(r"\[(\d{1,3})\]", pred)]
        cite_valid = all(1 <= n <= len(citations) for n in cited_nums) if cited_nums else True
        ev_keys = {path_to_key.get(str(e.get("rel_path") or "").replace("\\", "/").lower()) for e in evidence}
        cite_keys = {path_to_key.get(str(c.get("rel_path") or "").replace("\\", "/").lower()) for c in citations}
        target_in_ev = (q.get("doc_key") in ev_keys) if not q["unanswerable"] else None
        target_cited = (q.get("doc_key") in cite_keys) if not q["unanswerable"] else None
        abstained = bool(_ABSTAIN_RE.search(pred)) or (mode == "fallback" and not evidence)
        fcov = _fact_overlap(q.get("supporting_facts") or [], pred) if not q["unanswerable"] else 0.0
        answered_ok = (
            abstained if q["unanswerable"]
            else (not _ABSTAIN_RE.search(sections[0][1] if sections else "")
                  and (fcov >= 0.30 or (bool(target_cited) and fcov >= 0.22)))
        )
        usage = done_ev.get("usage") or {}
        rec = {
            "split": q.get("split"),
            "doc_key": q.get("doc_key"),
            "unanswerable": q["unanswerable"],
            "query": q["query"],
            "mode": mode,
            "answered_ok": bool(answered_ok),
            "abstained": abstained,
            "fact_cov": round(fcov, 3),
            "target_in_ev": target_in_ev,
            "target_cited": target_cited,
            "cite_valid": cite_valid,
            "model_calls": int(usage.get("model_calls") or 0),
            "evidence_chars": int(usage.get("chars") or 0),
            "ms": round(ms, 1),
            "pred_answer": pred,
            "read_windows": windows,
            "supporting_facts": q.get("supporting_facts", []),
            "evidence": evidence,
            "citations": citations,
            "verification_warnings": ans_ev.get("verification_warnings", []),
            "pred_preview": pred[:220].replace("\n", " "),
        }
        records.append(rec)
        tag = "UNANS" if q["unanswerable"] else q["split"]
        print(
            f"[{label} {idx:02d}/{len(all_items)}] {tag:6s} mode={mode:8s} ok={str(answered_ok):5s} "
            f"ev={str(target_in_ev):5s} cov={fcov:.2f} calls={rec['model_calls']} {ms:.0f}ms",
            flush=True,
        )

    ans_recs = [r for r in records if not r["unanswerable"]]
    unans_recs = [r for r in records if r["unanswerable"]]
    ms_list = sorted(r["ms"] for r in records)
    return {
        "arm": label,
        "total": len(records),
        "answerable": len(ans_recs),
        "unanswerable": len(unans_recs),
        "answer_acc": round(sum(r["answered_ok"] for r in ans_recs) / max(1, len(ans_recs)), 4),
        "avg_fact_cov": round(statistics.mean(r["fact_cov"] for r in ans_recs), 4) if ans_recs else 0.0,
        "target_in_ev_rate": round(sum(1 for r in ans_recs if r["target_in_ev"]) / max(1, len(ans_recs)), 4),
        "target_cited_rate": round(sum(1 for r in ans_recs if r["target_cited"]) / max(1, len(ans_recs)), 4),
        "abstention_acc": round(sum(r["abstained"] for r in unans_recs) / max(1, len(unans_recs)), 4) if unans_recs else 1.0,
        "cite_valid_rate": round(sum(r["cite_valid"] for r in records) / max(1, len(records)), 4),
        "fallback_rate": round(sum(1 for r in records if r["mode"] != "model") / max(1, len(records)), 4),
        "avg_calls": round(statistics.mean(r["model_calls"] for r in records), 2) if records else 0.0,
        "avg_ev_chars": round(statistics.mean(r["evidence_chars"] for r in records), 1) if records else 0.0,
        "p50_ms": round(ms_list[len(ms_list) // 2], 1) if ms_list else 0.0,
        "p95_ms": round(ms_list[min(len(ms_list) - 1, int(len(ms_list) * 0.95))], 1) if ms_list else 0.0,
        "records": records,
    }


def _render_report(payload: dict) -> str:
    l1 = payload["layer1_extraction"]
    l2_gt = payload["layer2_retrieval"]["arm_gt"]
    l2_ex = payload["layer2_retrieval"]["arm_extracted"]
    lines = [
        "# SourceLoom × READoc " + ("三层评测" if payload.get("layer3_qa") else "提取与检索评测（未运行模型问答）"),
        "",
        f"- 日期：{payload['generated_at']}",
        f"- 语料规模：**{l1['doc_count']} 篇真实 PDF**（arXiv 科研论文 {l1['by_split'].get('arxiv', {}).get('count', 0)} 篇 + GitHub 技术文档 {l1['by_split'].get('github', {}).get('count', 0)} 篇，总评测页数 {l1['eval_pages']} 页）",
        "",
        f"- 复用缓存 {sum(bool(row.get('cache_hit')) for row in l1['documents'])} 篇，耗时沿用原提取记录。截断 {sum(bool(row['capped']) for row in l1['documents'])} 篇。",
        "- 公式和表格指标仅检查文本出现，无法验证公式结构或单元格行列。检索题包含标题、章节和原文关键词。",
        "",
        "## 一、Layer 1：真实 PDF 结构化提取质量（vs 官方 Markdown 真值）",
        "",
        "| 分组 | 文档数 | 成功率 | TextEDS | Word F1 | 数字召回 | 标题召回 | 代码召回 | 公式词项出现率 | 单元格文本出现率 | 阅读顺序 | 平均耗时 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in ("overall", "arxiv", "github"):
        s = l1["overall"] if name == "overall" else l1["by_split"].get(name)
        if not s:
            continue
        def _pct(v):
            return f"{v*100:.1f}%" if v is not None else "—"
        lines.append(
            f"| **{name}** | {s['count']} | {_pct(s['ok_rate'])} | **{_pct(s['avg_eds'])}** | "
            f"{_pct(s['avg_word_f1'])} | {_pct(s['avg_num_recall'])} | {_pct(s['avg_heading_recall'])} | "
            f"{_pct(s['avg_code_recall'])} | {_pct(s['avg_formula_recall'])} (n={s['formula_n']}) | {_pct(s['avg_table_recall'])} (n={s['table_n']}) | "
            f"{_pct(s['avg_read_order'])} | {s['avg_ms']:.1f} ms |"
        )

    lines += [
        "",
        "### 最差样本 Top-8（用于根因排查）",
        "",
        "| 文档 | 页数(L1/L2) | TextEDS | Word F1 | 标题召回 | 阅读顺序 | 字符(GT/提取) | 耗时 |",
        "| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for w in l1["worst_cases"][:8]:
        hr = f"{w['heading_recall']*100:.1f}%" if w["heading_recall"] is not None else "—"
        lines.append(
            f"| `{w['doc_key']}` | {w['l1_pages']}/{w['l2_pages']} | {w['eds']*100:.1f}% | "
            f"{w['word_f1']*100:.1f}% | {hr} | {w['read_order']*100:.1f}% | "
            f"{w['gt_chars']}/{w['pred_chars']} | {w['l1_ms']+w['l2_ms']:.0f} ms |"
        )

    lines += [
        "",
        "## 二、Layer 2：跨文档检索对比（Arm A 官方 GT vs Arm B 拾源实际提取）",
        "",
        "| 指标 | Arm A（官方 GT） | Arm B（拾源提取） | 衰减（B − A） |",
        "| --- | ---: | ---: | ---: |",
        f"| **Doc Recall@1** | **{l2_gt['r1']*100:.1f}%** | **{l2_ex['r1']*100:.1f}%** | {(l2_ex['r1']-l2_gt['r1'])*100:+.1f} pts |",
        f"| **Doc Recall@5** | **{l2_gt['r5']*100:.1f}%** | **{l2_ex['r5']*100:.1f}%** | {(l2_ex['r5']-l2_gt['r5'])*100:+.1f} pts |",
        f"| **MRR** | **{l2_gt['mrr']:.4f}** | **{l2_ex['mrr']:.4f}** | {l2_ex['mrr']-l2_gt['mrr']:+.4f} |",
        f"| 章节实词重叠命中@5 | {l2_gt['fact_hit5']*100:.1f}% | {l2_ex['fact_hit5']*100:.1f}% | {(l2_ex['fact_hit5']-l2_gt['fact_hit5'])*100:+.1f} pts |",
        f"| 检索耗时 P50 / P95 | {l2_gt['p50_ms']:.1f} / {l2_gt['p95_ms']:.1f} ms | {l2_ex['p50_ms']:.1f} / {l2_ex['p95_ms']:.1f} ms | — |",
        "",
        "### 按来源拆分（arXiv vs GitHub）",
        "",
        "| 来源 | 题数 | GT R@1 | 提取 R@1 | GT R@5 | 提取 R@5 | GT MRR | 提取 MRR |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for sp in ("arxiv", "github"):
        a = l2_gt["by_split"].get(sp)
        b = l2_ex["by_split"].get(sp)
        if a and b:
            lines.append(
                f"| `{sp}` | {a['count']} | {a['r1']*100:.1f}% | {b['r1']*100:.1f}% | "
                f"{a['r5']*100:.1f}% | {b['r5']*100:.1f}% | {a['mrr']:.4f} | {b['mrr']:.4f} |"
            )

    qa = payload.get("layer3_qa")
    if qa:
        qg, qe = qa["arm_gt"], qa["arm_extracted"]
        lines += [
            "",
            f"## 三、Layer 3：端到端智能问答（`{payload.get('model')}`，{qg['answerable']} 可答 + {qg['unanswerable']} 无答案）",
            "",
            "| 指标 | Arm A（官方 GT） | Arm B（拾源提取） | 差值（B − A） |",
            "| --- | ---: | ---: | ---: |",
            f"| **自动词面通过率（需人工复核）** | **{qg['answer_acc']*100:.1f}%** | **{qe['answer_acc']*100:.1f}%** | {(qe['answer_acc']-qg['answer_acc'])*100:+.1f} pts |",
            f"| 支持事实实词平均重叠率 | {qg['avg_fact_cov']*100:.1f}% | {qe['avg_fact_cov']*100:.1f}% | {(qe['avg_fact_cov']-qg['avg_fact_cov'])*100:+.1f} pts |",
            f"| 目标文档进入选读率 | {qg['target_in_ev_rate']*100:.1f}% | {qe['target_in_ev_rate']*100:.1f}% | {(qe['target_in_ev_rate']-qg['target_in_ev_rate'])*100:+.1f} pts |",
            f"| 目标文档被正式引用率 | {qg['target_cited_rate']*100:.1f}% | {qe['target_cited_rate']*100:.1f}% | {(qe['target_cited_rate']-qg['target_cited_rate'])*100:+.1f} pts |",
            f"| **无答案拒答准确率** | **{qg['abstention_acc']*100:.1f}%** | **{qe['abstention_acc']*100:.1f}%** | {(qe['abstention_acc']-qg['abstention_acc'])*100:+.1f} pts |",
            f"| 引用编号合法率 | {qg['cite_valid_rate']*100:.1f}% | {qe['cite_valid_rate']*100:.1f}% | {(qe['cite_valid_rate']-qg['cite_valid_rate'])*100:+.1f} pts |",
            f"| fallback 退化率 | {qg['fallback_rate']*100:.1f}% | {qe['fallback_rate']*100:.1f}% | {(qe['fallback_rate']-qg['fallback_rate'])*100:+.1f} pts |",
            f"| 端到端耗时 P50 / P95 | {qg['p50_ms']:.0f} / {qg['p95_ms']:.0f} ms | {qe['p50_ms']:.0f} / {qe['p95_ms']:.0f} ms | — |",
        ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="READoc 3-layer SourceLoom evaluation")
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--preds-out", required=True)
    parser.add_argument("--reuse-preds", action="store_true")
    parser.add_argument("--max-pages", type=int, default=25)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--run-qa", action="store_true")
    parser.add_argument("--qa-per-split", type=int, default=10)
    parser.add_argument("--base-url", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--report-out", required=True)
    parser.add_argument("--json-out", required=True)
    args = parser.parse_args()

    data_root = Path(args.data_root)
    preds_dir = Path(args.preds_out)
    docs = _discover_readoc(data_root)
    print(f"Discovered {len(docs)} READoc PDF+MD pairs", flush=True)

    doc_rows: list[dict] = []
    for idx, doc in enumerate(docs, 1):
        gt_text = doc["md_path"].read_text(encoding="utf-8", errors="replace")
        out_md = preds_dir / doc["split"] / f"{doc['stem']}.md"
        pred_text, info = _cached_extract(doc["pdf_path"], out_md, args.max_pages, args.reuse_preds)

        ok = bool(pred_text.strip()) and not info["error"]
        prec, rec, f1 = _word_f1(gt_text, pred_text) if ok else (0.0, 0.0, 0.0)
        eds = _text_eds(gt_text, pred_text) if ok else 0.0
        nrec = _num_recall(gt_text, pred_text) if ok else 0.0
        hrec = _heading_recall(gt_text, pred_text) if ok else 0.0
        crec = _code_recall(gt_text, pred_text) if ok else 0.0
        frec = _formula_recall(gt_text, pred_text) if ok else _formula_recall(gt_text, "")
        trec = _table_cell_recall(gt_text, pred_text if ok else "")
        order = _reading_order(gt_text, pred_text) if ok else 0.0

        row = {
            **info,
            "doc_key": doc["doc_key"],
            "split": doc["split"],
            "ok": ok,
            "eds": round(eds, 4),
            "word_f1": round(f1, 4),
            "word_prec": round(prec, 4),
            "word_rec": round(rec, 4),
            "num_recall": round(nrec, 4) if nrec is not None else None,
            "heading_recall": round(hrec, 4) if hrec is not None else None,
            "code_recall": round(crec, 4) if crec is not None else None,
            "formula_recall": round(frec, 4) if frec is not None else None,
            "table_recall": round(trec, 4) if trec is not None else None,
            "read_order": round(order, 4),
            "gt_chars": len(gt_text),
            "pred_chars": len(pred_text),
        }
        doc_rows.append(row)
        print(
            f"[L1 {idx:02d}/{len(docs)}] {doc['doc_key']:24s} p={info['l1_pages']}/{info['l2_pages']} "
            f"EDS={eds*100:5.1f}% F1={f1*100:5.1f}% Ord={order*100:5.1f}% {info['l1_ms']+info['l2_ms']:.0f}ms",
            flush=True,
        )

    def _agg_l1(rows: list[dict]) -> dict:
        def _mean_opt(key: str):
            vals = [r[key] for r in rows if r.get(key) is not None]
            return round(statistics.mean(vals), 4) if vals else None
        return {
            "count": len(rows),
            "ok_rate": round(sum(1 for r in rows if r["ok"]) / max(1, len(rows)), 4),
            "nul_count": sum(1 for r in rows if r["has_nul"]),
            "avg_eds": round(statistics.mean(r["eds"] for r in rows), 4),
            "avg_word_f1": round(statistics.mean(r["word_f1"] for r in rows), 4),
            "avg_num_recall": _mean_opt("num_recall"),
            "avg_heading_recall": _mean_opt("heading_recall"),
            "avg_code_recall": _mean_opt("code_recall"),
            "formula_n": sum(r["formula_recall"] is not None for r in rows),
            "table_n": sum(r["table_recall"] is not None for r in rows),
            "avg_formula_recall": _mean_opt("formula_recall"),
            "avg_table_recall": _mean_opt("table_recall"),
            "avg_read_order": round(statistics.mean(r["read_order"] for r in rows), 4),
            "avg_ms": round(statistics.mean(r["l1_ms"] + r["l2_ms"] for r in rows), 1),
        }

    l1_summary = {
        "doc_count": len(doc_rows),
        "eval_pages": sum(r["eval_pages"] for r in doc_rows),
        "l1_pages": sum(r["l1_pages"] for r in doc_rows),
        "l2_pages": sum(r["l2_pages"] for r in doc_rows),
        "overall": _agg_l1(doc_rows),
        "by_split": {
            sp: _agg_l1([r for r in doc_rows if r["split"] == sp])
            for sp in ("arxiv", "github")
            if any(r["split"] == sp for r in doc_rows)
        },
        "worst_cases": sorted(doc_rows, key=lambda r: (r["ok"], r["eds"], r["word_f1"]))[:10],
        "documents": doc_rows,
    }

    # Layer 2 + optional Layer 3
    all_queries = _build_section_queries(docs, per_doc=3, seed=args.seed)
    print(f"Built {len(all_queries)} READoc section-anchored queries", flush=True)

    rng = random.Random(args.seed + 11)
    qa_queries: list[dict] = []
    for sp in ("arxiv", "github"):
        pool = [q for q in all_queries if q["split"] == sp]
        rng.shuffle(pool)
        # 优先每篇只抽 1 题覆盖更多文档
        seen_docs = set()
        for q in pool:
            if q["doc_key"] not in seen_docs and len([x for x in qa_queries if x["split"] == sp]) < args.qa_per_split:
                seen_docs.add(q["doc_key"])
                qa_queries.append(q)
    unans = [
        {"split": "unans", "doc_key": None, "query": q, "supporting_facts": []}
        for q in [
            "What is the exact GPU thermal throttling threshold of QuantumCore v9.4 compiler in the HyperVortex repository?",
            "In arXiv paper 9912.99999 on Martian Superconducting Lattices, what critical temperature was measured at 42 GPa?",
            "What CLI flag disables telemetry in the fictional PyNebula 7.2 distributed graph engine?",
            "How many qubits were entangled in the 2029 CERN Lunar Interferometer preprint?",
        ]
    ]

    import shutil
    l2_results: dict[str, dict] = {}
    l3_results: dict[str, dict] = {}
    old_schema = os.environ.get("SHIYUAN_DATABASE_SCHEMA")
    with tempfile.TemporaryDirectory(prefix="shiyuan_readoc_") as tmp:
        tmp_root = Path(tmp)
        for arm_name, folder in (("arm_gt", data_root / "md"), ("arm_extracted", preds_dir)):
            stage_dir = tmp_root / arm_name
            # Index only the matched documents, never cache metadata or leftover files.
            for doc in docs:
                rel = Path(doc["split"]) / (doc["stem"] + ".md")
                (stage_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(folder / rel, stage_dir / rel)
            schema = f"eval_readoc_{arm_name}_{os.getpid()}_{int(time.time())}"
            os.environ["SHIYUAN_DATABASE_SCHEMA"] = schema
            conn = db.connect()
            try:
                db.init_db(conn)
                src_rec = store.add_source(conn, stage_dir)
                scanner.scan_source(conn, src_rec["source_id"])
                indexer.index_pending(conn, src_rec["source_id"])
                path_to_key = {f"{d['split']}/{d['stem']}.md".lower(): d["doc_key"] for d in docs}
                l2_results[arm_name] = _eval_retrieval(conn, all_queries, path_to_key, arm_name)
                print(
                    f"[{arm_name} L2] R@1={l2_results[arm_name]['r1']*100:.1f}% "
                    f"R@5={l2_results[arm_name]['r5']*100:.1f}% MRR={l2_results[arm_name]['mrr']:.4f}",
                    flush=True,
                )
                if args.run_qa:
                    model_settings.update_settings(conn, {
                        "provider": "openai", "base_url": args.base_url,
                        "model": args.model, "api_key": args.api_key, "allow_cloud": True,
                    })
                    privacy_gate.update_cloud_redaction_policy(conn, False)
                    l3_results[arm_name] = _eval_qa(conn, qa_queries, unans, path_to_key, arm_name)
            finally:
                try:
                    conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
                except Exception:
                    pass
                conn.close()
    if old_schema is None:
        os.environ.pop("SHIYUAN_DATABASE_SCHEMA", None)
    else:
        os.environ["SHIYUAN_DATABASE_SCHEMA"] = old_schema

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "model": args.model if args.run_qa else None,
        "layer1_extraction": l1_summary,
        "layer2_retrieval": l2_results,
        "layer3_qa": l3_results or None,
    }
    Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json_out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md = _render_report(payload)
    Path(args.report_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report_out).write_text(md, encoding="utf-8")
    print(f"\nReport written to {args.report_out}", flush=True)


if __name__ == "__main__":
    main()
