"""智能检索可复跑评测器：支持 rules / mock / live 三模式对照与隔离 PostgreSQL 评测。

用法示例（在 core/ 下运行）：
    python benchmarks/smart_search_eval.py --mode rules --split dev --out benchmarks/datasets/smart_search_v0_1/results/dev_rules
    python benchmarks/smart_search_eval.py --mode mock --split dev --out benchmarks/datasets/smart_search_v0_1/results/dev_mock
    python benchmarks/smart_search_eval.py --mode live --split dev --limit 3 --out benchmarks/datasets/smart_search_v0_1/results/dev_live_smoke
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import (db, indexer, knowledge, model_settings, pg0_runtime,
                     privacy_gate, query, scanner, smart_intent, smart_model,
                     smart_search, store)

DEFAULT_DATASET = ROOT / "benchmarks" / "datasets" / "smart_search_v0_1"
DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_MODEL = "deepseek-v4-1-flash-261017"


def _norm_cond_tuple(c: dict) -> tuple:
    kind = str(c.get("kind") or "")
    mode = str(c.get("mode") or "")
    if kind == "year":
        return ("year", int(c.get("start") or 0), int(c.get("end") or 0))
    if kind == "paper":
        return ("paper",)
    terms = tuple(sorted(str(t).strip().casefold() for t in (c.get("terms") or []) if str(t).strip()))
    return (kind, mode, terms)


def _match_conditions(actual: list[dict], expected: list[dict]) -> tuple[bool, list[str]]:
    act_set = Counter(_norm_cond_tuple(c) for c in actual)
    exp_set = Counter(_norm_cond_tuple(c) for c in expected)
    if act_set == exp_set:
        return True, []
    diffs: list[str] = []
    missing = list((exp_set - act_set).elements())
    extra = list((act_set - exp_set).elements())
    if missing:
        diffs.append(f"missing={missing}")
    if extra:
        diffs.append(f"extra={extra}")
    return False, diffs


def _resolve_rel(path_str: str, base_root: Path) -> str:
    p = Path(path_str)
    try:
        return p.resolve().relative_to(base_root.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def _percentile_stats(values: list[float]) -> dict:
    """P50 使用中位数，P95 显式采用 nearest_rank_ceil 并附样本数与极值。"""
    if not values:
        return {
            "n": 0, "p50_ms": None, "p95_ms": None,
            "p95_method": "nearest_rank_ceil", "min_ms": None, "max_ms": None,
        }
    s = sorted(float(v) for v in values)
    n = len(s)
    p95_idx = min(n - 1, max(0, math.ceil(0.95 * n) - 1))
    return {
        "n": n,
        "p50_ms": round(float(statistics.median(s)), 1),
        "p95_ms": round(s[p95_idx], 1),
        "p95_method": "nearest_rank_ceil",
        "min_ms": round(s[0], 1),
        "max_ms": round(s[-1], 1),
    }


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    if pct == 0.5:
        return _percentile_stats(values)["p50_ms"]
    s = sorted(float(v) for v in values)
    idx = min(len(s) - 1, max(0, math.ceil(pct * len(s)) - 1))
    return round(s[idx], 1)


def _ratio(num: int, den: int) -> dict:
    return {
        "num": num,
        "den": den,
        "value": round(num / den, 4) if den > 0 else None,
        "display": f"{num}/{den} ({num / den * 100:.1f}%)" if den > 0 else "N/A (0/0)",
    }


@contextmanager
def _isolated_pg_schema(prefix: str):
    pg0_runtime.start()
    schema = f"{prefix}_{uuid.uuid4().hex[:8]}"
    conn = db.connect()
    raw = conn._conn
    raw.execute(f'CREATE SCHEMA "{schema}"')
    raw.execute(f'SET search_path TO "{schema}", public')
    raw.commit()
    db.init_db(conn)
    try:
        yield conn, schema
    finally:
        try:
            raw.rollback()
        except Exception:
            pass
        try:
            raw.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            raw.commit()
        finally:
            conn.close()


def _prepare_indexed_corpus(conn, corpus_src: Path, work_dir: Path, *, add_distractors: int = 0) -> tuple[str, Path]:
    target = work_dir / "corpus"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(corpus_src, target)
    if add_distractors > 0:
        dist_dir = target / "_distractors"
        dist_dir.mkdir(parents=True, exist_ok=True)
        # 构造 180 份部分满足或无关干扰文档，测试 >160 候选截断与交叉筛选
        templates = [
            "行政备忘录 #{i}：这里仅登记一般采购合同编号备查，不含验收与签署信息。",
            "技术附件 #{i}：本页仅列出常规设备验收标准说明，非合同与签署文件。",
            "用印台账 #{i}：行政专员已签字登记来访记录，不涉及采购合同与验收。",
            "行业简报 #{i}：宏观数字经济月度观察摘要与区域信息化动态。",
        ]
        for idx in range(add_distractors):
            body = templates[idx % len(templates)].format(i=idx + 1)
            (dist_dir / f"dist_{idx + 1:03d}.md").write_text(body + "\n", encoding="utf-8")
    source_id = store.add_source(conn, target)["source_id"]
    scanner.scan_source(conn, source_id)
    indexer.index_pending(conn, source_id)
    return source_id, target


def _mock_transport_reply(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    """仅作模拟协议传输测试：根据常见中文长句做结构化拆分，不泄露任何真值。"""
    phrases = json.loads(payload["messages"][1]["content"])
    parts = []
    for ph in phrases:
        i = ph["i"]
        kind = ph["kind"]
        text = ph["text"]
        if "数字经济如何影响碳排放" in text:
            parts.append({"i": i, "kind": "term", "text": "数字经济", "hints": ["digital economy"]})
            parts.append({"i": i, "kind": "term", "text": "碳排放", "hints": ["carbon emissions"]})
        elif "green finance" in text and "pollution reduction" in text and "双重差分法" in text:
            parts.append({"i": i, "kind": "method", "text": "双重差分法"})
            parts.append({"i": i, "kind": "term", "text": "green finance"})
            parts.append({"i": i, "kind": "term", "text": "pollution reduction"})
        elif "华东" in text and "华南" in text and "供应商报价" in text:
            parts.append({"i": i, "kind": "term", "text": "华东"})
            parts.append({"i": i, "kind": "term", "text": "华南"})
            parts.append({"i": i, "kind": "term", "text": "供应商报价"})
        elif "数字化转型" in text and "企业生产率" in text and "固定效应" in text:
            parts.append({"i": i, "kind": "term", "text": "数字化转型"})
            parts.append({"i": i, "kind": "term", "text": "企业生产率"})
            parts.append({"i": i, "kind": "method", "text": "固定效应"})
        else:
            clean = re.sub(r"^(?:那份|那个|聊聊|分析|评估|对比|研究)\s*", "", text)
            clean = re.sub(r"(?:的研究|研究)$", "", clean).strip() or text
            parts.append({"i": i, "kind": kind, "text": clean})
    return {"choices": [{"message": {"content": json.dumps({"conditions": parts}, ensure_ascii=False)}}]}


def _run_mock_probes(conn, source_id: str) -> list[dict]:
    """验证模拟模式下的结构校验与原子回退（非法 JSON、漏编号、捏造词、超时、预算耗尽）。"""
    probes_spec = [
        ("invalid_json", "not a json object", "已用本地解析"),
        ("missing_index", json.dumps({"conditions": [{"i": 0, "kind": "term", "text": "预算"}]}), "已用本地解析"),
        ("fabricated_keyword", json.dumps({"conditions": [
            {"i": 0, "kind": "term", "text": "预算"},
            {"i": 1, "kind": "term", "text": "捏造关键词"},
        ]}), "已用本地解析"),
        ("timeout_error", TimeoutError("mock timeout"), "模型调用失败，已用本地解析"),
        ("budget_exhausted", "budget", "今日调用已达上限，已用本地解析"),
    ]
    query_text = "预算和合同，排除草稿"
    expected_local = smart_intent.parse(query_text)
    results = []
    old_req = knowledge._request
    old_env = os.environ.get("SHIYUAN_DAILY_LLM_CALLS")
    for name, behavior, expected_note in probes_spec:
        try:
            if name == "budget_exhausted":
                # 0 表示不限制；设为 1（此前探针已记录 >= 1 次调用）以触发日预算上限
                os.environ["SHIYUAN_DAILY_LLM_CALLS"] = "1"
            else:
                os.environ.pop("SHIYUAN_DAILY_LLM_CALLS", None)

            def _fake_req(*args, _beh=behavior, **kwargs):
                if isinstance(_beh, Exception):
                    raise _beh
                return _beh

            knowledge._request = _fake_req
            eval_ctx_fn = getattr(smart_model, "eval_options", None)
            probe_ctx = eval_ctx_fn(policy="current") if callable(eval_ctx_fn) else nullcontext()
            with probe_ctx:
                out = smart_search.run(conn, smart_search.Turn(text=query_text, source_id=source_id))
            turn = out["turns"][0]
            ok = (
                turn["conditions"] == expected_local
                and expected_note in turn["interpretation"]
            )
            results.append({"probe": name, "ok": ok, "interpretation": turn["interpretation"]})
        finally:
            knowledge._request = old_req
            if old_env is None:
                os.environ.pop("SHIYUAN_DAILY_LLM_CALLS", None)
            else:
                os.environ["SHIYUAN_DAILY_LLM_CALLS"] = old_env
    return results


def _diagnose_turn_failure(
    turn_spec: dict,
    cond_ok: bool,
    interpretation: str,
    full_ids: list[str],
    returned_items: list[dict],
    checked_count: int,
    limited: bool,
    ev_hits: int,
    ev_total: int,
    rank_ok: int,
    rank_total: int,
    mode: str,
    forbidden_full_hits: list[str] | None = None,
) -> str | None:
    expected_full = set(turn_spec.get("expected_full_ids") or [])
    returned_set = {i["rel_id"] for i in returned_items}
    if not cond_ok:
        if mode == "rules":
            return "local_parse"
        if "已用本地解析" in interpretation or "失败" in interpretation or "上限" in interpretation:
            return "validation_fallback"
        return "model_parse"
    if forbidden_full_hits:
        return "content_verify"
    if expected_full != set(full_ids):
        if expected_full - returned_set:
            return "candidate_pool" if limited else "content_verify"
        return "content_verify"
    if rank_ok < rank_total:
        return "ranking"
    if ev_hits < ev_total:
        return "evidence_loc"
    return None


def _matching_clause_indices(
    actual_conds: list[dict],
    ev_spec: dict,
    synonyms: dict | None = None,
) -> list[int]:
    """将预期证据条目的条件规格映射到实际条件列表中的索引集合。"""
    exp_kind = str(ev_spec.get("kind") or "")
    exp_mode = str(ev_spec.get("mode") or "")
    exp_terms = [str(t).strip() for t in (ev_spec.get("terms") or []) if str(t).strip()]
    exp_allowed = [str(t).strip() for t in (ev_spec.get("allowed_terms") or []) if str(t).strip()]
    syn = synonyms or {}
    allowed_variants = {
        v.casefold()
        for t in [*exp_terms, *exp_allowed]
        for v in smart_intent.variants(t, syn)
    }

    indices: list[int] = []
    for idx, cond in enumerate(actual_conds):
        if str(cond.get("kind") or "") != exp_kind:
            continue
        if "mode" in ev_spec and str(cond.get("mode") or "") != exp_mode:
            continue
        if "mode" not in ev_spec and exp_kind != "prefer" and str(cond.get("mode") or "") != exp_mode:
            continue
        if exp_kind == "year":
            if ev_spec.get("start") is not None or ev_spec.get("end") is not None:
                if (int(cond.get("start") or 0), int(cond.get("end") or 0)) != (
                    int(ev_spec.get("start") or 0), int(ev_spec.get("end") or 0)
                ):
                    continue
            indices.append(idx)
            continue
        if exp_kind == "paper":
            indices.append(idx)
            continue
        if allowed_variants:
            cond_variants = {
                v.casefold()
                for t in (cond.get("terms") or [])
                for v in smart_intent.variants(str(t), syn)
            }
            if not (cond_variants & allowed_variants):
                continue
        indices.append(idx)
    return indices


def _check_evidence_item(
    item: dict,
    actual_conds: list[dict],
    ev_spec: dict,
    synonyms: dict | None = None,
) -> bool:
    """严格检查证据：必须绑定对应条件索引、不在 missing/未确认列表、非 hint 扩展词，且页/表/引文吻合。"""
    valid_indices = set(_matching_clause_indices(actual_conds, ev_spec, synonyms=synonyms))
    if not valid_indices:
        return False
    missing_indices = set(item.get("missing") or [])
    quote = (ev_spec.get("quote") or "").strip().casefold()
    exp_page = ev_spec.get("page")
    exp_sheet = ev_spec.get("sheet")
    for ev in item.get("evidence") or []:
        if ev.get("hint") or ev.get("conflict"):
            continue
        ev_idx = ev.get("index")
        if ev_idx not in valid_indices or ev_idx in missing_indices:
            continue
        if exp_page is not None and ev.get("page") != exp_page:
            continue
        if exp_sheet is not None and ev.get("sheet") != exp_sheet:
            continue
        snippet = (ev.get("snippet") or "").casefold()
        match_txt = (ev.get("match") or "").casefold()
        if not quote or quote in snippet or quote in match_txt:
            return True
    return False


def evaluate(args) -> dict:
    dataset_dir = Path(args.dataset).resolve()
    corpus_src = dataset_dir / "corpus"
    cases_name = getattr(args, "cases", None) or "cases.json"
    cases_path = Path(cases_name)
    if not cases_path.is_absolute():
        cases_path = dataset_dir / cases_name
    cases_all = json.loads(cases_path.read_text(encoding="utf-8"))
    if args.split != "all":
        cases = [c for c in cases_all if c["split"] == args.split]
    else:
        cases = cases_all
    if args.limit and args.limit > 0:
        cases = cases[:args.limit]

    api_key = ""
    if args.mode == "live":
        api_key = os.environ.get(args.api_key_env, "").strip()
        if not api_key:
            raise RuntimeError(f"live 模式需要环境变量 {args.api_key_env} 提供有效 API Key")

    base_cases = [c for c in cases if c.get("pool_scale", "base") == "base"]
    large_cases = [c for c in cases if c.get("pool_scale", "base") != "base"]

    turn_rows: list[dict] = []
    probe_results: list[dict] = []
    routing_policy = getattr(args, "routing", None) or (
        "rules" if args.mode == "rules" else getattr(smart_model, "DEFAULT_POLICY", "current")
    )
    thinking_opt = getattr(args, "thinking", "default") or "default"

    def _run_batch(batch_cases: list[dict], *, add_distractors: int, run_probes: bool) -> None:
        if not batch_cases and not run_probes:
            return
        with _isolated_pg_schema(f"eval_ss_{args.mode}") as (conn, _):
            with tempfile.TemporaryDirectory(prefix="ss_eval_") as tmp:
                source_id, corp_root = _prepare_indexed_corpus(
                    conn, corpus_src, Path(tmp), add_distractors=add_distractors,
                )
                synonyms = query.synonym_map(conn)
                old_post = knowledge._post_json
                old_req = knowledge._request
                call_stats: list[dict] = []

                if args.mode in ("mock", "live"):
                    model_settings.update_settings(conn, {
                        "provider": "openai",
                        "base_url": args.base_url or DEFAULT_BASE_URL,
                        "model": args.model or DEFAULT_MODEL,
                        "api_key": api_key if args.mode == "live" else "mock-eval-key",
                        "allow_cloud": True,
                    })
                    privacy_gate.update_cloud_redaction_policy(conn, False)

                if args.mode == "mock":
                    def _mock_post(url, payload, headers, timeout):
                        t0 = time.perf_counter()
                        res = _mock_transport_reply(url, payload, headers, timeout)
                        raw_txt = ((res.get("choices") or [{}])[0].get("message") or {}).get("content")
                        call_stats.append({
                            "ms": round((time.perf_counter() - t0) * 1000, 1),
                            "ok": True,
                            "err": None,
                            "raw_response": str(raw_txt or "")[:2048],
                        })
                        return res
                    knowledge._post_json = _mock_post

                    def _wrap_req(settings, messages, timeout, **kwargs):
                        t0 = time.perf_counter()
                        try:
                            out = old_req(settings, messages, timeout, **kwargs)
                            if call_stats:
                                call_stats[-1]["in_tok"] = len(messages[0]["content"] + messages[1]["content"]) // 3
                                call_stats[-1]["out_tok"] = len(out or "") // 3
                            return out
                        except Exception as exc:
                            call_stats.append({
                                "ms": round((time.perf_counter() - t0) * 1000, 1),
                                "ok": False,
                                "err": type(exc).__name__,
                            })
                            raise
                    knowledge._request = _wrap_req
                elif args.mode == "live":
                    def _wrap_post(url, payload, headers, timeout):
                        t0 = time.perf_counter()
                        try:
                            data = old_post(url, payload, headers, timeout)
                            usage = data.get("usage") if isinstance(data, dict) else None
                            raw_txt = None
                            if isinstance(data, dict):
                                choices = data.get("choices") or []
                                if choices and isinstance(choices[0], dict):
                                    raw_txt = (choices[0].get("message") or {}).get("content")
                            call_stats.append({
                                "ms": round((time.perf_counter() - t0) * 1000, 1),
                                "ok": True,
                                "err": None,
                                "usage": usage,
                                "raw_response": str(raw_txt)[:2048] if raw_txt is not None else None,
                            })
                            return data
                        except Exception as exc:
                            call_stats.append({
                                "ms": round((time.perf_counter() - t0) * 1000, 1),
                                "ok": False,
                                "err": f"{type(exc).__name__}: {str(exc)[:80]}",
                            })
                            raise
                    knowledge._post_json = _wrap_post

                eval_ctx_fn = getattr(smart_model, "eval_options", None)
                last_trace_fn = getattr(smart_model, "get_last_trace", None)
                opt_cm = (
                    eval_ctx_fn(policy=routing_policy, thinking=(None if thinking_opt == "default" else thinking_opt))
                    if callable(eval_ctx_fn)
                    else nullcontext()
                )

                try:
                    with opt_cm:
                        if run_probes and args.mode == "mock":
                            probe_results.extend(_run_mock_probes(conn, source_id))

                        for case in batch_cases:
                            sid = None
                            revision = None
                            last_res = None
                            for tidx, tspec in enumerate(case["turns"]):
                                call_stats.clear()
                                ledger_before = conn.execute(
                                    "SELECT COUNT(*) AS n, COALESCE(SUM(input_tokens),0) AS itok,"
                                    " COALESCE(SUM(output_tokens),0) AS otok"
                                    " FROM cognitive_usage_ledger"
                                ).fetchone()
                                t0 = time.perf_counter()
                                action = tspec.get("action", "query")
                                err_msg = None
                                res = None
                                try:
                                    if action == "resume":
                                        res = smart_search.resume(conn, sid)
                                    elif action == "remove":
                                        prev_conds = last_res["turns"][-1]["conditions"] if last_res else []
                                        rem_kind = tspec.get("remove_kind")
                                        rem_term = tspec.get("remove_term")
                                        rem_idx = next(
                                            (idx for idx, c in enumerate(prev_conds)
                                             if c["kind"] == rem_kind and (not rem_term or rem_term in (c.get("terms") or []))),
                                            None,
                                        )
                                        if rem_idx is None:
                                            raise ValueError(f"无法定位待移除条件: kind={rem_kind}, term={rem_term}")
                                        res = smart_search.run(conn, smart_search.Turn(
                                            session_id=sid, revision=revision, source_id=source_id, remove=rem_idx,
                                        ))
                                        revision = res["revision"]
                                    else:
                                        turn_arg = (
                                            smart_search.Turn(session_id=sid, revision=revision, source_id=source_id, text=tspec["text"])
                                            if sid else smart_search.Turn(source_id=source_id, text=tspec["text"])
                                        )
                                        res = smart_search.run(conn, turn_arg)
                                        sid = res["session_id"]
                                        revision = res["revision"]
                                    last_res = res
                                except Exception as exc:
                                    err_msg = f"{type(exc).__name__}: {exc}"
                                e2e_ms = round((time.perf_counter() - t0) * 1000, 1)
                                first_result_ms = e2e_ms

                                ledger_after = conn.execute(
                                    "SELECT COUNT(*) AS n, COALESCE(SUM(input_tokens),0) AS itok,"
                                    " COALESCE(SUM(output_tokens),0) AS otok"
                                    " FROM cognitive_usage_ledger"
                                ).fetchone()
                                llm_calls_delta = int(ledger_after["n"]) - int(ledger_before["n"])
                                est_in_tok = int(ledger_after["itok"]) - int(ledger_before["itok"])
                                est_out_tok = int(ledger_after["otok"]) - int(ledger_before["otok"])
                                trace = last_trace_fn() if callable(last_trace_fn) else {}
                                raw_responses = [c.get("raw_response") for c in call_stats if c.get("raw_response") is not None]

                                if res is None:
                                    forb_total = len(tspec.get("forbidden_ids") or [])
                                    turn_rows.append({
                                        "id": case["id"], "turn": tidx, "split": case["split"],
                                        "category": case["category"], "action": action,
                                        "text": tspec.get("text", action),
                                        "error": err_msg, "cond_ok": False, "cond_diffs": [err_msg],
                                        "interpretation": "error",
                                        "full_ids": [], "top5_ids": [],
                                        "expected_full_ids": tspec.get("expected_full_ids", []),
                                        "full_tp": 0, "full_pred": 0, "full_gold": len(tspec.get("expected_full_ids", [])),
                                        "top5_hit": 0, "no_ans_case": len(tspec.get("expected_full_ids", [])) == 0,
                                        "no_ans_fp": False,
                                        "forbidden_total": forb_total,
                                        "forbidden_full_hits": [], "forbidden_partial_hits": [], "forbidden_related_hits": [],
                                        "ev_hits": 0, "ev_total": len(tspec.get("evidence", [])),
                                        "ev_ret_hits": 0, "ev_ret_total": 0,
                                        "rank_ok": 0, "rank_total": len(tspec.get("ranking_pairs", [])),
                                        "pref_hard_filter_err": 0,
                                        "checked": 0, "limited": False,
                                        "llm_calls": llm_calls_delta,
                                        "model_succeeded": False,
                                        "fallback_reason": err_msg,
                                        "routing_policy": routing_policy,
                                        "routing_reason": trace.get("routing_reason"),
                                        "validation_code": trace.get("validation_code"),
                                        "validation_detail": trace.get("validation_detail"),
                                        "raw_model_response": raw_responses[-1] if raw_responses else trace.get("raw_response"),
                                        "model_ms": [c["ms"] for c in call_stats],
                                        "first_result_ms": first_result_ms,
                                        "e2e_ms": e2e_ms,
                                        "est_in_tokens": est_in_tok, "est_out_tokens": est_out_tok,
                                        "api_usage": [c.get("usage") for c in call_stats if c.get("usage")],
                                        "earliest_failure": "local_parse" if action == "query" else "content_verify",
                                    })
                                    continue

                                actual_conds = res["turns"][-1]["conditions"]
                                interp = res["turns"][-1].get("interpretation") or ""
                                cond_ok, cond_diffs = _match_conditions(actual_conds, tspec["expected_conditions"])
                                items = [{**it, "rel_id": _resolve_rel(it["path"], corp_root)} for it in res["items"]]
                                full_ids = [it["rel_id"] for it in items if it["level"] == "full"]
                                partial_ids = {it["rel_id"] for it in items if it["level"] == "partial"}
                                related_ids = {it["rel_id"] for it in items if it["level"] == "related"}
                                top5_ids = [it["rel_id"] for it in items[:5]]

                                exp_full = tspec.get("expected_full_ids") or []
                                exp_set = set(exp_full)
                                full_set = set(full_ids)
                                full_tp = len(exp_set & full_set)
                                top5_hit = len(exp_set & set(top5_ids))
                                no_ans_case = len(exp_full) == 0
                                no_ans_fp = no_ans_case and len(full_ids) > 0

                                forb_set = set(tspec.get("forbidden_ids") or [])
                                forb_full_hits = sorted(forb_set & full_set)
                                forb_partial_hits = sorted(forb_set & partial_ids)
                                forb_related_hits = sorted(forb_set & related_ids)

                                by_rel = {it["rel_id"]: it for it in items}
                                ev_specs = tspec.get("evidence") or []
                                ev_hits = 0
                                ev_ret_hits = 0
                                ev_ret_total = 0
                                for ev_spec in ev_specs:
                                    hit_item = by_rel.get(ev_spec["file"])
                                    ok_ev = bool(hit_item and _check_evidence_item(hit_item, actual_conds, ev_spec, synonyms=synonyms))
                                    if hit_item and hit_item["level"] == "full" and ok_ev:
                                        ev_hits += 1
                                    if hit_item:
                                        ev_ret_total += 1
                                        if ok_ev:
                                            ev_ret_hits += 1

                                pos_map = {it["rel_id"]: idx for idx, it in enumerate(items)}
                                rank_pairs = tspec.get("ranking_pairs") or []
                                rank_ok = 0
                                pref_hard_filter_err = 0
                                for hi, lo in rank_pairs:
                                    if hi in pos_map and lo in pos_map:
                                        if pos_map[hi] < pos_map[lo]:
                                            rank_ok += 1
                                    elif hi in pos_map and lo not in pos_map and lo in exp_set:
                                        pref_hard_filter_err += 1

                                ev_total = len(ev_specs)
                                rank_total = len(rank_pairs)
                                fail_stage = _diagnose_turn_failure(
                                    tspec, cond_ok, interp, full_ids, items,
                                    res["checked"], res["limited"], ev_hits, ev_total,
                                    rank_ok, rank_total, args.mode,
                                    forbidden_full_hits=forb_full_hits,
                                )
                                model_ok = interp == "模型解析"
                                fb_reason = interp if ("已用本地解析" in interp or "上限" in interp or "失败" in interp) else None

                                turn_rows.append({
                                    "id": case["id"], "turn": tidx, "split": case["split"],
                                    "category": case["category"], "action": action,
                                    "text": tspec.get("text", action),
                                    "error": None, "cond_ok": cond_ok, "cond_diffs": cond_diffs,
                                    "actual_conditions": [c["label"] for c in actual_conds],
                                    "interpretation": interp,
                                    "full_ids": full_ids, "top5_ids": top5_ids,
                                    "expected_full_ids": exp_full,
                                    "full_tp": full_tp, "full_pred": len(full_ids), "full_gold": len(exp_full),
                                    "top5_hit": top5_hit, "no_ans_case": no_ans_case, "no_ans_fp": no_ans_fp,
                                    "forbidden_total": len(forb_set),
                                    "forbidden_full_hits": forb_full_hits,
                                    "forbidden_partial_hits": forb_partial_hits,
                                    "forbidden_related_hits": forb_related_hits,
                                    "ev_hits": ev_hits, "ev_total": ev_total,
                                    "ev_ret_hits": ev_ret_hits, "ev_ret_total": ev_ret_total,
                                    "rank_ok": rank_ok, "rank_total": rank_total,
                                    "pref_hard_filter_err": pref_hard_filter_err,
                                    "checked": res["checked"], "limited": bool(res["limited"]),
                                    "llm_calls": llm_calls_delta,
                                    "model_succeeded": model_ok,
                                    "fallback_reason": fb_reason,
                                    "routing_policy": routing_policy,
                                    "routing_reason": trace.get("routing_reason"),
                                    "validation_code": trace.get("validation_code"),
                                    "validation_detail": trace.get("validation_detail"),
                                    "raw_model_response": raw_responses[-1] if raw_responses else trace.get("raw_response"),
                                    "model_ms": [c["ms"] for c in call_stats],
                                    "first_result_ms": first_result_ms,
                                    "e2e_ms": e2e_ms,
                                    "est_in_tokens": est_in_tok, "est_out_tokens": est_out_tok,
                                    "api_usage": [c.get("usage") for c in call_stats if c.get("usage")],
                                    "earliest_failure": fail_stage,
                                })
                                print(
                                    f"[{args.mode}/{routing_policy} {case['id']}#t{tidx}] interp={interp:6s} cond={str(cond_ok):5s} "
                                    f"full={full_tp}/{len(full_ids)}/{len(exp_full)} forb={len(forb_full_hits)} "
                                    f"ev={ev_hits}/{ev_total}({ev_ret_hits}/{ev_ret_total}) "
                                    f"rank={rank_ok}/{rank_total} {e2e_ms:.0f}ms fail={fail_stage or 'OK'}",
                                    flush=True,
                                )
                finally:
                    knowledge._post_json = old_post
                    knowledge._request = old_req

    _run_batch(base_cases, add_distractors=0, run_probes=(args.mode == "mock"))
    if large_cases:
        _run_batch(large_cases, add_distractors=180, run_probes=False)

    # 保持 cases.json 原始顺序输出
    order_map = {c["id"]: i for i, c in enumerate(cases)}
    turn_rows.sort(key=lambda r: (order_map.get(r["id"], 999), r["turn"]))

    def _agg(rows: list[dict]) -> dict:
        cond_num = sum(1 for r in rows if r["cond_ok"])
        cond_den = len(rows)
        tp = sum(r["full_tp"] for r in rows)
        pred_tot = sum(r["full_pred"] for r in rows)
        gold_tot = sum(r["full_gold"] for r in rows)
        top5_num = sum(r["top5_hit"] for r in rows)
        na_den = sum(1 for r in rows if r["no_ans_case"])
        na_num = sum(1 for r in rows if r["no_ans_fp"])
        forb_den = sum(r.get("forbidden_total", 0) for r in rows)
        forb_full_num = sum(len(r.get("forbidden_full_hits") or []) for r in rows)
        forb_partial_num = sum(len(r.get("forbidden_partial_hits") or []) for r in rows)
        forb_related_num = sum(len(r.get("forbidden_related_hits") or []) for r in rows)
        ev_num = sum(r["ev_hits"] for r in rows)
        ev_den = sum(r["ev_total"] for r in rows)
        ev_ret_num = sum(r.get("ev_ret_hits", 0) for r in rows)
        ev_ret_den = sum(r.get("ev_ret_total", 0) for r in rows)
        rk_num = sum(r["rank_ok"] for r in rows)
        rk_den = sum(r["rank_total"] for r in rows)
        e2e_ms = [r["e2e_ms"] for r in rows]
        first_ms = [r.get("first_result_ms", r["e2e_ms"]) for r in rows]
        mod_ms = [ms for r in rows for ms in r["model_ms"]]
        llm_calls_tot = sum(r["llm_calls"] for r in rows)
        query_turns = sum(1 for r in rows if r["action"] == "query")
        fb_turns = sum(1 for r in rows if r["fallback_reason"])
        api_prompt_tok = sum(
            int(u.get("prompt_tokens") or 0) for r in rows for u in r.get("api_usage", []) if isinstance(u, dict)
        )
        api_comp_tok = sum(
            int(u.get("completion_tokens") or 0) for r in rows for u in r.get("api_usage", []) if isinstance(u, dict)
        )
        api_reason_tok = sum(
            int((u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
            for r in rows for u in r.get("api_usage", []) if isinstance(u, dict)
        )
        mod_lat = _percentile_stats(mod_ms)
        e2e_lat = _percentile_stats(e2e_ms)
        first_lat = _percentile_stats(first_ms)
        return {
            "turns": len(rows),
            "query_turns": query_turns,
            "condition_turn_acc": _ratio(cond_num, cond_den),
            "full_precision": _ratio(tp, pred_tot),
            "full_recall": _ratio(tp, gold_tot),
            "top5_coverage": _ratio(top5_num, gold_tot),
            "no_ans_fp_rate": _ratio(na_num, na_den),
            "forbidden_full_rate": _ratio(forb_full_num, forb_den),
            "forbidden_full_violations": forb_full_num,
            "forbidden_partial_count": forb_partial_num,
            "forbidden_related_count": forb_related_num,
            "evidence_acc": _ratio(ev_num, ev_den),
            "evidence_e2e_acc": _ratio(ev_num, ev_den),
            "evidence_loc_returned_acc": _ratio(ev_ret_num, ev_ret_den),
            "ranking_acc": _ratio(rk_num, rk_den),
            "pref_hard_filter_errors": sum(r["pref_hard_filter_err"] for r in rows),
            "llm_calls": llm_calls_tot,
            "call_rate": _ratio(llm_calls_tot, len(rows)),
            "model_succeeded_turns": sum(1 for r in rows if r["model_succeeded"]),
            "fallback_turns": fb_turns,
            "fallback_rate": _ratio(fb_turns, llm_calls_tot),
            "fallback_reasons": dict(Counter(r["fallback_reason"] for r in rows if r["fallback_reason"])),
            "model_latency": mod_lat,
            "e2e_latency": e2e_lat,
            "first_result_latency": first_lat,
            "first_result_note": "同步检索返回，first_result_ms 与 e2e_ms 一致",
            "model_p50_ms": mod_lat["p50_ms"],
            "model_p95_ms": mod_lat["p95_ms"],
            "e2e_p50_ms": e2e_lat["p50_ms"],
            "e2e_p95_ms": e2e_lat["p95_ms"],
            "est_input_tokens": sum(r["est_in_tokens"] for r in rows),
            "est_output_tokens": sum(r["est_out_tokens"] for r in rows),
            "api_prompt_tokens": api_prompt_tok,
            "api_completion_tokens": api_comp_tok,
            "api_reasoning_tokens": api_reason_tok,
            "failure_stages": dict(Counter(r["earliest_failure"] for r in rows if r["earliest_failure"])),
        }

    summary = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": str(dataset_dir),
        "mode": args.mode,
        "mode_note": "mock 仅用于协议传输与原子回退校验，不能作为真实模型效果依据" if args.mode == "mock" else None,
        "routing": routing_policy,
        "thinking": thinking_opt,
        "split": args.split,
        "model": args.model if args.mode == "live" else ("mock-transport" if args.mode == "mock" else "local-rules"),
        "cases_count": len(cases),
        "overall": _agg(turn_rows),
        "model_only_turns": _agg([r for r in turn_rows if r["model_succeeded"]]) if args.mode in ("mock", "live") else None,
        "mock_probes": probe_results if args.mode == "mock" else None,
        "failures": [
            {
                "id": r["id"], "turn": r["turn"], "category": r["category"], "text": r["text"],
                "earliest_failure": r["earliest_failure"], "interpretation": r["interpretation"],
                "validation_code": r.get("validation_code"),
                "validation_detail": r.get("validation_detail"),
                "cond_diffs": r["cond_diffs"],
                "forbidden_full_hits": r.get("forbidden_full_hits") or [],
                "expected_full": r["expected_full_ids"], "actual_full": r["full_ids"],
            }
            for r in turn_rows if r["earliest_failure"]
        ],
    }

    out_prefix = Path(args.out)
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    jsonl_path = Path(str(out_prefix) + ".jsonl")
    summary_path = Path(str(out_prefix) + ".summary.json")
    with open(jsonl_path, "w", encoding="utf-8") as jf:
        for row in turn_rows:
            jf.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved JSONL -> {jsonl_path}\nSaved Summary -> {summary_path}", flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="SourceLoom Smart Search evaluation")
    parser.add_argument("--mode", choices=["rules", "mock", "live"], required=True)
    parser.add_argument("--split", choices=["dev", "holdout", "blind", "all"], default="dev")
    parser.add_argument("--routing", choices=["rules", "current", "on_demand"], default=None)
    parser.add_argument("--thinking", choices=["default", "disabled"], default="default")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--cases", default="cases.json")
    parser.add_argument("--out", required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--api-key-env", default="SHIYUAN_EVAL_API_KEY")
    args = parser.parse_args()
    evaluate(args)


if __name__ == "__main__":
    main()
