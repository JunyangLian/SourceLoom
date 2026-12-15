"""RAG-Multi-Corpus 三层全链路评测脚本（L1 多格式提取 + L2 混合检索 + L3 智能问答）。

针对 udayallu/RAG-Multi-Corpus（5 个企业域 × 236 篇文档 × .pdf/.docx/.pptx/.html/.md + 1,252 题）：
- Layer 1：对全部 4 种非 MD 格式（PDF/DOCX/PPTX/HTML）逐篇调用 SourceLoom 真实 extractors.extract()，
  以官方 .md 为真值，统计各格式的成功率、TextEDS、Word F1、数字召回、阅读顺序与耗时，定位最差样本；
- Layer 2：将 236 篇文档按确定性比例混合为真实多格式库（25% PDF / 25% DOCX / 25% PPTX / 25% HTML），
  与官方 .md 真值库做双臂对照检索评测（Recall@1/5/10、MRR、Supporting Fact 命中率），按企业/题型/格式拆分；
- Layer 3（可选 --run-qa）：用真实大模型（或 fallback）跑双臂 agent.run() 端到端问答 + 无答案拒答集。
"""

from __future__ import annotations

import argparse
import csv
import difflib
import json
import os
import random
import re
import shutil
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

from shiyuan import agent, db, extractors, indexer, model_settings, privacy_gate, scanner, search, store

FORMATS = ("pdf", "docx", "pptx", "html")
ENTERPRISE_DIR_MAP = {
    "aventro motors": "Aventro Motors",
    "cendara university": "Cendara University",
    "cloudway 24": "CloudWay-24",
    "cloudway-24": "CloudWay-24",
    "velvera technologies": "Velvera Technologies",
    "zx bank": "ZX Bank",
}

_STOP_EN = {
    "the", "and", "for", "that", "with", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "their", "they", "them",
    "your", "you", "our", "into", "over", "under", "about", "more", "than",
    "also", "such", "when", "where", "which", "what", "how", "does", "did",
    "between", "through", "during", "within", "without", "using", "used",
    "each", "other", "these", "those", "been", "being", "may", "must", "should",
}
_ABSTAIN_RE = re.compile(
    r"(知识库中未找到|未找到相关|没有找到|无法确定|无法回答|无法判断|未提及|未包含|没有提供|not found|no relevant|cannot determine)",
    re.IGNORECASE,
)


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _strip_md(text: str) -> str:
    """将 Markdown 语法（标题符/粗体/链接/表格分隔行）规范化为纯文本以便公平比较。"""
    t = text or ""
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"(?m)^\s*\|?[\s:\-|]+\|?\s*$", " ", t)
    t = re.sub(r"[#*_`>|]", " ", t)
    return _norm_ws(t)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*", (text or "").lower())


def _numbers(text: str) -> list[str]:
    return re.findall(r"\d+(?:[.,]\d+)?%?", text or "")


def _text_eds(gt: str, pred: str) -> float:
    a = _strip_md(gt).lower()
    b = _strip_md(pred).lower()
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    a_c, b_c = a[:12000], b[:12000]
    try:
        from rapidfuzz.distance import Levenshtein
        return float(Levenshtein.normalized_similarity(a_c, b_c))
    except ImportError:
        return difflib.SequenceMatcher(None, a_c[:4000], b_c[:4000], autojunk=True).ratio()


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
    inter = sum((gn & pn).values())
    return inter / max(1, sum(gn.values()))


def _reading_order(gt: str, pred: str) -> float:
    """抽样 120 个 GT 词计算在预测文本中的最长递增子序列（顺序保真度）。"""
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
    last_idx = -1
    for w in sampled:
        positions = pos_map.get(w)
        if not positions:
            continue
        # 优先取 >= last_idx 的最小位置，否则取首次出现
        chosen = next((p for p in positions if p > last_idx), positions[0])
        seq.append(chosen)
        if chosen > last_idx:
            last_idx = chosen
    if not seq:
        return 0.0
    # LIS 长度 / len(sampled)
    tails: list[int] = []
    import bisect
    for val in seq:
        i = bisect.bisect_left(tails, val)
        if i == len(tails):
            tails.append(val)
        else:
            tails[i] = val
    return len(tails) / len(sampled)


def _discover_docs(corpus_root: Path) -> list[dict]:
    """扫描 5 个企业域的全部文档，建立 stem -> {md, pdf, docx, pptx, html} 映射。"""
    ds = corpus_root / "datasets"
    docs: list[dict] = []
    for ent_dir in sorted(p for p in ds.iterdir() if p.is_dir()):
        md_dir = ent_dir / "md"
        if not md_dir.is_dir():
            continue
        for md_path in sorted(md_dir.glob("*.md")):
            stem = md_path.stem
            variants: dict[str, Path] = {}
            for fmt in FORMATS:
                cand = ent_dir / fmt / f"{stem}.{fmt}"
                if cand.exists():
                    variants[fmt] = cand
            if not variants:
                continue
            docs.append({
                "doc_key": f"{ent_dir.name}/{stem}",
                "enterprise": ent_dir.name,
                "stem": stem,
                "md_name": md_path.name,
                "md_path": md_path,
                "variants": variants,
            })
    return docs


def _load_queries(corpus_root: Path, docs_by_key: dict[str, dict]) -> list[dict]:
    csv_path = corpus_root / "datasets" / "Dataset categories - queries_01122025.csv"
    if not csv_path.exists():
        csv_path = corpus_root / "bechmark" / "bechmark-agentic-references" / "Dataset categories - queries.csv"
    # 建立 (enterprise, normalized_filename_stem) -> doc_key 映射（兼容 Windows 字符替换如 : -> _）
    norm_lookup: dict[tuple[str, str], str] = {}
    for dk, info in docs_by_key.items():
        ent = info["enterprise"]
        stem_norm = re.sub(r"[^a-z0-9]+", "", info["stem"].lower())
        norm_lookup[(ent, stem_norm)] = dk

    queries: list[dict] = []
    with open(csv_path, "r", encoding="utf-8-sig", errors="replace") as f:
        for row in csv.DictReader(f):
            raw_ent = (row.get("Enterprise Name") or "").strip()
            ent = ENTERPRISE_DIR_MAP.get(raw_ent.lower())
            if not ent:
                continue
            qtype = (row.get("Query Type") or "").strip()
            qtext = (row.get("Query") or "").strip()
            if not qtext:
                continue
            sf_raw = row.get("Supporting Facts") or "[]"
            try:
                sf = json.loads(sf_raw)
            except Exception:
                continue
            if not isinstance(sf, list) or not sf:
                continue
            target_keys: list[str] = []
            fact_texts: list[str] = []
            for item in sf:
                if not isinstance(item, dict):
                    continue
                fn = (item.get("filename") or "").strip()
                ft = (item.get("text") or "").strip()
                if ft:
                    fact_texts.append(ft)
                if fn:
                    stem = Path(fn).stem
                    dk = norm_lookup.get((ent, re.sub(r"[^a-z0-9]+", "", stem.lower())))
                    if dk and dk not in target_keys:
                        target_keys.append(dk)
            if not target_keys:
                continue
            queries.append({
                "enterprise": ent,
                "query_type": qtype,
                "query": qtext,
                "target_doc_keys": target_keys,
                "supporting_facts": fact_texts,
            })
    return queries


def _run_layer1(docs: list[dict], *, max_docs: int | None = None) -> dict:
    """Layer 1：全格式提取质量评测（.pdf / .docx / .pptx / .html vs 官方 .md）。"""
    eval_docs = docs[:max_docs] if max_docs else docs
    by_fmt: dict[str, list[dict]] = {fmt: [] for fmt in FORMATS}
    for idx, doc in enumerate(eval_docs, 1):
        gt_text = doc["md_path"].read_text(encoding="utf-8", errors="replace")
        for fmt in FORMATS:
            path = doc["variants"].get(fmt)
            if path is None:
                continue
            t0 = time.perf_counter()
            err = None
            pred_text = ""
            has_nul = False
            try:
                secs = extractors.extract(path, fmt)
                pred_text = "\n\n".join(s.text for s in secs if (s.text or "").strip())
                has_nul = "\x00" in pred_text
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"
            ms = (time.perf_counter() - t0) * 1000
            if err or not pred_text.strip():
                by_fmt[fmt].append({
                    "doc_key": doc["doc_key"],
                    "format": fmt,
                    "ok": False,
                    "error": err or "empty_output",
                    "ms": round(ms, 1),
                    "eds": 0.0,
                    "word_prec": 0.0,
                    "word_rec": 0.0,
                    "word_f1": 0.0,
                    "num_recall": 0.0,
                    "read_order": 0.0,
                    "has_nul": has_nul,
                    "gt_chars": len(gt_text),
                    "pred_chars": len(pred_text),
                })
                continue
            prec, rec, f1 = _word_f1(gt_text, pred_text)
            eds = _text_eds(gt_text, pred_text)
            nrec = _num_recall(gt_text, pred_text)
            order = _reading_order(gt_text, pred_text)
            by_fmt[fmt].append({
                "doc_key": doc["doc_key"],
                "format": fmt,
                "ok": True,
                "error": None,
                "ms": round(ms, 1),
                "eds": round(eds, 4),
                "word_prec": round(prec, 4),
                "word_rec": round(rec, 4),
                "word_f1": round(f1, 4),
                "num_recall": round(nrec, 4) if nrec is not None else None,
                "read_order": round(order, 4),
                "has_nul": has_nul,
                "gt_chars": len(gt_text),
                "pred_chars": len(pred_text),
            })
        if idx % 50 == 0 or idx == len(eval_docs):
            print(f"[L1] extracted {idx}/{len(eval_docs)} docs (x4 formats)", flush=True)

    summary: dict[str, dict] = {}
    worst: dict[str, list[dict]] = {}
    for fmt, rows in by_fmt.items():
        if not rows:
            continue
        num_vals = [r["num_recall"] for r in rows if r["num_recall"] is not None]
        ms_vals = sorted(r["ms"] for r in rows)
        summary[fmt] = {
            "count": len(rows),
            "ok_rate": round(sum(1 for r in rows if r["ok"]) / len(rows), 4),
            "nul_count": sum(1 for r in rows if r["has_nul"]),
            "avg_eds": round(statistics.mean(r["eds"] for r in rows), 4),
            "avg_word_f1": round(statistics.mean(r["word_f1"] for r in rows), 4),
            "avg_word_prec": round(statistics.mean(r["word_prec"] for r in rows), 4),
            "avg_word_rec": round(statistics.mean(r["word_rec"] for r in rows), 4),
            "avg_num_recall": round(statistics.mean(num_vals), 4) if num_vals else 1.0,
            "avg_read_order": round(statistics.mean(r["read_order"] for r in rows), 4),
            "avg_ms": round(statistics.mean(ms_vals), 1),
            "p95_ms": round(ms_vals[min(len(ms_vals) - 1, int(len(ms_vals) * 0.95))], 1),
        }
        worst[fmt] = sorted(rows, key=lambda r: (r["ok"], r["eds"], r["word_f1"]))[:6]
    return {"by_format": summary, "worst_cases": worst, "total_docs": len(eval_docs)}


def _build_corpus_and_index(conn, docs: list[dict], mode: str, seed: int, tmp_root: Path) -> tuple[Path, dict[str, str], dict[str, str]]:
    """构造测试库并走完整 scanner + indexer 入库。

    mode == 'gt'：全部使用官方 .md；
    mode == 'mixed'：每篇文档确定性分配到 .pdf / .docx / .pptx / .html 之一（各占 25%）。
    返回 (corpus_dir, rel_path_to_doc_key, doc_key_to_format)。
    """
    rng = random.Random(seed)
    cdir = tmp_root / f"corpus_{mode}"
    cdir.mkdir(parents=True, exist_ok=True)
    path_to_key: dict[str, str] = {}
    key_to_fmt: dict[str, str] = {}
    for idx, doc in enumerate(docs):
        ent_dir = cdir / doc["enterprise"]
        ent_dir.mkdir(parents=True, exist_ok=True)
        if mode == "gt":
            src = doc["md_path"]
            fmt = "md"
        else:
            avail = [f for f in FORMATS if f in doc["variants"]]
            fmt = avail[idx % len(avail)]
            src = doc["variants"][fmt]
        dst = ent_dir / src.name
        shutil.copy2(src, dst)
        path_to_key[f"{doc['enterprise']}/{src.name}".lower()] = doc["doc_key"]
        key_to_fmt[doc["doc_key"]] = fmt

    src_rec = store.add_source(conn, cdir)
    scanner.scan_source(conn, src_rec["source_id"])
    indexer.index_pending(conn, src_rec["source_id"])
    return cdir, path_to_key, key_to_fmt


def _sample_queries(queries: list[dict], *, per_enterprise: int, seed: int) -> list[dict]:
    """按企业域 + 题型均匀分层抽样。"""
    rng = random.Random(seed)
    by_ent: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for q in queries:
        by_ent[q["enterprise"]][q["query_type"]].append(q)
    selected: list[dict] = []
    for ent in sorted(by_ent):
        types = sorted(by_ent[ent], key=lambda t: -len(by_ent[ent][t]))
        ent_picked: list[dict] = []
        # 轮询各题型保证全覆盖
        pools = {t: list(by_ent[ent][t]) for t in types}
        for t in pools:
            rng.shuffle(pools[t])
        while len(ent_picked) < per_enterprise:
            progressed = False
            for t in types:
                if pools[t] and len(ent_picked) < per_enterprise:
                    ent_picked.append(pools[t].pop())
                    progressed = True
            if not progressed:
                break
        selected.extend(ent_picked)
    return selected


def _fact_overlap(fact_texts: list[str], candidate_text: str) -> float:
    """检查 Supporting Facts 中的实词与数字在候选文本中的覆盖率。"""
    gt_tokens = [
        w for ft in fact_texts for w in _words(_strip_md(ft))
        if (len(w) >= 3 and w not in _STOP_EN) or any(ch.isdigit() for ch in w)
    ]
    if not gt_tokens:
        return 0.0
    uniq = list(dict.fromkeys(gt_tokens))
    low = (candidate_text or "").lower()
    hit = sum(1 for tok in uniq if tok in low)
    return hit / len(uniq)


def _eval_retrieval_arm(conn, queries: list[dict], path_to_key: dict[str, str], key_to_fmt: dict[str, str], label: str) -> dict:
    r1 = r5 = r10 = 0
    mrr_sum = 0.0
    fact_hit5 = 0
    latencies: list[float] = []
    by_qtype: dict[str, list[dict]] = defaultdict(list)
    by_fmt: dict[str, list[dict]] = defaultdict(list)
    by_ent: dict[str, list[dict]] = defaultdict(list)
    misses: list[dict] = []

    for q in queries:
        targets = set(q["target_doc_keys"])
        t0 = time.perf_counter()
        res = search.search(conn, q["query"], limit=10)
        ms = (time.perf_counter() - t0) * 1000
        latencies.append(ms)
        items = res.get("items") or []
        rank = 0
        top5_snippets: list[str] = []
        for idx, item in enumerate(items, 1):
            rel = str(item.get("rel_path") or "").replace("\\", "/").lower()
            dk = path_to_key.get(rel)
            if idx <= 5:
                top5_snippets.append(str(item.get("snippet") or ""))
                for extra in item.get("passages") or []:
                    top5_snippets.append(str(extra.get("snippet") or ""))
            if dk in targets and rank == 0:
                rank = idx
        hit1 = rank == 1
        hit5 = 1 <= rank <= 5
        hit10 = 1 <= rank <= 10
        rr = (1.0 / rank) if rank > 0 else 0.0
        f_cov = _fact_overlap(q["supporting_facts"], "\n".join(top5_snippets))
        f_ok = hit5 and f_cov >= 0.35

        r1 += int(hit1)
        r5 += int(hit5)
        r10 += int(hit10)
        mrr_sum += rr
        fact_hit5 += int(f_ok)

        rec = {
            "enterprise": q["enterprise"],
            "query_type": q["query_type"],
            "format": key_to_fmt.get(next(iter(targets)), "md"),
            "rank": rank,
            "hit1": hit1,
            "hit5": hit5,
            "hit10": hit10,
            "rr": rr,
            "fact_ok": f_ok,
            "fact_cov": round(f_cov, 3),
            "query": q["query"],
            "target": next(iter(targets)),
            "top1": (items[0].get("rel_path") if items else None),
        }
        by_qtype[q["query_type"]].append(rec)
        by_fmt[rec["format"]].append(rec)
        by_ent[q["enterprise"]].append(rec)
        if not hit5:
            misses.append(rec)

    n = max(1, len(queries))
    lat_sorted = sorted(latencies)

    def _agg(group: dict[str, list[dict]]) -> dict[str, dict]:
        out = {}
        for k, rows in sorted(group.items()):
            m = len(rows)
            out[k] = {
                "count": m,
                "r1": round(sum(x["hit1"] for x in rows) / m, 4),
                "r5": round(sum(x["hit5"] for x in rows) / m, 4),
                "mrr": round(sum(x["rr"] for x in rows) / m, 4),
                "fact_hit5": round(sum(x["fact_ok"] for x in rows) / m, 4),
            }
        return out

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
        "by_query_type": _agg(by_qtype),
        "by_format": _agg(by_fmt),
        "by_enterprise": _agg(by_ent),
        "misses": misses[:15],
    }


def _eval_qa_arm(
    conn,
    queries: list[dict],
    unanswerable: list[dict],
    path_to_key: dict[str, str],
    key_to_fmt: dict[str, str],
    label: str,
) -> dict:
    all_items = [{**q, "unanswerable": False} for q in queries] + [
        {**q, "unanswerable": True} for q in unanswerable
    ]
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

        # 检查引用编号是否全部在合法范围内
        cited_nums = [int(m) for m in re.findall(r"\[(\d{1,3})\]", pred)]
        cite_valid = all(1 <= n <= len(citations) for n in cited_nums) if cited_nums else True

        targets = set(q.get("target_doc_keys") or [])
        ev_keys = {
            path_to_key.get(str(e.get("rel_path") or "").replace("\\", "/").lower())
            for e in evidence
        }
        cite_keys = {
            path_to_key.get(str(c.get("rel_path") or "").replace("\\", "/").lower())
            for c in citations
        }
        target_in_ev = bool(targets & ev_keys) if not q["unanswerable"] else None
        target_cited = bool(targets & cite_keys) if not q["unanswerable"] else None

        abstained = bool(_ABSTAIN_RE.search(pred)) or mode == "fallback" and not evidence
        fact_cov = _fact_overlap(q.get("supporting_facts") or [], pred) if not q["unanswerable"] else 0.0
        # 若支持事实里含关键数字，也核验数字覆盖率
        gt_nums = list(dict.fromkeys(n for ft in (q.get("supporting_facts") or []) for n in _numbers(ft)))
        num_ok = True
        if gt_nums and not q["unanswerable"]:
            num_hits = sum(1 for n in gt_nums if n in set(_numbers(re.sub(r"\[\d+\]", "", pred))))
            num_ok = num_hits == len(gt_nums)
        # 回答合格判定：未拒答 + 事实实词覆盖 >= 0.35（或目标已引用且覆盖 >= 0.28 且数字命中）
        answered_ok = (
            abstained if q["unanswerable"]
            else (not _ABSTAIN_RE.search(sections[0][1] if sections else "")
                  and ((fact_cov >= 0.35 and num_ok) or (bool(target_cited) and fact_cov >= 0.28 and num_ok)))
        )

        usage = done_ev.get("usage") or {}
        rec = {
            "enterprise": q.get("enterprise"),
            "query_type": q.get("query_type"),
            "format": key_to_fmt.get(next(iter(targets), ""), "md") if targets else "none",
            "unanswerable": q["unanswerable"],
            "query": q["query"],
            "mode": mode,
            "answered_ok": bool(answered_ok),
            "abstained": abstained,
            "fact_cov": round(fact_cov, 3),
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
            "pred_preview": pred[:240].replace("\n", " "),
            "fact_preview": " | ".join(q.get("supporting_facts") or [])[:200],
        }
        records.append(rec)
        tag = "UNANS" if q["unanswerable"] else q["query_type"]
        print(
            f"[{label} {idx:02d}/{len(all_items)}] {tag:12s} fmt={rec['format']:4s} mode={mode:8s} "
            f"ok={str(answered_ok):5s} ev={str(target_in_ev):5s} cov={fact_cov:.2f} calls={rec['model_calls']} {ms:.0f}ms",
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


def _configure_model(conn, base_url: str, model: str, api_key: str) -> None:
    model_settings.update_settings(conn, {
        "provider": "openai",
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "allow_cloud": True,
    })
    privacy_gate.update_cloud_redaction_policy(conn, False)


def _render_report(payload: dict) -> str:
    l1 = payload["layer1_extraction"]
    l2_gt = payload["layer2_retrieval"]["arm_gt"]
    l2_mx = payload["layer2_retrieval"]["arm_mixed"]
    lines = [
        "# SourceLoom × RAG-Multi-Corpus 三层全链路评测报告",
        "",
        f"- 日期：{payload['generated_at']}",
        f"- 语料规模：**{payload['doc_count']} 篇企业文档**（5 个企业域 × 4 种非 MD 格式：`.pdf` / `.docx` / `.pptx` / `.html`，共 {payload['doc_count'] * 4} 份多格式文件）",
        f"- 检索题量：**{l2_gt['total_queries']} 题**（按企业与题型分层抽样）",
        "",
        "## 一、Layer 1：多格式文档提取质量（vs 官方 `.md` 真值）",
        "",
        "| 格式 | 文档数 | 成功率 | NUL 数 | TextEDS | Word F1 | 数字召回 | 阅读顺序 | 平均耗时 | P95 耗时 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for fmt in FORMATS:
        s = l1["by_format"].get(fmt)
        if not s:
            continue
        lines.append(
            f"| `.{fmt}` | {s['count']} | {s['ok_rate']*100:.1f}% | {s['nul_count']} | "
            f"**{s['avg_eds']*100:.1f}%** | {s['avg_word_f1']*100:.1f}% | "
            f"{s['avg_num_recall']*100:.1f}% | {s['avg_read_order']*100:.1f}% | "
            f"{s['avg_ms']:.1f} ms | {s['p95_ms']:.1f} ms |"
        )

    lines += [
        "",
        "### 各格式最差样本 Top-3",
        "",
        "| 格式 | 文档 | 状态 | TextEDS | Word F1 | 数字召回 | 字符(GT/提取) | 备注 |",
        "| --- | --- | :---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for fmt in FORMATS:
        for w in (l1["worst_cases"].get(fmt) or [])[:3]:
            nr = f"{w['num_recall']*100:.1f}%" if w["num_recall"] is not None else "—"
            lines.append(
                f"| `.{fmt}` | `{w['doc_key']}` | {'OK' if w['ok'] else 'FAIL'} | "
                f"{w['eds']*100:.1f}% | {w['word_f1']*100:.1f}% | {nr} | "
                f"{w['gt_chars']}/{w['pred_chars']} | {w['error'] or '—'} |"
            )

    lines += [
        "",
        "## 二、Layer 2：跨企业多格式混合检索（Arm A 官方 `.md` vs Arm B 混合提取库）",
        "",
        "| 指标 | Arm A（官方 `.md`） | Arm B（PDF/DOCX/PPTX/HTML 混合） | 提取导致的衰减（B − A） |",
        "| --- | ---: | ---: | ---: |",
        f"| **Doc Recall@1** | **{l2_gt['r1']*100:.1f}%** | **{l2_mx['r1']*100:.1f}%** | {(l2_mx['r1']-l2_gt['r1'])*100:+.1f} pts |",
        f"| **Doc Recall@5** | **{l2_gt['r5']*100:.1f}%** | **{l2_mx['r5']*100:.1f}%** | {(l2_mx['r5']-l2_gt['r5'])*100:+.1f} pts |",
        f"| Doc Recall@10 | {l2_gt['r10']*100:.1f}% | {l2_mx['r10']*100:.1f}% | {(l2_mx['r10']-l2_gt['r10'])*100:+.1f} pts |",
        f"| **MRR** | **{l2_gt['mrr']:.4f}** | **{l2_mx['mrr']:.4f}** | {l2_mx['mrr']-l2_gt['mrr']:+.4f} |",
        f"| 支持事实词面命中@5 | {l2_gt['fact_hit5']*100:.1f}% | {l2_mx['fact_hit5']*100:.1f}% | {(l2_mx['fact_hit5']-l2_gt['fact_hit5'])*100:+.1f} pts |",
        f"| 检索耗时 P50 / P95 | {l2_gt['p50_ms']:.1f} / {l2_gt['p95_ms']:.1f} ms | {l2_mx['p50_ms']:.1f} / {l2_mx['p95_ms']:.1f} ms | — |",
        "",
        "### 按源文件格式拆分（Arm B 混合提取库）",
        "",
        "| 格式 | 题数 | Recall@1 | Recall@5 | MRR | Fact 命中@5 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for fmt, row in l2_mx["by_format"].items():
        lines.append(
            f"| `.{fmt}` | {row['count']} | {row['r1']*100:.1f}% | {row['r5']*100:.1f}% | "
            f"{row['mrr']:.4f} | {row['fact_hit5']*100:.1f}% |"
        )

    lines += [
        "",
        "### 按题型拆分（Arm A vs Arm B）",
        "",
        "| 题型 | 题数 | GT R@1 | 混合 R@1 | GT R@5 | 混合 R@5 | GT MRR | 混合 MRR |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for qt in sorted(l2_gt["by_query_type"]):
        a = l2_gt["by_query_type"][qt]
        b = l2_mx["by_query_type"].get(qt, a)
        lines.append(
            f"| `{qt}` | {a['count']} | {a['r1']*100:.1f}% | {b['r1']*100:.1f}% | "
            f"{a['r5']*100:.1f}% | {b['r5']*100:.1f}% | {a['mrr']:.4f} | {b['mrr']:.4f} |"
        )

    qa = payload.get("layer3_qa")
    if qa:
        qg, qm = qa["arm_gt"], qa["arm_mixed"]
        lines += [
            "",
            f"## 三、Layer 3：端到端智能问答（`{payload.get('model')}`，{qg['answerable']} 可答 + {qg['unanswerable']} 无答案）",
            "",
            "| 指标 | Arm A（官方 `.md`） | Arm B（PDF/DOCX/PPTX/HTML 混合） | 差值（B − A） |",
            "| --- | ---: | ---: | ---: |",
            f"| **自动词面通过率（需人工复核）** | **{qg['answer_acc']*100:.1f}%** | **{qm['answer_acc']*100:.1f}%** | {(qm['answer_acc']-qg['answer_acc'])*100:+.1f} pts |",
            f"| 支持事实实词平均重叠率 | {qg['avg_fact_cov']*100:.1f}% | {qm['avg_fact_cov']*100:.1f}% | {(qm['avg_fact_cov']-qg['avg_fact_cov'])*100:+.1f} pts |",
            f"| 目标文档进入选读率 | {qg['target_in_ev_rate']*100:.1f}% | {qm['target_in_ev_rate']*100:.1f}% | {(qm['target_in_ev_rate']-qg['target_in_ev_rate'])*100:+.1f} pts |",
            f"| 目标文档被正式引用率 | {qg['target_cited_rate']*100:.1f}% | {qm['target_cited_rate']*100:.1f}% | {(qm['target_cited_rate']-qg['target_cited_rate'])*100:+.1f} pts |",
            f"| **无答案拒答准确率** | **{qg['abstention_acc']*100:.1f}%** | **{qm['abstention_acc']*100:.1f}%** | {(qm['abstention_acc']-qg['abstention_acc'])*100:+.1f} pts |",
            f"| 引用编号合法率 | {qg['cite_valid_rate']*100:.1f}% | {qm['cite_valid_rate']*100:.1f}% | {(qm['cite_valid_rate']-qg['cite_valid_rate'])*100:+.1f} pts |",
            f"| fallback 退化率 | {qg['fallback_rate']*100:.1f}% | {qm['fallback_rate']*100:.1f}% | {(qm['fallback_rate']-qg['fallback_rate'])*100:+.1f} pts |",
            f"| 平均模型调用 / 证据字符 | {qg['avg_calls']} 次 / {qg['avg_ev_chars']:.0f} 字 | {qm['avg_calls']} 次 / {qm['avg_ev_chars']:.0f} 字 | — |",
            f"| 端到端耗时 P50 / P95 | {qg['p50_ms']:.0f} / {qg['p95_ms']:.0f} ms | {qm['p50_ms']:.0f} / {qm['p95_ms']:.0f} ms | — |",
        ]
        failed = [r for r in qm["records"] if not r["unanswerable"] and not r["answered_ok"]]
        if failed:
            lines += [
                "",
                f"### Layer 3 Arm B 未通过样例（共 {len(failed)} 题）",
                "",
                "| 企业 | 题型 | 格式 | 选读命中 | 事实覆盖 | 问题 | 回答摘要 |",
                "| --- | --- | :---: | :---: | ---: | --- | --- |",
            ]
            for r in failed[:12]:
                lines.append(
                    f"| {r['enterprise']} | `{r['query_type']}` | `.{r['format']}` | {r['target_in_ev']} | "
                    f"{r['fact_cov']*100:.0f}% | {r['query'][:60].replace('|', '/')} | {r['pred_preview'][:90].replace('|', '/')} |"
                )

    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="RAG-Multi-Corpus 3-layer SourceLoom evaluation")
    parser.add_argument("--corpus-root", required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--per-enterprise-retrieval", type=int, default=50)
    parser.add_argument("--per-enterprise-qa", type=int, default=5)
    parser.add_argument("--unanswerable", type=int, default=6)
    parser.add_argument("--run-qa", action="store_true")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--report-out", required=True)
    parser.add_argument("--json-out", required=True)
    args = parser.parse_args()

    corpus_root = Path(args.corpus_root)
    docs = _discover_docs(corpus_root)
    docs_by_key = {d["doc_key"]: d for d in docs}
    all_queries = _load_queries(corpus_root, docs_by_key)
    print(f"Discovered {len(docs)} multi-format docs, {len(all_queries)} matched queries", flush=True)

    # Layer 1
    l1 = _run_layer1(docs)

    # Layer 2 + optional Layer 3 in isolated PG schemas
    ret_queries = _sample_queries(all_queries, per_enterprise=args.per_enterprise_retrieval, seed=args.seed)
    qa_queries = _sample_queries(all_queries, per_enterprise=args.per_enterprise_qa, seed=args.seed + 7)
    unans_queries = [
        {"enterprise": "External", "query_type": "Unanswerable", "query": q, "target_doc_keys": [], "supporting_facts": []}
        for q in [
            "What is the maximum annual cashback limit on NovaPay Quantum Platinum Card in 2025?",
            "How many undergraduate campuses does Meridian Polytechnic Institute operate in Norway?",
            "What is the towing capacity of the Horizon Motors Atlas V8 hybrid pickup truck?",
            "Which ISO 27017 regions does StratosGrid Cloud offer for bare-metal GPU clusters in Antarctica?",
            "What is the warranty period for LuminaBio's Series-9 portable DNA sequencer?",
            "How much is the late fee for Apex Federal Credit Union's Titanium Business Mortgage?",
        ][:args.unanswerable]
    ]

    l2_results: dict[str, dict] = {}
    l3_results: dict[str, dict] = {}
    old_schema = os.environ.get("SHIYUAN_DATABASE_SCHEMA")
    with tempfile.TemporaryDirectory(prefix="shiyuan_rmc_") as tmp:
        tmp_root = Path(tmp)
        for arm_mode, arm_name in (("gt", "arm_gt"), ("mixed", "arm_mixed")):
            schema = f"eval_rmc_{arm_mode}_{os.getpid()}_{int(time.time())}"
            os.environ["SHIYUAN_DATABASE_SCHEMA"] = schema
            conn = db.connect()
            try:
                db.init_db(conn)
                t0 = time.perf_counter()
                _, path_to_key, key_to_fmt = _build_corpus_and_index(conn, docs, arm_mode, args.seed, tmp_root)
                print(f"[{arm_name}] indexed {len(docs)} docs in {time.perf_counter()-t0:.1f}s", flush=True)
                l2_results[arm_name] = _eval_retrieval_arm(conn, ret_queries, path_to_key, key_to_fmt, arm_name)
                print(
                    f"[{arm_name} L2] R@1={l2_results[arm_name]['r1']*100:.1f}% "
                    f"R@5={l2_results[arm_name]['r5']*100:.1f}% MRR={l2_results[arm_name]['mrr']:.4f} "
                    f"Fact@5={l2_results[arm_name]['fact_hit5']*100:.1f}%",
                    flush=True,
                )
                if args.run_qa:
                    _configure_model(conn, args.base_url, args.model, args.api_key)
                    l3_results[arm_name] = _eval_qa_arm(conn, qa_queries, unans_queries, path_to_key, key_to_fmt, arm_name)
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
        "doc_count": len(docs),
        "model": args.model if args.run_qa else None,
        "layer1_extraction": l1,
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
