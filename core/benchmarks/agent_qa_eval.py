"""第 3 层：智能问答（shiyuan.agent）端到端评测脚本。

支持在「Arm A：官方 GT Markdown」与「Arm B：SourceLoom 实际提取文档」上
运行完整 `agent.run()` 链路（含按文档类型分层抽样、无答案拒答集与云端脱敏还原专项），
衡量真实大模型下的 6 项核心基座指标：
1. 答案命中率（Strict 关键片段命中 + Relaxed 词面/数值等价命中 + CharF1）
2. 引用合法率（无越界编号）与引文词面重叠通过率（带 `[n]` 的句子与所指证据窗口的词面支撑）
3. 无答案拒答校准率（Abstention Accuracy，使用刻意排除出库的真实问题）
4. 多文档分歧识别与退化率（模型调用失败退化为 fallback 的比例）
5. 云端脱敏→本地还原完整率（检测回答中是否残留 `【姓名1】` 占位符以及原敏感词是否准确还原）
6. 延迟（P50 / P95）、平均模型调用次数、步骤数与证据字数成本
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import statistics
import sys
import tempfile
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import agent, db, fact_checks, indexer, model_settings, pg0_runtime, scanner, store  # noqa: E402
from benchmarks.induocr_eval import answer_covered, compact_text, infer_category  # noqa: E402

_CITE_RE = re.compile(r"\[(\d{1,3})\]")
_PLACEHOLDER_LEAK_RE = re.compile(r"【(?:姓名|手机号|邮箱|身份证|银行卡|公司|机构|地址)\d+】")
_ABSTAIN_RE = re.compile(r"(未找到|没有找到|未提及|未提供|无法确定|无相关|缺乏|没有相关|未包含|未能找到)")


def _char_f1(pred: str, gold: str) -> float:
    ca = Counter(compact_text(pred))
    cb = Counter(compact_text(gold))
    if not ca or not cb:
        return 0.0
    inter = sum((ca & cb).values())
    p = inter / sum(ca.values())
    r = inter / sum(cb.values())
    return (2 * p * r / (p + r)) if (p + r) > 0 else 0.0


def score_answer(pred: str, gold: str, question: str = "") -> tuple[bool, bool]:
    """Literal and relaxed signals for review. Do not infer correctness from overlap alone."""
    clean = _CITE_RE.sub("", pred)
    if not gold.strip() or not clean.strip():
        return False, False
    exact = fact_checks.compact(gold).casefold() in fact_checks.compact(clean).casefold()
    if re.search(r"逐字|完整引用|原文照录|verbatim", question, re.I):
        return exact, exact
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?%?", gold.strip()):
        if re.search(r"几笔|多少笔|多少项|几项|how many", question, re.I):
            summary = re.split(r"[。！？\n]", clean)[0]
            count = re.search(r"(?<![第零一二三四五六七八九十])([0-9]+|[一二三四五六七八九十])\s*(?:笔|起|项|个|种|套)", summary)
            if count:
                n = count[1]
                return n == gold, n == gold or str("〇一二三四五六七八九十".find(n)) == gold
        without_dates = re.sub(r"\d+\s*[年月日]", "", clean)
        hit = gold in fact_checks.numbers(without_dates)
        return hit, hit
    if not fact_checks.numbers(gold) <= fact_checks.numbers(clean):
        return False, False
    if not fact_checks.quantities(gold) <= fact_checks.quantities(clean):
        return False, False
    # Every listed entity must be present. Synonyms / translations need manual review.
    if re.search(r"哪两|哪几|哪些", question):
        parts = re.split(r"和|以及|、|与", re.split(r"[,，;；]", gold)[0])
        if len(parts) > 1 and not all(compact_text(p) in compact_text(clean) for p in parts):
            return False, False
    # Keep overlap for paraphrases only after the type-specific guards.
    ref = compact_text(gold)
    text = compact_text(clean)
    if exact or answer_covered(clean, gold, ""):
        return exact, True
    if len(ref) < 4:
        return False, False
    grams = {ref[i:i + 2] for i in range(len(ref) - 1)}
    return False, sum(g in text for g in grams) / len(grams) >= 0.55


def _relaxed_match(pred: str, gold: str, question: str = "") -> bool:
    return score_answer(pred, gold, question)[1]


def _citation_faithfulness(conn, sections: list[list[str]], citations: list[dict]) -> dict:
    """检查回答中每个带 `[n]` 的句子是否与第 n 条证据（snippet + 所在文档窗口）存在词面支撑。"""
    by_n: dict[int, str] = {}
    doc_cache: dict[str, str] = {}
    for c in citations:
        if c.get("n") is None:
            continue
        n = int(c["n"])
        pieces = [c.get("snippet") or ""]
        loc_id = c.get("location_id")
        if loc_id:
            if loc_id not in doc_cache:
                try:
                    doc_cache[loc_id] = indexer.location_text(conn, loc_id).get("text") or ""
                except Exception:
                    doc_cache[loc_id] = ""
            # 补充该引文实际对应的读取窗口（与 agent._window 一致）
            full_doc = doc_cache[loc_id]
            if full_doc:
                span = c.get("range") or {}
                if "startOffset" in span and "endOffset" in span:
                    pieces = [full_doc[span["startOffset"]:span["endOffset"]]]
                else:
                    pieces.append(agent._window(full_doc, c, agent.READ_CHARS))
        by_n[n] = compact_text("\n".join(pieces))

    cited_sents = 0
    valid_refs = 0
    total_refs = 0
    supported_sents = 0

    for _, body in sections:
        for sent in re.split(r"[。！？\n]+", body or ""):
            sent = sent.strip()
            if not sent:
                continue
            nums = [int(m) for m in _CITE_RE.findall(sent)]
            if not nums:
                continue
            cited_sents += 1
            clean_sent = compact_text(_CITE_RE.sub("", sent))
            sent_supported = False
            for n in nums:
                total_refs += 1
                ev_text = by_n.get(n)
                if ev_text is not None:
                    valid_refs += 1
                    if ev_text and clean_sent:
                        s_grams = {clean_sent[i:i + 2] for i in range(max(0, len(clean_sent) - 1))}
                        e_grams = {ev_text[i:i + 2] for i in range(max(0, len(ev_text) - 1))}
                        if s_grams and (len(s_grams & e_grams) / len(s_grams)) >= 0.15:
                            sent_supported = True
            if sent_supported:
                supported_sents += 1

    return {
        "cited_sentences": cited_sents,
        "total_refs": total_refs,
        "citation_validity": (valid_refs / total_refs) if total_refs else 1.0,
        "citation_support": (supported_sents / cited_sents) if cited_sents else None,
    }


def _select_questions(rows: list[dict], corpus_stems: set[str], *,
                      per_category: int, unanswerable_n: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    by_cat: dict[str, list[dict]] = defaultdict(list)
    outside: list[dict] = []
    for row in rows:
        stem = Path(row.get("filename") or "").stem
        cat = row.get("doc_type") or infer_category(row.get("filename") or "")
        if stem in corpus_stems:
            by_cat[cat].append({**row, "doc_type": cat, "unanswerable": False})
        else:
            outside.append({**row, "doc_type": cat, "unanswerable": True})

    selected: list[dict] = []
    for cat in sorted(by_cat):
        pool = list(by_cat[cat])
        rng.shuffle(pool)
        # 尽量从不同文档分散选题，避免多题扎堆同一份文件
        picked: list[dict] = []
        seen_files: set[str] = set()
        for q in pool:
            if len(picked) >= per_category:
                break
            if q["filename"] not in seen_files:
                picked.append(q)
                seen_files.add(q["filename"])
        for q in pool:
            if len(picked) >= per_category:
                break
            if q not in picked:
                picked.append(q)
        selected.extend(picked)

    if unanswerable_n > 0 and outside:
        rng.shuffle(outside)
        # 挑选问题足够具体、不至于被语料库其他文档碰巧回答的无答案题
        specific_outside = [q for q in outside if len(q.get("question") or "") >= 18]
        selected.extend((specific_outside or outside)[:unanswerable_n])
    return selected


def _connect_isolated_pg(schema_name: str):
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


def _configure_model(conn, args) -> None:
    if args.mode == "model":
        api_key = args.api_key or os.environ.get("SHIYUAN_EVAL_API_KEY") or os.environ.get("ARK_API_KEY") or ""
        if args.model:
            model_settings.update_settings(conn, {
                "provider": "openai",
                "base_url": args.base_url or "https://api.openai.com/v1",
                "model": args.model,
                "api_key": api_key,
                "allow_cloud": True,
            })
    else:
        model_settings.update_settings(conn, {"provider": "extractive", "allow_cloud": False})


def run_arm(arm_name: str, docs_map: dict[str, Path], questions: list[dict], args) -> dict:
    schema_name = f"t_agent_qa_{arm_name}_{uuid.uuid4().hex[:8]}"
    conn = _connect_isolated_pg(schema_name)
    tmp_dir = tempfile.TemporaryDirectory(prefix=f"agent_qa_{arm_name}_")
    try:
        doc_root = Path(tmp_dir.name)
        for stem, src in sorted(docs_map.items()):
            raw_text = src.read_text(encoding="utf-8", errors="replace").replace("\x00", "")
            (doc_root / f"{stem}.md").write_text(raw_text, encoding="utf-8")

        source = store.add_source(conn, doc_root, label=f"AgentQA-{arm_name}")
        scanner.scan_source(conn, source["source_id"])
        indexer.index_pending(conn, source["source_id"], batch=len(docs_map) + 10, ignore_budget=True)
        _configure_model(conn, args)

        records: list[dict] = []
        for idx, qa in enumerate(questions, start=1):
            question = qa["question"]
            gold_answer = str(qa.get("answer") or "")
            unanswerable = bool(qa.get("unanswerable")) or (gold_answer == "")

            t0 = time.perf_counter()
            windows = []
            events = list(agent.run(
                conn,
                question,
                redact_cloud=bool(args.redact_cloud), audit_windows=windows,
            ))
            ms = (time.perf_counter() - t0) * 1000.0

            ans_ev = next((e for e in events if e.get("type") == "answer"), None)
            done_ev = next((e for e in events if e.get("type") == "done"), None)
            err_ev = next((e for e in events if e.get("type") == "error"), None)

            sections = (ans_ev or {}).get("answer") or []
            full_text = "\n".join(f"{t} {b}".strip() for t, b in sections)
            citations = (ans_ev or {}).get("citations") or []
            gaps = (ans_ev or {}).get("gaps") or []
            conflicts = (ans_ev or {}).get("conflicts") or []
            cite_stats = _citation_faithfulness(conn, sections, citations)

            target_stem = Path(qa.get("filename") or "").stem
            cited_stems = {Path(c.get("name") or "").stem for c in citations}
            ev_stems = {Path(e.get("name") or "").stem for e in ((ans_ev or {}).get("evidence") or [])}

            if unanswerable:
                abstained = bool(sections and not err_ev and _ABSTAIN_RE.search(sections[0][1]))
                strict_ok = abstained
                relaxed_ok = abstained
            else:
                abstained = False
                strict_ok, relaxed_ok = score_answer(full_text, gold_answer, question)

            leaked_placeholder = bool(_PLACEHOLDER_LEAK_RE.search(full_text))
            usage = (done_ev or {}).get("usage") or {}
            rec = {
                "filename": qa.get("filename"),
                "doc_type": qa.get("doc_type") or "",
                "question_category": qa.get("question_category") or "",
                "question": question,
                "gold_answer": gold_answer,
                "pred_answer": full_text,
                "read_windows": windows,
                "citations": citations,
                "evidence": (ans_ev or {}).get("evidence", []),
                "verification_warnings": (ans_ev or {}).get("verification_warnings", []),
                "unanswerable": unanswerable,
                "mode": (ans_ev or {}).get("mode") or "error",
                "note": (ans_ev or {}).get("note"),
                "error": (err_ev or {}).get("message"),
                "strict_ok": strict_ok,
                "relaxed_ok": relaxed_ok,
                "abstained": abstained,
                "target_in_evidence": (target_stem in ev_stems) if not unanswerable else None,
                "target_cited": (target_stem in cited_stems) if not unanswerable else None,
                "char_f1": round(_char_f1(full_text, gold_answer), 4) if (gold_answer and not unanswerable) else None,
                "citation_validity": round(cite_stats["citation_validity"], 4),
                "citation_support": (
                    round(cite_stats["citation_support"], 4)
                    if cite_stats["citation_support"] is not None else None
                ),
                "leaked_placeholder": leaked_placeholder,
                "redacted": bool((ans_ev or {}).get("redacted")),
                "conflicts_found": len(conflicts),
                "gaps_count": len(gaps),
                "model_calls": usage.get("model_calls", 0),
                "steps": usage.get("steps", 0),
                "evidence_chars": usage.get("chars", 0),
                "ms": round(ms, 1),
            }
            records.append(rec)
            tag = "UNANS" if unanswerable else rec["doc_type"]
            print(
                f"[{arm_name} {idx:02d}/{len(questions)}] {tag:20s} mode={rec['mode']:8s} "
                f"strict={str(rec['strict_ok']):5s} relax={str(rec['relaxed_ok']):5s} "
                f"ev_hit={str(rec['target_in_evidence']):5s} cite={rec['citation_validity']:.2f} "
                f"calls={rec['model_calls']} {rec['ms']:.0f}ms",
                flush=True,
            )

        ans_recs = [r for r in records if not r["unanswerable"]]
        unans_recs = [r for r in records if r["unanswerable"]]
        lat_sorted = sorted(r["ms"] for r in records)
        supports = [r["citation_support"] for r in records if r["citation_support"] is not None]
        f1s = [r["char_f1"] for r in ans_recs if r["char_f1"] is not None]

        by_cat: dict[str, list[dict]] = defaultdict(list)
        for r in ans_recs:
            by_cat[r["doc_type"]].append(r)

        def cat_agg(rs: list[dict]) -> dict:
            n = len(rs)
            return {
                "n": n,
                "strict_acc": sum(1 for r in rs if r["strict_ok"]) / n if n else 0.0,
                "relaxed_acc": sum(1 for r in rs if r["relaxed_ok"]) / n if n else 0.0,
                "ev_hit": sum(1 for r in rs if r["target_in_evidence"]) / n if n else 0.0,
                "fallback_rate": sum(1 for r in rs if r["mode"] != "model") / n if n else 0.0,
            }

        return {
            "arm": arm_name,
            "docs": len(docs_map),
            "total": len(records),
            "answerable": len(ans_recs),
            "unanswerable": len(unans_recs),
            "strict_acc": sum(1 for r in ans_recs if r["strict_ok"]) / len(ans_recs) if ans_recs else None,
            "relaxed_acc": sum(1 for r in ans_recs if r["relaxed_ok"]) / len(ans_recs) if ans_recs else None,
            "avg_char_f1": (sum(f1s) / len(f1s)) if f1s else None,
            "target_in_evidence_rate": (
                sum(1 for r in ans_recs if r["target_in_evidence"]) / len(ans_recs)
                if ans_recs else None
            ),
            "target_cited_rate": (
                sum(1 for r in ans_recs if r["target_cited"]) / len(ans_recs)
                if ans_recs else None
            ),
            "abstention_acc": (
                sum(1 for r in unans_recs if r["abstained"]) / len(unans_recs)
                if unans_recs else None
            ),
            "fallback_rate": sum(1 for r in records if r["mode"] != "model") / len(records),
            "citation_validity": sum(r["citation_validity"] for r in records) / len(records),
            "citation_support": (sum(supports) / len(supports)) if supports else None,
            "redaction_leak_rate": sum(1 for r in records if r["leaked_placeholder"]) / len(records),
            "avg_model_calls": sum(r["model_calls"] for r in records) / len(records),
            "avg_evidence_chars": sum(r["evidence_chars"] for r in records) / len(records),
            "p50_ms": round(statistics.median(lat_sorted), 1),
            "p95_ms": round(lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))], 1),
            "by_category": {c: cat_agg(rs) for c, rs in sorted(by_cat.items())},
            "records": records,
        }
    finally:
        tmp_dir.cleanup()
        _drop_isolated_pg(conn, schema_name)


def run_redaction_probe(args) -> dict:
    """专项评测 v0.8.1 云端脱敏 → 模型推理 → 本地还原保真度（3 份含 PII 合成文档）。"""
    schema_name = f"t_agent_redact_{uuid.uuid4().hex[:8]}"
    conn = _connect_isolated_pg(schema_name)
    tmp_dir = tempfile.TemporaryDirectory(prefix="agent_redact_")
    try:
        root = Path(tmp_dir.name)
        cases = [
            (
                "项目联系人.md",
                "实验项目「极光计划」负责人为陈志远，联系电话 13912345678，工作邮箱 zhiyuan.chen@example.org，实测系统延迟为 32ms。\n",
                "极光计划的负责人姓名、联系电话和实测延迟分别是多少？",
                ["陈志远", "13912345678", "32ms"],
            ),
            (
                "供应商合同.md",
                "采购合同由经办人林晓梅签署，联系手机 18687654321，邮箱 xiaomei.lin@corp.cn，年度维保费用为 18.5 万元。\n",
                "采购合同的经办人、联系手机和年度维保费用是多少？",
                ["林晓梅", "18687654321", "18.5"],
            ),
            (
                "样本复核记录.md",
                "样本复核由周明华完成，联系方式 13500112233，邮箱 minghua.zhou@lab.edu.cn，复核通过率为 96.4%。\n",
                "样本复核负责人、联系方式和通过率分别是多少？",
                ["周明华", "13500112233", "96.4%"],
            ),
        ]
        for fname, content, _, _ in cases:
            (root / fname).write_text(content, encoding="utf-8")

        source = store.add_source(conn, root, label="RedactionProbe")
        scanner.scan_source(conn, source["source_id"])
        indexer.index_pending(conn, source["source_id"], batch=10, ignore_budget=True)
        _configure_model(conn, args)

        results = []
        for fname, _, question, expected in cases:
            t0 = time.perf_counter()
            events = list(agent.run(conn, question, redact_cloud=True))
            ms = (time.perf_counter() - t0) * 1000.0
            ans_ev = next((e for e in events if e.get("type") == "answer"), None)
            sections = (ans_ev or {}).get("answer") or []
            full_text = "\n".join(f"{t} {b}".strip() for t, b in sections)
            restored = all(tok in full_text for tok in expected)
            leaked = bool(_PLACEHOLDER_LEAK_RE.search(full_text))
            results.append({
                "file": fname,
                "redacted_flag": bool((ans_ev or {}).get("redacted")),
                "restored_ok": restored,
                "leaked_placeholder": leaked,
                "answer_preview": full_text[:240],
                "ms": round(ms, 1),
            })
            print(
                f"[REDACT] {fname:14s} redacted={results[-1]['redacted_flag']} "
                f"restored={restored} leaked={leaked} {ms:.0f}ms",
                flush=True,
            )
        n = len(results)
        return {
            "total": n,
            "redacted_triggered_rate": sum(1 for r in results if r["redacted_flag"]) / n,
            "restored_accuracy": sum(1 for r in results if r["restored_ok"]) / n,
            "placeholder_leak_rate": sum(1 for r in results if r["leaked_placeholder"]) / n,
            "cases": results,
        }
    finally:
        tmp_dir.cleanup()
        _drop_isolated_pg(conn, schema_name)


def _pct(v: float | None) -> str:
    return f"{v * 100:.1f}%" if v is not None else "—"


def build_report(arm_a: dict, arm_b: dict | None, redaction: dict | None, model_name: str, seed: int) -> str:
    lines = [
        "# SourceLoom 第 3 层：智能问答（`agent.py`）端到端基线评测报告",
        "",
        f"- 日期：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 模型：`{model_name}`（种子 `seed={seed}`）",
        f"- 题量：**{arm_a['total']} 题**（可答题 {arm_a['answerable']} 题，覆盖 {len(arm_a['by_category'])} 类 InduOCRBench 文档 + 无答案拒答题 {arm_a['unanswerable']} 题）",
        "",
    ]

    if arm_b is not None:
        lines += [
            "## 一、双臂总览（Arm A 官方 GT Markdown vs Arm B SourceLoom 实际提取）",
            "",
            "| 指标 | Arm A（官方 GT） | Arm B（拾源实际提取） | 提取导致的问答衰减（B − A） |",
            "| --- | ---: | ---: | ---: |",
            f"| **答案严格命中率（Strict）** | **{_pct(arm_a['strict_acc'])}** | **{_pct(arm_b['strict_acc'])}** | {(arm_b['strict_acc'] - arm_a['strict_acc']) * 100:+.1f} pts |",
            f"| **自动词面通过率（Relaxed，待复核）** | **{_pct(arm_a['relaxed_acc'])}** | **{_pct(arm_b['relaxed_acc'])}** | {(arm_b['relaxed_acc'] - arm_a['relaxed_acc']) * 100:+.1f} pts |",
            f"| 目标文档进入选读证据率 | {_pct(arm_a['target_in_evidence_rate'])} | {_pct(arm_b['target_in_evidence_rate'])} | {(arm_b['target_in_evidence_rate'] - arm_a['target_in_evidence_rate']) * 100:+.1f} pts |",
            f"| 目标文档被正式引用率 | {_pct(arm_a['target_cited_rate'])} | {_pct(arm_b['target_cited_rate'])} | {(arm_b['target_cited_rate'] - arm_a['target_cited_rate']) * 100:+.1f} pts |",
            f"| **无答案拒答准确率（Abstention）** | **{_pct(arm_a['abstention_acc'])}** | **{_pct(arm_b['abstention_acc'])}** | {((arm_b['abstention_acc'] or 0) - (arm_a['abstention_acc'] or 0)) * 100:+.1f} pts |",
            f"| 引用编号合法率（无越界） | {_pct(arm_a['citation_validity'])} | {_pct(arm_b['citation_validity'])} | {(arm_b['citation_validity'] - arm_a['citation_validity']) * 100:+.1f} pts |",
            f"| 引文窗口词面重叠通过率 | {_pct(arm_a['citation_support'])} | {_pct(arm_b['citation_support'])} | {((arm_b['citation_support'] or 0) - (arm_a['citation_support'] or 0)) * 100:+.1f} pts |",
            f"| 模型异常退化为 fallback 率 | {_pct(arm_a['fallback_rate'])} | {_pct(arm_b['fallback_rate'])} | {(arm_b['fallback_rate'] - arm_a['fallback_rate']) * 100:+.1f} pts |",
            f"| 平均模型调用 / 证据字符 | {arm_a['avg_model_calls']:.2f} 次 / {arm_a['avg_evidence_chars']:.0f} 字 | {arm_b['avg_model_calls']:.2f} 次 / {arm_b['avg_evidence_chars']:.0f} 字 | — |",
            f"| 端到端耗时 P50 / P95 | {arm_a['p50_ms']:.0f} / {arm_a['p95_ms']:.0f} ms | {arm_b['p50_ms']:.0f} / {arm_b['p95_ms']:.0f} ms | — |",
            "",
            "## 二、分文档类型问答准确率对比",
            "",
            "| 文档类型 | 题数 | GT 选读命中 | 提取选读命中 | GT Strict | 提取 Strict | GT Relaxed | 提取 Relaxed | 衰减（Relaxed） |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for cat in sorted(arm_a["by_category"]):
            ca = arm_a["by_category"][cat]
            cb = arm_b["by_category"].get(cat)
            if not cb:
                continue
            gap = (cb["relaxed_acc"] - ca["relaxed_acc"]) * 100
            lines.append(
                f"| `{cat}` | {ca['n']} | {_pct(ca['ev_hit'])} | {_pct(cb['ev_hit'])} | "
                f"{_pct(ca['strict_acc'])} | {_pct(cb['strict_acc'])} | "
                f"{_pct(ca['relaxed_acc'])} | {_pct(cb['relaxed_acc'])} | {gap:+.1f} pts |"
            )
    else:
        lines += [
            "## 一、单臂总览",
            "",
            "| 指标 | 数值 |",
            "| --- | ---: |",
            f"| 答案严格命中率（Strict） | {_pct(arm_a['strict_acc'])} |",
            f"| 自动词面通过率（Relaxed，待复核） | {_pct(arm_a['relaxed_acc'])} |",
            f"| 目标文档进入选读证据率 | {_pct(arm_a['target_in_evidence_rate'])} |",
            f"| 无答案拒答准确率（Abstention） | {_pct(arm_a['abstention_acc'])} |",
            f"| 引用编号合法率 / 引文词面重叠通过率 | {_pct(arm_a['citation_validity'])} / {_pct(arm_a['citation_support'])} |",
            f"| 模型异常退化率 | {_pct(arm_a['fallback_rate'])} |",
            f"| 平均调用 / P50 / P95 | {arm_a['avg_model_calls']:.2f} 次 / {arm_a['p50_ms']:.0f} ms / {arm_a['p95_ms']:.0f} ms |",
            "",
        ]

    if redaction is not None:
        lines += [
            "",
            "## 三、v0.8.1 云端自动脱敏 → 模型推理 → 本地还原专项",
            "",
            f"- 测试用例：{redaction['total']} 题（含真实格式姓名、手机号、邮箱与业务数值）",
            f"- 脱敏触发率：**{_pct(redaction['redacted_triggered_rate'])}**",
            f"- 回答返回后本地精准还原率：**{_pct(redaction['restored_accuracy'])}**",
            f"- 占位符（`【姓名1】` 等）残留率：**{_pct(redaction['placeholder_leak_rate'])}**",
            "",
        ]

    target_arm = arm_b if arm_b is not None else arm_a
    fails = [r for r in target_arm["records"] if not r["relaxed_ok"]]
    if fails:
        lines += [
            f"## 四、典型失败案例抽样（{target_arm['arm']} 共 {len(fails)} 题未通过）",
            "",
            "| 类型 | 选读命中 | 模式 | 标准答案 | 模型回答摘要 |",
            "| --- | :---: | :---: | --- | --- |",
        ]
        for f in fails[:12]:
            tag = "无答案" if f["unanswerable"] else f["doc_type"]
            g = (f["gold_answer"] or "（应拒答）").replace("\n", " ").replace("|", "/")[:48]
            p = (f["pred_answer"] or f["error"] or "").replace("\n", " ").replace("|", "/")[:90]
            lines.append(f"| `{tag}` | {f['target_in_evidence']} | `{f['mode']}` | {g} | {p} |")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="SourceLoom 智能问答（agent.py）第 3 层端到端评测")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--docs-dir", type=Path, required=True, help="主语料目录（如官方 GT md 目录）")
    parser.add_argument("--compare-docs-dir", type=Path, default=None, help="对照语料目录（如拾源实际提取目录 preds_v0_8_2）")
    parser.add_argument("--mode", choices=["model", "fallback"], default="model")
    parser.add_argument("--base-url", type=str, default="")
    parser.add_argument("--model", type=str, default="")
    parser.add_argument("--api-key", type=str, default="")
    parser.add_argument("--per-category", type=int, default=3, help="每类文档抽样题数（0 则按 --limit 顺序取）")
    parser.add_argument("--unanswerable", type=int, default=6, help="无答案拒答题数")
    parser.add_argument("--limit", type=int, default=30, help="仅当 --per-category=0 时生效")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--redact-cloud", action="store_true")
    parser.add_argument("--test-redaction", action="store_true", help="附加运行 3 题云端脱敏-还原保真专项")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--report-out", type=Path, default=None)
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in args.dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    gt_files = {p.stem: p for p in args.docs_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".md", ".txt"}}
    if args.compare_docs_dir:
        ext_files = {p.stem: p for p in args.compare_docs_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".md", ".txt"}}
        shared_stems = set(gt_files) & set(ext_files)
        gt_corpus = {s: gt_files[s] for s in shared_stems}
        ext_corpus = {s: ext_files[s] for s in shared_stems}
    else:
        shared_stems = set(gt_files)
        gt_corpus = gt_files
        ext_corpus = None

    if args.per_category > 0:
        questions = _select_questions(
            rows, shared_stems,
            per_category=args.per_category,
            unanswerable_n=args.unanswerable,
            seed=args.seed,
        )
    else:
        questions = [
            {**r, "unanswerable": False}
            for r in rows
            if Path(r.get("filename") or "").stem in shared_stems
        ][:args.limit]

    if not questions:
        print("没有找到与语料匹配的评测题。", file=sys.stderr)
        return 1

    print(f"Corpus docs={len(shared_stems)}, Questions={len(questions)} "
          f"(answerable={sum(1 for q in questions if not q['unanswerable'])}, "
          f"unanswerable={sum(1 for q in questions if q['unanswerable'])})", flush=True)

    arm_a = run_arm("gt", gt_corpus, questions, args)
    arm_b = run_arm("ext", ext_corpus, questions, args) if ext_corpus is not None else None
    redaction = run_redaction_probe(args) if (args.test_redaction and args.mode == "model") else None

    model_label = args.model or "(active settings)"
    report = build_report(arm_a, arm_b, redaction, model_label, args.seed)
    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": args.mode,
        "model": model_label,
        "seed": args.seed,
        "arm_gt": arm_a,
        "arm_extracted": arm_b,
        "redaction_probe": redaction,
    }
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(report, encoding="utf-8")
    print("\n" + report, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
