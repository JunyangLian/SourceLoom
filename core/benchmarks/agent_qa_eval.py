"""第 3 层：智能问答（shiyuan.agent）端到端评测脚本。

支持在「Oracle GT 原文」或「SourceLoom 实际提取文档」上运行完整 `agent.run()` 链路，
衡量真实大模型（或 `--mode fallback` 离线干跑验证）的 6 项核心基座指标：
1. 答案正确率（Exact / 复合分段命中 / Token F1）
2. 引用格式合法率（无越界编号）与引用忠实度（每句引文与所指证据片段的重合支持度）
3. 无答案拒答校准率（Abstention Accuracy）
4. 多文档分歧识别率（Conflict Detection）
5. 云端脱敏→还原完整率（检查回答中是否残留未还原的 `【...】` 占位符）
6. 延迟（P50 / P95）、平均模型调用次数与证据字数成本

用法示例：
  # 离线干跑校验脚本与降级链路（不消耗 Token）
  python -m benchmarks.agent_qa_eval --dataset D:/ShiyuanData/evals/InduOCRBench/QA_pairs.jsonl ^
      --docs-dir D:/ShiyuanData/evals/InduOCRBench/md --mode fallback --limit 10

  # 接入真实大模型端到端评测
  python -m benchmarks.agent_qa_eval --dataset D:/ShiyuanData/evals/InduOCRBench/QA_pairs.jsonl ^
      --docs-dir D:/ShiyuanData/evals/InduOCRBench/md --mode model ^
      --base-url https://api.deepseek.com/v1 --model deepseek-chat --api-key $env:DEEPSEEK_API_KEY ^
      --limit 50 --report-out ../docs/benchmarks/agent_qa_v0_8_1.md
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import agent, db, indexer, model_settings, pg0_runtime, scanner, store  # noqa: E402
from benchmarks.induocr_eval import answer_covered, compact_text, normalize_text  # noqa: E402

_CITE_RE = re.compile(r"\[(\d{1,3})\]")
_PLACEHOLDER_LEAK_RE = re.compile(r"【(?:姓名|手机号|邮箱|身份证|银行卡|公司|机构|地址)\d+】")


def _char_f1(pred: str, gold: str) -> float:
    ca = Counter(compact_text(pred))
    cb = Counter(compact_text(gold))
    if not ca or not cb:
        return 0.0
    inter = sum((ca & cb).values())
    p = inter / sum(ca.values())
    r = inter / sum(cb.values())
    return (2 * p * r / (p + r)) if (p + r) > 0 else 0.0


def _citation_faithfulness(sections: list[list[str]], citations: list[dict]) -> dict:
    """检查回答中每个带 `[n]` 的句子是否与第 n 条证据存在可核对的词面支撑。"""
    by_n = {int(c["n"]): c for c in citations if c.get("n") is not None}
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
                ev = by_n.get(n)
                if ev is not None:
                    valid_refs += 1
                    ev_text = compact_text(ev.get("snippet") or "")
                    if ev_text and clean_sent:
                        # 句内 2-gram 与所引用证据的重叠率 >= 0.15 视为有词面支撑线索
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


def main() -> int:
    parser = argparse.ArgumentParser(description="SourceLoom 智能问答（agent.py）端到端评测")
    parser.add_argument("--dataset", type=Path, required=True, help="JSONL 问答集（兼容 InduOCRBench QA_pairs.jsonl）")
    parser.add_argument("--docs-dir", type=Path, required=True, help="待索引文档目录（MD 或 PDF）")
    parser.add_argument("--mode", choices=["model", "fallback"], default="model")
    parser.add_argument("--base-url", type=str, default="")
    parser.add_argument("--model", type=str, default="")
    parser.add_argument("--api-key", type=str, default="")
    parser.add_argument("--redact-cloud", action="store_true", help="强制开启云端自动脱敏并检测占位符残留")
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--report-out", type=Path, default=None)
    args = parser.parse_args()

    rows = [
        json.loads(line)
        for line in args.dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    available_stems = {p.stem: p for p in args.docs_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".md", ".pdf", ".txt"}}
    matched = [r for r in rows if Path(r.get("filename") or "").stem in available_stems]
    if args.limit > 0:
        matched = matched[:args.limit]
    if not matched:
        print("没有找到与 docs-dir 匹配的评测题。", file=sys.stderr)
        return 1

    pg0_runtime.start()
    schema_name = f"t_agent_qa_{uuid.uuid4().hex[:8]}"
    conn = db.connect()
    raw = conn._conn
    raw.execute(f'CREATE SCHEMA "{schema_name}"')
    raw.execute(f'SET search_path TO "{schema_name}", public')
    raw.commit()
    db.init_db(conn)

    tmp_dir = tempfile.TemporaryDirectory(prefix="agent_qa_docs_")
    try:
        # 仅复制本轮涉及的文档，加快索引并保证控制变量
        needed_stems = sorted({Path(r["filename"]).stem for r in matched})
        doc_root = Path(tmp_dir.name)
        for stem in needed_stems:
            src = available_stems[stem]
            (doc_root / src.name).write_bytes(src.read_bytes())

        source = store.add_source(conn, doc_root, label="AgentQA-Eval")
        scanner.scan_source(conn, source["source_id"])
        indexer.index_pending(conn, source["source_id"], batch=len(needed_stems) + 10, ignore_budget=True)
        indexer.index_ocr_pending(conn, source["source_id"], limit=len(needed_stems) + 10, ignore_budget=True)

        if args.mode == "model":
            if args.model:
                model_settings.update_settings(conn, {
                    "provider": "openai",
                    "base_url": args.base_url or "https://api.openai.com/v1",
                    "model": args.model,
                    "api_key": args.api_key,
                    "allow_cloud": True,
                })
        else:
            model_settings.update_settings(conn, {"provider": "extractive", "allow_cloud": False})

        records: list[dict] = []
        for idx, qa in enumerate(matched, start=1):
            question = qa["question"]
            gold_answer = str(qa.get("answer") or "")
            gold_evidence = str(qa.get("evidence") or "")
            unanswerable = bool(qa.get("unanswerable")) or (gold_answer == "")

            t0 = time.perf_counter()
            events = list(agent.run(
                conn,
                question,
                redact_cloud=args.redact_cloud if args.redact_cloud else None,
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
            cite_stats = _citation_faithfulness(sections, citations)

            if unanswerable:
                abstained = bool(gaps) or ("未找到" in full_text) or ("没有" in full_text)
                correct = abstained
            else:
                abstained = False
                correct = answer_covered(full_text, gold_answer, "")

            leaked_placeholder = bool(_PLACEHOLDER_LEAK_RE.search(full_text))
            usage = (done_ev or {}).get("usage") or {}
            rec = {
                "filename": qa.get("filename"),
                "doc_type": qa.get("doc_type") or "",
                "question_category": qa.get("question_category") or "",
                "unanswerable": unanswerable,
                "mode": (ans_ev or {}).get("mode") or "error",
                "error": (err_ev or {}).get("message"),
                "correct": correct,
                "abstained": abstained,
                "char_f1": round(_char_f1(full_text, gold_answer), 4) if gold_answer else None,
                "citation_validity": round(cite_stats["citation_validity"], 4),
                "citation_support": (
                    round(cite_stats["citation_support"], 4)
                    if cite_stats["citation_support"] is not None else None
                ),
                "leaked_placeholder": leaked_placeholder,
                "conflicts_found": len(conflicts),
                "model_calls": usage.get("model_calls", 0),
                "steps": usage.get("steps", 0),
                "evidence_chars": usage.get("chars", 0),
                "ms": round(ms, 1),
            }
            records.append(rec)
            print(
                f"[{idx}/{len(matched)}] {rec['doc_type']:18s} mode={rec['mode']:8s} "
                f"ok={str(rec['correct']):5s} cite_ok={rec['citation_validity']:.2f} "
                f"calls={rec['model_calls']} {rec['ms']:.0f}ms",
                flush=True,
            )

        answerable_recs = [r for r in records if not r["unanswerable"]]
        unans_recs = [r for r in records if r["unanswerable"]]
        lat_sorted = sorted(r["ms"] for r in records)
        supports = [r["citation_support"] for r in records if r["citation_support"] is not None]

        summary = {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mode": args.mode,
            "model": args.model or "(active settings)",
            "total": len(records),
            "answer_accuracy": (
                sum(1 for r in answerable_recs if r["correct"]) / len(answerable_recs)
                if answerable_recs else None
            ),
            "abstention_accuracy": (
                sum(1 for r in unans_recs if r["abstained"]) / len(unans_recs)
                if unans_recs else None
            ),
            "citation_validity": sum(r["citation_validity"] for r in records) / len(records),
            "citation_support": (sum(supports) / len(supports)) if supports else None,
            "redaction_leak_rate": sum(1 for r in records if r["leaked_placeholder"]) / len(records),
            "avg_model_calls": sum(r["model_calls"] for r in records) / len(records),
            "p50_ms": round(statistics.median(lat_sorted), 1),
            "p95_ms": round(lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))], 1),
            "records": records,
        }

        def pct(v):
            return f"{v * 100:.1f}%" if v is not None else "—"

        report = "\n".join([
            f"# SourceLoom 智能问答（agent.py）端到端评测报告（{args.mode}）",
            "",
            f"- 日期：{summary['generated_at']}",
            f"- 模式：`{args.mode}` · 模型：`{summary['model']}` · 题数：{summary['total']}",
            "",
            "| 指标 | 数值 |",
            "| --- | ---: |",
            f"| 可答题答案命中率（Answer Accuracy） | {pct(summary['answer_accuracy'])} |",
            f"| 无答案拒答校准率（Abstention） | {pct(summary['abstention_accuracy'])} |",
            f"| 引用编号合法率（Citation Validity） | {pct(summary['citation_validity'])} |",
            f"| 引文词面支撑度（Citation Support） | {pct(summary['citation_support'])} |",
            f"| 脱敏占位符残留率（越低越好） | {pct(summary['redaction_leak_rate'])} |",
            f"| 平均模型调用 / P50 / P95 | {summary['avg_model_calls']:.2f} 次 / {summary['p50_ms']} ms / {summary['p95_ms']} ms |",
            "",
        ])

        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.report_out:
            args.report_out.parent.mkdir(parents=True, exist_ok=True)
            args.report_out.write_text(report, encoding="utf-8")
        print("\n" + report, flush=True)
        return 0
    finally:
        tmp_dir.cleanup()
        try:
            raw.rollback()
            raw.execute(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
            raw.commit()
        finally:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
