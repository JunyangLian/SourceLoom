"""真实 Agent Benchmark（Task 22）：本地模型 + 真实工具调用。

使用本机 Ollama（默认 qwen2.5-coder:1.5b-local）通过 /api/chat 的工具调用接口，
对比：
- A0：只暴露原生文件检索（ripgrep 关键词并集）；
- A1：原生文件检索 + 读取文件开头；
- A4：只暴露 search_knowledge；
- A5：暴露 search_knowledge + collect_evidence + get_document_text。

记录最终答案、真实 prompt/eval Token、实际工具调用、总耗时与成功率。
没有 expected answer 的题只按“是否找到 gold 证据”判定，并在报告中单列。
A2（QMD）/A3（Zvec-Grep）是外部 CLI，仅验证可运行性，不在本脚本内运行。
"""


from __future__ import annotations

import argparse
import json
import re
import statistics
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import config, query  # noqa: E402
from shiyuan.mcp_server import MCPServer, ToolError  # noqa: E402

from benchmarks.agent_eval import (_native_search, _terms,  # noqa: E402
                                   _under_roots)
from benchmarks.retrieval_eval import load_dataset  # noqa: E402

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MAX_STEPS = 4
MAX_TOOL_CALLS = 4
TOOL_RESULT_CHARS = 6000
# 本地 1.5B 模型偶尔会连续调用工具；单题总时限用于避免一题拖垮整轮评测。
QUESTION_SECONDS = 75

SYSTEM_PROMPT = (
    "你是拾源本地知识库助手。第一步必须调用工具，禁止直接回答。"
    "调用工具时只输出一行 JSON，例如："
    "{\"name\":\"search_knowledge\",\"arguments\":{\"query\":\"用户问题\"}}。"
    "收到工具结果后再决定继续调用或给出最终答案。"
    "最终答案用中文，给文件名与页码/字符区间；没有证据时回答未找到。"
)
SYSTEM_PROMPT_NATIVE = (
    "你是本地文件助手。第一步必须使用 search_files 工具检索文件，禁止直接回答。"
    "调用工具时只输出一行 JSON，例如："
    "{\"name\":\"search_files\",\"arguments\":{\"query\":\"用户问题\"}}。"
    "收到工具结果后，可再用 read_file 读取文件，或给出最终答案。"
    "最终答案用中文，给文件名；没有证据时回答未找到。"
)

TOOL_SEARCH = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": "检索本地知识库，返回文件名、路径、片段与定位信息。",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}
TOOL_EVIDENCE = {
    "type": "function",
    "function": {
        "name": "collect_evidence",
        "description": "按预算收集证据：主证据、替代版本、主题与实体线索。",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}
TOOL_READ = {
    "type": "function",
    "function": {
        "name": "get_document_text",
        "description": "读取某个文件已解析的正文（可按页/工作表过滤）。",
        "parameters": {
            "type": "object",
            "properties": {"location_id": {"type": "string"}},
            "required": ["location_id"],
        },
    },
}
TOOL_SEARCH_FILES = {
    "type": "function",
    "function": {
        "name": "search_files",
        "description": "在授权目录里用关键词搜索文件，返回命中的文件路径与次数。",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}
TOOL_READ_FILE = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "读取某个文件的正文开头。",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
}


def _chat(model: str, messages: list[dict], tools: list[dict],
          timeout: int = 120) -> dict:
    payload = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "stream": False,
        # 本地小模型偶尔会进入复读；限制单次生成长度，避免单题无限等待。
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 256},
    }
    request = urllib.request.Request(
        OLLAMA_URL, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _call_tool(server: MCPServer, name: str, arguments: dict) -> dict:
    try:
        if name == "search_knowledge":
            return server._search(arguments)
        if name == "collect_evidence":
            return server._collect_evidence(arguments)
        if name == "get_document_text":
            return server._document_text(arguments)
    except ToolError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # 工具失败要让模型知道，而不是终止评测
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"error": f"未知工具：{name}"}


def _call_native(name: str, arguments: dict, roots: list[Path]) -> dict:
    if name == "search_files":
        terms = _terms(str(arguments.get("query") or ""))
        found = _native_search(terms, roots, top=5, budget_s=12.0)
        return {
            "query": arguments.get("query"),
            "files": [str(path) for path in found["paths"]],
            "matched": found["matched"],
            "timed_out": found["timeout"],
        }
    if name == "read_file":
        path = Path(str(arguments.get("path") or ""))
        if not path.is_file() or not _under_roots(path, roots):
            return {"error": "文件不存在或不在授权目录内"}
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                return {"path": str(path), "text": handle.read(4000)}
        except OSError as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}
    return {"error": f"未知工具：{name}"}


def _text_tool_call(content: str) -> dict | None:
    """部分本地模型不返回 tool_calls，而是把调用写成 JSON 文本。"""
    text = (content or "").strip()
    match = re.search(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, re.S)
    if match:
        text = match.group(1)
    if not text.startswith("{"):
        start = text.find("{")
        if start < 0:
            return None
        text = text[start:]
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    name = value.get("name") or (value.get("function") or {}).get("name")
    arguments = value.get("arguments") or (value.get("function") or {}).get("arguments") or {}
    if not isinstance(name, str) or not name:
        return None
    if not isinstance(arguments, dict):
        arguments = {}
    return {"function": {"name": name, "arguments": arguments}}


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def _answer_hit(final: str, expected: str) -> bool | None:
    expected = (expected or "").strip()
    if not expected:
        return None
    return _normalize(expected) in _normalize(final)


def _gold_in(text: str, expect: list[str]) -> bool:
    haystack = (text or "").replace("\\", "/")
    return any(token and token.replace("\\", "/") in haystack for token in expect)


def run_question(conn: sqlite3.Connection, item: dict, *, mode: str,
                 model: str, max_chars: int,
                 roots: list[Path] | None = None) -> dict:
    server = MCPServer(conn)
    if mode == "a0":
        tools = [TOOL_SEARCH_FILES]
        system_prompt = SYSTEM_PROMPT_NATIVE
    elif mode == "a1":
        tools = [TOOL_SEARCH_FILES, TOOL_READ_FILE]
        system_prompt = SYSTEM_PROMPT_NATIVE
    else:
        tools = [TOOL_SEARCH]
        system_prompt = SYSTEM_PROMPT
        if mode == "a5":
            tools += [TOOL_EVIDENCE, TOOL_READ]
    messages = [{"role": "system", "content": system_prompt},
                {"role": "user", "content": item["query"]}]
    prompt_tokens = completion_tokens = 0
    calls = 0
    evidence_text = ""
    final = ""
    error = None
    started = time.perf_counter()
    try:
        for _step in range(MAX_STEPS):
            if time.perf_counter() - started > QUESTION_SECONDS:
                final = "（超过单题时限，未给出最终回答）"
                break
            response = _chat(model, messages, tools)
            prompt_tokens += int(response.get("prompt_eval_count") or 0)
            completion_tokens += int(response.get("eval_count") or 0)
            message = response.get("message") or {}
            messages.append(message)
            native_calls = message.get("tool_calls") or []
            tool_calls = list(native_calls)
            if not tool_calls:
                parsed = _text_tool_call(message.get("content") or "")
                if parsed is not None:
                    tool_calls = [parsed]
                else:
                    final = (message.get("content") or "").strip()
                    break
            for call in tool_calls:
                if calls >= MAX_TOOL_CALLS:
                    break
                function = call.get("function") or {}
                name = function.get("name") or ""
                arguments = function.get("arguments") or {}
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except ValueError:
                        arguments = {}
                # 控制工具结果大小，避免超过本地模型上下文。
                if name == "search_knowledge":
                    arguments["limit"] = min(int(arguments.get("limit") or 5), 5)
                elif name == "collect_evidence":
                    arguments["limit"] = min(int(arguments.get("limit") or 6), 6)
                    arguments["max_chars"] = min(
                        int(arguments.get("max_chars") or 3000), 3000)
                elif name == "get_document_text":
                    arguments["max_chars"] = min(
                        int(arguments.get("max_chars") or 4000), 4000)
                if name in {"search_files", "read_file"}:
                    result = _call_native(name, arguments, roots or [])
                else:
                    result = _call_tool(server, name, arguments)
                payload = json.dumps(result, ensure_ascii=False)
                if len(payload) > TOOL_RESULT_CHARS:
                    payload = payload[:TOOL_RESULT_CHARS] + "…[已截断]"
                evidence_text += payload
                calls += 1
                if native_calls:
                    messages.append({"role": "tool", "content": payload,
                                     "tool_name": name})
                else:
                    # 文本式工具调用没有原生 tool_call id，改用 user 消息回传结果，
                    # 否则 Ollama 会以 400 拒绝孤立的 tool 消息。
                    messages.append({
                        "role": "user",
                        "content": (f"工具 {name} 的结果：\n{payload}\n"
                                    "请根据结果继续；信息足够时直接给出最终答案。"),
                    })
            if calls >= MAX_TOOL_CALLS:
                break
        if not final:
            final = "（达到工具调用上限，未给出最终回答）"
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        error = f"{type(exc).__name__}: {exc}"
        final = ""
    elapsed = time.perf_counter() - started
    expect = item.get("gold_assets") or item.get("expect") or []
    answer_hit = _answer_hit(final, item.get("answer") or item.get("expected_answer") or "")
    evidence_hit = _gold_in(evidence_text, expect)
    if error:
        passed = False
    elif answer_hit is not None:
        passed = bool(answer_hit)
    else:
        passed = evidence_hit
    return {
        "id": item.get("id") or item["query"],
        "query": item["query"],
        "mode": mode,
        "passed": passed,
        "answer_hit": answer_hit,
        "evidence_hit": evidence_hit,
        "tool_calls": calls,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "seconds": round(elapsed, 2),
        "final": final[:600],
        "error": error,
    }


def summarize(rows: list[dict], mode: str) -> dict:
    total = len(rows) or 1
    latencies = sorted(row["seconds"] for row in rows)

    def ratio(values) -> float:
        return round(sum(1 for value in values if value) / total, 4)

    return {
        "mode": mode,
        "questions": len(rows),
        "success": ratio(row["passed"] for row in rows),
        "answer_accuracy": ratio(row["answer_hit"] for row in rows
                                 if row["answer_hit"] is not None),
        "evidence_hit": ratio(row["evidence_hit"] for row in rows),
        "errors": sum(1 for row in rows if row["error"]),
        "avg_tool_calls": round(statistics.fmean(row["tool_calls"] for row in rows), 2),
        "avg_prompt_tokens": round(statistics.fmean(
            row["prompt_tokens"] for row in rows), 1),
        "avg_completion_tokens": round(statistics.fmean(
            row["completion_tokens"] for row in rows), 1),
        "total_prompt_tokens": sum(row["prompt_tokens"] for row in rows),
        "total_completion_tokens": sum(row["completion_tokens"] for row in rows),
        "p50_seconds": latencies[len(latencies) // 2] if latencies else 0,
        "p95_seconds": latencies[min(len(latencies) - 1,
                                     int(len(latencies) * 0.95))] if latencies else 0,
        "question_budget_seconds": QUESTION_SECONDS,
        "max_steps": MAX_STEPS,
    }


def _sample(dataset: list[dict], limit: int) -> list[dict]:
    if limit <= 0 or limit >= len(dataset):
        return dataset
    step = len(dataset) / limit
    return [dataset[min(len(dataset) - 1, int(index * step))] for index in range(limit)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="真实 Agent Benchmark")
    parser.add_argument("--dataset", action="append", default=None)
    parser.add_argument("--db", default=None)
    parser.add_argument("--modes", default="a4,a5")
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--model", default="qwen2.5-coder:1.5b-local")
    parser.add_argument("--max-chars", type=int, default=6000)
    parser.add_argument("--json", default=None)
    args = parser.parse_args(argv)

    paths = [Path(value) for value in (args.dataset or [
        r"D:/ShiyuanData/evals/retrieval_seed.jsonl",
        r"D:/ShiyuanData/evals/retrieval_auto.jsonl",
    ])]
    dataset: list[dict] = []
    for path in paths:
        dataset.extend(load_dataset(path))
    dataset = [item for item in dataset if item.get("type") != "no_answer"]
    dataset = _sample(dataset, args.limit)
    db_path = Path(args.db) if args.db else config.db_path()
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    roots: list[Path] = []
    for row in conn.execute(
            "SELECT root_uri FROM sources WHERE state = 'active' ORDER BY created_at"):
        root = Path(row[0])
        if root.is_dir():
            roots.append(root)
    report = {"model": args.model, "questions": len(dataset),
              "roots": [str(root) for root in roots], "modes": {},
              "untested": []}
    try:
        for mode in [value.strip().lower() for value in args.modes.split(",") if value.strip()]:
            if mode in {"a2", "a3"}:
                report["untested"].append({
                    "mode": mode,
                    "reason": "QMD / Zvec-Grep 是外部 CLI，仅验证可运行性，不在本脚本内跑题"})
                continue
            if mode in {"a0", "a1"} and not roots:
                report["untested"].append({
                    "mode": mode, "reason": "没有可访问的 active 数据源根目录"})
                continue
            if mode not in {"a0", "a1", "a4", "a5"}:
                report["untested"].append({"mode": mode, "reason": "未知对照项"})
                continue
            rows = [run_question(conn, item, mode=mode, model=args.model,
                                 max_chars=args.max_chars, roots=roots)
                    for item in dataset]
            report["modes"][mode] = {"summary": summarize(rows, mode), "rows": rows}
            for row in rows:
                print(f"  {mode} {row['id']} passed={row['passed']} "
                      f"tools={row['tool_calls']} {row['seconds']}s "
                      f"{(row['final'] or row['error'] or '')[:40]}", flush=True)
            print(json.dumps(report["modes"][mode]["summary"], ensure_ascii=False),
                  flush=True)
    finally:
        conn.close()
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"完整结果：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
