"""用外部 LLM 从待标注队列生成真实评测集（DeepSeek Flash 等）。

输入：`real_world_queue.jsonl`（预填 gold_assets / gold_evidence，query 为空）。
输出：`real_world_set.jsonl`（100 可答 + 20 无答案），每条带：
- `query` / `expected_answer` / `required_facts`
- 原样保留的 `gold_assets` 与 `gold_evidence`
- `annotation_status="llm_verified"`、`annotator=<model>`

约束：
- 可答题的答案必须能在原文引文中找到，否则重试；
- 无答案题必须包含在语料中完全查不到的独特词，逐词用 SQLite 校验；
- 任何 API 失败或校验失败都记录并跳过，不编造结果。

用法（SiliconFlow DeepSeek Flash）：
    cd core
    python -m benchmarks.generate_real_eval \
        --queue D:/ShiyuanData/evals/real_world_queue.jsonl \
        --out D:/ShiyuanData/evals/real_world_set.jsonl \
        --base-url https://api.siliconflow.cn/v1 \
        --model deepseek-ai/DeepSeek-V4.1-Flash

本地模型联调（只验证流程，不作为正式数据）：
    python -m benchmarks.generate_real_eval --provider ollama \
        --model qwen2.5-coder:1.5b-local --limit 2
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import config  # noqa: E402

ANSWER_PROMPT = """你是知识库评测集标注员。下面是一条真实文档的原文片段与定位信息。
请只根据这段原文，写一个用户可能提出的中文问题，并给出能从原文直接核对的答案。

要求：
1. 问题必须自然、具体，答案只能来自这段原文；
2. expected_answer 只写答案本身（数值/名称/短语），不要解释；
3. required_facts 列出答案中必须出现的 1-3 个关键值（与 expected_answer 一致）；
4. 不要引入原文没有的信息，不要假设文档标题；
5. 只输出一个 JSON 对象，不要 Markdown 代码块。

文档：{path}
位置：{location}
原文片段：
{quote}

输出格式：
{{"query": "...", "expected_answer": "...", "required_facts": ["..."], "question_type": "{question_type}"}}
"""

NO_ANSWER_PROMPT = """你是知识库评测集标注员。请生成一个中文事实性问题，
要求它的答案不可能出现在给定的本地语料中。

要求：
1. 主题与下面列出的语料领域无关（天文、海洋生物、外国历史、虚构编号等）；
2. 问题里包含一个独一无二的专有名词或编号（unique_terms），
   这个字符串必须足够生僻，确保语料中完全不出现；
3. 问题要像真实用户会问的问题，不要出现“根据语料”等字样；
4. 只输出一个 JSON 对象，不要 Markdown 代码块。

语料中的部分文件名（仅用于避开这些领域）：
{domains}

输出格式：
{{"query": "...", "unique_terms": ["..."], "question_type": "no_answer"}}
"""


def _normalize(value: str) -> str:
    text = (value or "").lower()
    text = re.sub(r"[\s,，。；;：:％%°()（）\[\]【】]", "", text)
    return text


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON")
    return json.loads(text[start:end + 1])


def _chat(base_url: str, api_key: str, model: str, prompt: str,
          timeout: int = 180) -> str:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        # 推理模型的 reasoning_tokens 也计入上限；实测无答案题可达 1.4k。
        "max_tokens": 2400,
    }
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    return (data.get("choices") or [{}])[0].get("message", {}).get("content", "")


def _quote_of(item: dict) -> tuple[str, str]:
    evidence = (item.get("gold_evidence") or [{}])[0]
    quote = evidence.get("quote") or ""
    location = []
    if evidence.get("page") is not None:
        location.append(f"第 {evidence['page']} 页")
    if evidence.get("sheet"):
        location.append(f"工作表 {evidence['sheet']}")
    if evidence.get("char_start") is not None:
        location.append(f"字符 {evidence['char_start']}-{evidence.get('char_end')}")
    return quote[:1200], ("，".join(location) or "未标注")

def _answer_valid(payload: dict, quote: str) -> bool:
    answer = _normalize(payload.get("expected_answer") or "")
    if not answer:
        return False
    haystack = _normalize(quote)
    if answer in haystack:
        return True
    facts = [_normalize(value) for value in (payload.get("required_facts") or [])]
    return bool(facts) and all(fact and fact in haystack for fact in facts)


def _generate_answer(conn: sqlite3.Connection, item: dict, *, base_url: str,
                     api_key: str, model: str) -> dict:
    quote, location = _quote_of(item)
    if len(_normalize(quote)) < 20:
        raise ValueError("预填引文过短")
    path = (item.get("gold_assets") or [""])[0]
    prompt = ANSWER_PROMPT.format(
        path=path, location=location, quote=quote,
        question_type=item.get("question_type") or "fact_lookup")
    last = None
    for attempt in range(3):
        text = _chat(base_url, api_key, model, prompt)
        payload = _extract_json(text)
        query = str(payload.get("query") or "").strip()
        if len(query) < 4:
            last = "问题过短"
            prompt += "\n\n上一次问题过短，请重新生成。"
            continue
        if not _answer_valid(payload, quote):
            last = "答案不在引文中"
            prompt += ("\n\n上一次的答案无法在原文中直接找到，请只根据原文重新给出"
                       "能在原文中逐字核对的值。")
            continue
        return {
            "query": query,
            "expected_answer": str(payload.get("expected_answer") or "").strip(),
            "required_facts": [str(value).strip()
                               for value in (payload.get("required_facts") or [])
                               if str(value).strip()],
            "question_type": item.get("question_type") or "fact_lookup",
            "answerable": True,
            "expect": [Path(path).name for path in (item.get("gold_assets") or [])],
            "gold_assets": item.get("gold_assets") or [],
            "gold_evidence": item.get("gold_evidence") or [],
            "acceptable_evidence_alternatives":
                item.get("acceptable_evidence_alternatives") or [],
            "forbidden_sources": item.get("forbidden_sources") or [],
            "annotation_status": "llm_verified",
            "annotation_notes": f"由 {model} 根据预填引文生成并逐字校验；非人工核验。",
            "annotator": model,
        }
    raise ValueError(f"答案生成失败：{last}")


_DB_LOCK = threading.Lock()


def _term_hits(conn: sqlite3.Connection, term: str) -> int:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with _DB_LOCK:
        return conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE lower(text) LIKE lower(?) ESCAPE '\\'",
            (f"%{escaped}%",)).fetchone()[0]


def _generate_no_answer(conn: sqlite3.Connection, item: dict, *, base_url: str,
                        api_key: str, model: str, domains: str) -> dict:
    prompt = NO_ANSWER_PROMPT.format(domains=domains)
    last = None
    for attempt in range(3):
        text = _chat(base_url, api_key, model, prompt)
        payload = _extract_json(text)
        query = str(payload.get("query") or "").strip()
        terms = [str(value).strip() for value in (payload.get("unique_terms") or [])
                 if str(value).strip()]
        if len(query) < 6 or not terms:
            last = "问题或独特词为空"
            prompt += "\n\n上一次缺少 query 或 unique_terms，请补齐后重新输出。"
            continue
        hits = {term: _term_hits(conn, term) for term in terms}
        if any(hits.values()):
            last = f"独特词在语料中出现：{hits}"
            prompt += (f"\n\n这些词在语料中出现了：{hits}，请换一个语料中完全"
                       "不存在的专有名词或编号。")
            continue
        return {
            "query": query,
            "expected_answer": "",
            "required_facts": [],
            "question_type": "no_answer",
            "answerable": False,
            "expect": [],
            "gold_assets": [],
            "gold_evidence": [],
            "acceptable_evidence_alternatives": [],
            "forbidden_sources": [],
            "annotation_status": "llm_verified",
            "annotation_notes": f"由 {model} 生成；独特词 {terms} 已确认在语料中 0 命中。",
            "annotator": model,
            "unique_terms": terms,
        }
    raise ValueError(f"无答案题生成失败：{last}")


def _domains(conn: sqlite3.Connection, limit: int = 12) -> str:
    rows = conn.execute(
        "SELECT DISTINCT l.path FROM asset_locations l"
        " JOIN content_versions v ON v.asset_id = l.asset_id AND v.is_current = 1"
        " WHERE l.availability = 'AVAILABLE' ORDER BY l.path LIMIT ?", (limit,))
    return "\n".join(f"- {Path(row[0]).name}" for row in rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="用 LLM 生成真实评测集")
    parser.add_argument("--queue", default="D:/ShiyuanData/evals/real_world_queue.jsonl")
    parser.add_argument("--out", default="D:/ShiyuanData/evals/real_world_set.jsonl")
    parser.add_argument("--provider", choices=("openai", "ollama"), default="openai")
    parser.add_argument("--base-url", default="https://api.siliconflow.cn/v1")
    parser.add_argument("--model", default="deepseek-ai/DeepSeek-V4.1-Flash")
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--db", default=None)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--no-resume", action="store_true",
                        help="忽略已有输出，全部重新生成")
    args = parser.parse_args(argv)

    api_key = args.api_key or os.environ.get("DEEPSEEK_API_KEY") or \
        os.environ.get("SILICONFLOW_API_KEY") or ""
    base_url = args.base_url
    if args.provider == "ollama":
        base_url = "http://127.0.0.1:11434/v1"
        api_key = api_key or "ollama"
    if not api_key:
        print("缺少 API Key；设置 DEEPSEEK_API_KEY / SILICONFLOW_API_KEY 或传 --api-key",
              file=sys.stderr)
        return 2

    queue = [json.loads(line) for line in
             Path(args.queue).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.limit:
        queue = queue[:args.limit]
    existing: list[dict] = []
    out_path = Path(args.out)
    if out_path.exists() and not args.no_resume:
        existing = [json.loads(line) for line in
                    out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        done = {record.get("question_id") for record in existing}
        queue = [item for item in queue
                 if item.get("question_id") not in done]
        print(f"续跑：已有 {len(existing)} 条，待生成 {len(queue)} 条", flush=True)

    db_path = Path(args.db) if args.db else config.db_path()
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    domains = _domains(conn)
    records: list[dict] = []
    errors: list[dict] = []
    try:
        def run(item: dict) -> dict:
            if item.get("answerable", True):
                return _generate_answer(conn, item, base_url=base_url,
                                        api_key=api_key, model=args.model)
            return _generate_no_answer(conn, item, base_url=base_url,
                                       api_key=api_key, model=args.model,
                                       domains=domains)

        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = [(item, pool.submit(run, item)) for item in queue]
            for item, future in futures:
                try:
                    record = future.result()
                    record["question_id"] = item.get("question_id")
                    record["project_scope"] = item.get("project_scope")
                    records.append(record)
                    print(f"OK {record['question_id']} {record['query'][:36]}", flush=True)
                except Exception as exc:  # noqa: BLE001
                    errors.append({"question_id": item.get("question_id"),
                                   "error": f"{type(exc).__name__}: {exc}"})
                    print(f"ERR {item.get('question_id')} {exc}", flush=True)
    finally:
        conn.close()

    records = existing + records
    Path(args.out).write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8")
    summary = {
        "model": args.model,
        "requested": len(existing) + len(queue),
        "generated": len(records),
        "answerable": sum(1 for record in records if record["answerable"]),
        "no_answer": sum(1 for record in records if not record["answerable"]),
        "errors": len(errors),
        "out": args.out,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if errors:
        report = Path(args.out).with_suffix(".errors.json")
        report.write_text(json.dumps(errors, ensure_ascii=False, indent=2),
                          encoding="utf-8")
        print(f"失败明细：{report}")
    return 0 if records else 1


if __name__ == "__main__":
    raise SystemExit(main())
