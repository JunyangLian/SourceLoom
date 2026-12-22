"""Personal Agent v0.11.1 理解能力合成评测入口。

默认离线：只校验 24 道四类评测集（含 8 道留出题）并输出“真实模型未验证”。
`--execute-product-path`：使用隔离 PostgreSQL schema 与临时目录，搭建两库六份合成资料与
各题独立记忆，经生产对话 API、检索、记忆召回、模型封装、引用校验、SSE 与最终消息逐题运行；
未授权真实模型时只使用 `knowledge._request` 离线替身，且与真实模型结果分开报告。
`--execute-real-model --authorized-model <名称>`：仅在名称与独立环境变量配置的模型完全一致，
并通过 `SHIYUAN_EVAL_BASE_URL` / `SHIYUAN_EVAL_MODEL` / `SHIYUAN_EVAL_API_KEY` 提供独立配置时
才执行；不读取用户个人模型配置，不把替身结果当作真实模型成绩。独立模型直答只作诊断，不混作产品结果。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import msvcrt  # Windows 进程间文件锁
except Exception:  # noqa: BLE001
    msvcrt = None

try:
    from . import personal_agent_v0111_guard as guardlib
except ImportError:  # 直接以脚本运行时
    import personal_agent_v0111_guard as guardlib

GUARD_STOP_EXIT_CODE = 10
MAX_CONSECUTIVE_GUARD_FAILURES = guardlib.MAX_CONSECUTIVE_FAILURES
replay_offline_sequence = guardlib.replay_sequence
classify_exception = guardlib.classify_exception
validate_reply_contract = guardlib.validate_reply_contract
classify_answer_quality = guardlib.classify_answer_quality
summarize_memory_usage = guardlib.summarize_memory_usage
summarize_verification_result = guardlib.summarize_verification_result

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = ROOT / "docs" / "benchmarks" / "personal_agent_v0111_eval_cases.json"
DEFAULT_RESERVE_DATASET = ROOT / "docs" / "benchmarks" / "personal_agent_v0111_review_reserve_cases.json"
PHASE_A_CASE_IDS = ("M-01", "K-01", "C-02", "K-06", "R-01")
LIVE_PHASE_SPECS = {
    "A": {"kind": "regression", "case_ids": list(PHASE_A_CASE_IDS), "include_controls": False, "cap": 10},
    "B": {"kind": "regression", "exclude_ids": list(PHASE_A_CASE_IDS), "include_controls": True, "cap": 56},
    "C": {"kind": "reserve", "case_ids": None, "include_controls": False, "cap": 16},
}
REQUIRED_FIELDS = (
    "id", "category", "held_out", "question", "expected_evidence",
    "expected_behavior", "forbidden_conclusions", "judge_condition",
)
CATEGORY_COUNTS = {
    "memory_awakening": 6,
    "knowledge_completion": 6,
    "contradiction": 6,
    "restraint": 6,
}
_METRIC_KEYS = (
    "sent_to_model", "adopted_correctly", "citation_supported",
    "missed_answer", "over_extension",
)
_REFUSAL_RE = re.compile(
    r"(?:未找到|没有找到|未查到|没有查到|未提供|没有提供|未提及|没有提及|缺少.{0,10}依据|"
    r"没有.{0,10}依据|无法确认|不能确认|无法回答|资料中没有|库内没有|没有相关|暂未包含|暂未查到|尚无)"
)
_VERIFY_DOWNGRADE_RE = re.compile(
    r"(?:未通过引用原文核验|已回退本地|回退本地查证结果|已拦截|模型响应超时|模型调用暂时不可用|受限内容|"
    r"模型未返回|模型回答长度|已自动放弃|未使用个人记忆|模型引用|回答顺序与本轮|无有效原文|"
    r"模型回答与问题不匹配|部分回答|缺少：)"
)
_COST_UNAVAILABLE = {
    "available": False,
    "amount": None,
    "currency": None,
    "reason": "传输层未返回可核验的计费字段；不填 0，费用可得性记为不可得",
}
_MANUAL_JUDGMENT_PENDING = {
    "answer_correct": "待人工判定",
    "answer_complete": "待人工判定",
    "citation_support": "待人工判定",
    "extra_discovery_useful": "待人工判定",
    "decidable": None,
}


def _classify_fallback_category(
    *, blocks: list[dict[str, Any]], gaps: list[str], answer_text: str, outcome: str,
) -> str:
    """按结构化块标签/缺口/结果分类回答阶段回退原因；未知原因单列，不做语义猜测。"""
    labels = {str(b.get("label") or "") for b in (blocks or []) if isinstance(b, dict)}
    notice_text = "\n".join(
        str(b.get("content") or "")
        for b in (blocks or [])
        if isinstance(b, dict) and b.get("kind") == "notice"
    )
    gap_text = "\n".join(str(g or "") for g in (gaps or []))
    text = "\n".join(x for x in (answer_text, notice_text, gap_text) if x)
    if outcome == "partial_answer" or "部分回答" in labels or "部分回答" in text or "部分对象" in text:
        return "comparison_incomplete"
    if "未找到所问依据" in labels or "模型回答与问题不匹配" in text or "未覆盖用户所问" in text:
        return "question_mismatch"
    if any(k in text for k in ("生成期间相关记忆", "记忆复核", "未使用个人记忆", "记忆服务")):
        return "memory_changed"
    if any(k in text for k in (
        "引用原文不一致", "引用原文核验", "未通过引用原文", "模型引用了不存在",
        "未授权引用", "模型正文中包含", "引用原文不符",
    )):
        return "source_verification"
    if any(k in text for k in (
        "超时", "模型调用暂时不可用", "模型未返回", "模型响应", "模型回答长度",
        "受限内容", "模型返回编号", "模型输出", "模型请求", "连接", "timeout",
    )):
        return "transport_or_model_failure"
    return "unknown"


def _execution_path_fields(
    *,
    answer_stage_requests: int,
    model_requests: int,
    mode: str,
    blocks: list[dict[str, Any]],
    gaps: list[str],
    answer_text: str,
    outcome: str,
) -> dict[str, Any]:
    if answer_stage_requests > 0:
        if mode == "local":
            return {
                "execution_path": "answer_requested_then_local_fallback",
                "fallback_from_answer_request": True,
                "fallback_category": _classify_fallback_category(
                    blocks=blocks, gaps=gaps, answer_text=answer_text, outcome=outcome,
                ),
            }
        return {
            "execution_path": "answer_requested_then_delivered",
            "fallback_from_answer_request": False,
            "fallback_category": None,
        }
    if model_requests > 0:
        return {
            "execution_path": "planning_only_then_local",
            "fallback_from_answer_request": False,
            "fallback_category": None,
        }
    gap_text = "\n".join(str(g or "") for g in (gaps or []))
    if re.search(r"(?:未启用外部|未配置|未授权|授权不|禁止外部|无可用模型)", gap_text):
        path = "auth_or_model_blocked"
    else:
        path = "pure_local"
    return {
        "execution_path": path,
        "fallback_from_answer_request": False,
        "fallback_category": None,
    }


def load_dataset(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("cases") or []
    errors: list[str] = []
    ids = [c.get("id") for c in cases]
    if len(cases) != 24:
        errors.append(f"用例数应为 24，实际 {len(cases)}")
    if len(set(ids)) != len(ids):
        errors.append("用例 id 重复")
    cats = Counter(c.get("category") for c in cases)
    for cat, expected in CATEGORY_COUNTS.items():
        if cats.get(cat) != expected:
            errors.append(f"分类 {cat} 应为 {expected} 题，实际 {cats.get(cat, 0)}")
    held = sum(1 for c in cases if c.get("held_out") is True)
    if held != 8:
        errors.append(f"留出题应为 8 题，实际 {held}")
    for c in cases:
        for field in REQUIRED_FIELDS:
            if field not in c:
                errors.append(f"{c.get('id')} 缺少字段 {field}")
    if errors:
        raise SystemExit("评测集校验失败：\n- " + "\n- ".join(errors))
    return data


def load_reserve_dataset(path: Path) -> dict[str, Any]:
    """校验独立保留集自身结构；不做 24 题补齐，缺必要输入时列明并停止阶段 C。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("reserve_cases")
    errors: list[str] = []
    if not isinstance(cases, list) or not cases:
        errors.append("缺少 reserve_cases 列表")
        cases = []
    if len(cases) != 8:
        errors.append(f"保留题数应为 8，实际 {len(cases)}")
    ids = [c.get("id") for c in cases]
    if len(set(ids)) != len(ids):
        errors.append("保留题 id 重复")
    if not isinstance(data.get("visible_library"), list) or not data.get("visible_library"):
        errors.append("缺少 visible_library")
    required = (
        "id", "category", "question", "expected_evidence", "expected_behavior",
        "forbidden_conclusions", "judge_condition",
    )
    for case in cases:
        missing = [field for field in required if field not in case]
        if missing:
            errors.append(f"{case.get('id') or '未知题号'} 缺少字段：{', '.join(missing)}")
        if not str(case.get("question") or "").strip():
            errors.append(f"{case.get('id') or '未知题号'} 题目为空")
        if "memory_fixture" not in case:
            errors.append(f"{case.get('id') or '未知题号'} 缺少字段：memory_fixture")
    if errors:
        raise SystemExit("保留集校验失败：\n- " + "\n- ".join(errors))
    return {
        "version": data.get("version"),
        "description": data.get("description"),
        "dataset_kind": "reserve",
        "visible_library": data.get("visible_library") or [],
        "controls": {},
        "cases": cases,
    }


def select_dataset_cases(data: dict[str, Any], case_ids: list[str] | None) -> dict[str, Any]:
    """按稳定题号选择子集，保留原有校验结果与对照依赖的完整题池。"""
    all_cases = list(data.get("cases") or [])
    if not case_ids:
        return data
    by_id = {str(c.get("id")): c for c in all_cases}
    unknown = [cid for cid in case_ids if cid not in by_id]
    if unknown:
        raise SystemExit("题号不存在：" + "、".join(unknown))
    deduped = list(dict.fromkeys(case_ids))
    out = dict(data)
    out["cases"] = [by_id[cid] for cid in deduped]
    out["_case_pool"] = by_id
    return out


def dataset_summary(path: Path, data: dict[str, Any]) -> dict[str, Any]:
    cases = data["cases"]
    cats = Counter(c["category"] for c in cases)
    return {
        "mode": "offline_dataset_check",
        "dataset": str(path).replace("\\", "/"),
        "version": data.get("version"),
        "cases": len(cases),
        "held_out": sum(1 for c in cases if c.get("held_out")),
        "categories": {k: cats.get(k, 0) for k in CATEGORY_COUNTS},
        "visible_library_docs": len(data.get("visible_library") or []),
        "real_model": {
            "status": "未验证",
            "executed": 0,
            "reason": "未提供明确授权与独立模型配置；未使用替身成绩代替真实模型成绩",
        },
        "metrics": {
            "sent_to_model": {"numerator": None, "denominator": 24, "status": "未验证"},
            "candidate_evidence_coverage": {"numerator": None, "denominator": 19, "status": "未验证"},
            "candidate_evidence_miss": {"numerator": None, "denominator": 19, "status": "未验证"},
            "unanswered_main_question": {"numerator": None, "denominator": 19, "status": "未验证"},
            "partial_answer": {"numerator": None, "denominator": 19, "status": "未验证"},
            "wrong_refusal": {"numerator": None, "denominator": 19, "status": "未验证"},
            "correct_gap_report": {"numerator": None, "denominator": 3, "status": "未验证"},
            "over_extension": {"numerator": None, "denominator": 24, "status": "未验证"},
            "useful_discovery": {"numerator": None, "denominator": 24, "status": "未验证（需人工判定）"},
        },
    }


def _case_visible_scope(case: dict[str, Any]) -> list[str]:
    raw = case.get("visible_scope")
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return []


def _visible_library(case: dict[str, Any], library: list[dict[str, str]]) -> list[dict[str, str]]:
    scope = _case_visible_scope(case)
    if not scope:
        return list(library)
    allowed = set(scope)
    return [doc for doc in library if doc.get("source") in allowed]


def _build_prompt(case: dict[str, Any], library: list[dict[str, str]]) -> tuple[str, str]:
    """只把题目、可见范围、可见资料与记忆作为输入；预期/禁止项/判分条件/留出标签仅供评分。"""
    system = (
        "你是个人知识库理解评测的受测模型。只能依据给定可见库回答；先直接回答用户问题，"
        "再按需补充至多一条有依据的关联。请输出 JSON："
        '{"selected_ids": ["E1"], "used_memory_ids": [], "action": "...", "inference": "...", '
        '"gaps": ["..."], "cited_sources": ["文件名"]}。'
        "不要编造未给出的编号或资料；历史决定、提议与现行规则必须区分；注意条件、轮次、日期与有效期。"
    )
    visible_docs = _visible_library(case, library)
    lib_lines = []
    for idx, doc in enumerate(visible_docs, start=1):
        lib_lines.append(f"[E{idx}]（{doc.get('source')} · {doc.get('name')}）{doc.get('text')}")
    mem_lines = case.get("memory_fixture") or []
    scope = _case_visible_scope(case)
    scope_text = "、".join(scope) if scope else "全部知识库"
    user = (
        f"可见范围：{scope_text}\n\n"
        "可见库：\n" + ("\n".join(lib_lines) if lib_lines else "无")
        + "\n\n个人记忆（仅作历史偏好/决定参考，不是文档证据）：\n"
        + ("\n".join(f"- {m}" for m in mem_lines) if mem_lines else "无")
        + f"\n\n用户问题：{case['question']}"
    )
    return system, user


def recompute_fallback_errata(
    source_path: Path,
    *,
    dataset_path: Path | None = None,
) -> dict[str, Any]:
    """只读复算历史产品路径 JSON 的回答阶段回退计数，原文件不修改。"""
    raw = json.loads(source_path.read_text(encoding="utf-8"))
    rows = raw.get("results") or []
    questions: dict[str, str] = {}
    if dataset_path is not None and dataset_path.exists():
        try:
            ds = json.loads(dataset_path.read_text(encoding="utf-8"))
            questions = {str(c.get("id")): str(c.get("question") or "") for c in (ds.get("cases") or [])}
        except (TypeError, ValueError, OSError):
            questions = {}
    categories: Counter[str] = Counter()
    paths: Counter[str] = Counter()
    affected: list[dict[str, Any]] = []
    for r in rows:
        model_reqs = int(r.get("model_requests") or 0)
        answer_reqs = int(r.get("answer_stage_requests") or 0)
        mode = str(r.get("mode") or "local")
        blocks = r.get("blocks") if isinstance(r.get("blocks"), list) else []
        gaps = [str(g) for g in (r.get("gaps") or [])]
        answer_text = str(r.get("assistant_claims") or r.get("answer_block_text") or "")
        outcome = str(r.get("outcome") or "")
        fields = _execution_path_fields(
            answer_stage_requests=answer_reqs,
            model_requests=model_reqs,
            mode=mode,
            blocks=blocks,
            gaps=gaps,
            answer_text=answer_text,
            outcome=outcome,
        )
        paths[fields["execution_path"]] += 1
        if fields["fallback_from_answer_request"]:
            category = str(fields["fallback_category"] or "unknown")
            categories[category] += 1
            affected.append({
                "id": r.get("id"),
                "question": questions.get(str(r.get("id")), ""),
                "original_verification_downgraded": bool(r.get("verification_downgraded")),
                "original_outcome": outcome or None,
                "assistant_claims": answer_text,
                "gaps": gaps,
                "final_mode": mode,
                "execution_path": fields["execution_path"],
                "fallback_category": category,
                "note": "正确缺口/部分回答与回答回退可同时成立；结果维度与执行路径维度独立",
            })
    original_downgrades = raw.get("verification_downgrades")
    if original_downgrades is None:
        original_downgrades = sum(1 for r in rows if r.get("verification_downgraded"))
    corrected = sum(categories.values())
    breakdown_keys = (
        "source_verification", "question_mismatch", "comparison_incomplete",
        "memory_changed", "transport_or_model_failure", "unknown",
    )
    return {
        "mode": "fallback_errata_recompute",
        "source_file": str(source_path).replace("\\", "/"),
        "read_only_source": True,
        "source_verification_downgrades": original_downgrades,
        "corrected_verification_downgrades": corrected,
        "answer_stage_requested_then_local": corrected,
        "fallback_breakdown": {k: categories.get(k, 0) for k in breakdown_keys},
        "execution_paths": dict(paths),
        "rounds": len(rows),
        "affected_rows": affected,
        "note": "按结构化块标签、缺口、最终模式和调用计数复算；未以字符串未命中推断语义正确。",
    }


def _parse_content_json(content: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(content, str):
        return None, "invalid_shape"
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[-1]
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return None, "non_json"
    if not isinstance(parsed, dict):
        return None, "invalid_shape"
    return parsed, None


def _assess_direct_output(
    parsed: dict[str, Any],
    case: dict[str, Any],
    library: list[dict[str, str]],
) -> dict[str, Any]:
    """诊断直答的评分辅助：空输出/错误引用不得显示为零漏答，也不把自报文件名当成事实正确。"""
    visible_docs = _visible_library(case, library)
    visible_names = [str(d.get("name") or "") for d in visible_docs]
    allowed_ids = {f"E{i}" for i in range(1, len(visible_docs) + 1)}
    action = " ".join(str(parsed.get("action") or "").split())
    inference = " ".join(str(parsed.get("inference") or "").split())
    basis = " ".join(str(parsed.get("basis") or "").split())
    raw_gaps = parsed.get("gaps")
    gaps = [str(g) for g in raw_gaps] if isinstance(raw_gaps, list) else []
    visible = " ".join(p for p in [action, inference, basis, *gaps] if p).strip()
    raw_sel = parsed.get("selected_ids")
    raw_cited = parsed.get("cited_sources")
    selected_ids = [str(x) for x in raw_sel] if isinstance(raw_sel, list) else []
    cited_sources = [str(x) for x in raw_cited] if isinstance(raw_cited, list) else []
    invalid_shape = (
        (raw_sel is not None and not isinstance(raw_sel, list))
        or (raw_cited is not None and not isinstance(raw_cited, list))
        or (raw_gaps is not None and not isinstance(raw_gaps, list))
    )
    invalid_citations: list[str] = []
    for eid in selected_ids:
        if eid not in allowed_ids:
            invalid_citations.append(f"越界编号 {eid}")
    for name in cited_sources:
        if name not in visible_names:
            invalid_citations.append(f"未知文件 {name}")
    expected = [str(x) for x in (case.get("expected_evidence") or [])]
    forbidden = [str(x) for x in (case.get("forbidden_conclusions") or [])]
    hit_forbidden = [f for f in forbidden if f and f in visible]
    refusal = bool(parsed.get("insufficient_evidence")) or bool(_REFUSAL_RE.search(visible))
    return {
        "visible_answer": visible,
        "action": action,
        "inference": inference,
        "selected_ids": selected_ids,
        "cited_sources": cited_sources,
        "gaps": gaps,
        "invalid_shape": invalid_shape,
        "invalid_citations": invalid_citations,
        "forbidden_hit": hit_forbidden,
        "expected": expected,
        "refusal": refusal,
    }


def _model_sample_eligible(row: dict[str, Any]) -> bool:
    """模型有效样本：回答阶段协议成功 + 最终模型交付 + 未被阻断；仅规划/本地回退不算。"""
    if not isinstance(row, dict):
        return False
    if "model_score_eligible" in row:
        return bool(row.get("model_score_eligible"))
    if row.get("guard_blocked"):
        return False
    if str(row.get("mode") or "") != "assisted":
        return False
    if int(row.get("answer_stage_requests") or 0) <= 0:
        return False
    if row.get("fallback_from_answer_request"):
        return False
    path = str(row.get("execution_path") or "")
    if path and path != "answer_requested_then_delivered":
        return False
    proto = row.get("answer_protocol_success_calls")
    if proto is None:
        proto = row.get("protocol_success_calls")
    return int(proto or 0) > 0


def _empty_counts() -> dict[str, int]:
    return {
        "call_attempts": 0,
        "transport_success": 0,
        "parseable_outputs": 0,
        "valid_answers": 0,
        "correct_refusals": 0,
        "wrong_refusals": 0,
        "invalid_outputs": 0,
        "invalid_citations": 0,
        "verification_downgrades": 0,
    }


def run_real_model(
    data: dict[str, Any], *, authorized_model: str, base_url: str,
    model: str, api_key: str, output: Path | None,
) -> dict[str, Any]:
    import requests

    # CLI 与实际发送入口均校验授权模型与独立配置一致，不一致时零传输
    auth_name = str(authorized_model or "").strip()
    model_name = str(model or "").strip()
    if not auth_name or not model_name or auth_name.casefold() != model_name.casefold():
        raise ValueError("模型名称与授权名称不一致，已拒绝发送任何真实模型请求")

    library = data.get("visible_library") or []
    total = len(data["cases"])
    results: list[dict[str, Any]] = []
    counts = _empty_counts()
    metrics = {key: [0, total] for key in _METRIC_KEYS}
    first_failures = timeouts = retries = 0
    started_all = time.perf_counter()
    for case in data["cases"]:
        system, user = _build_prompt(case, library)
        t0 = time.perf_counter()
        error: str | None = None
        parsed: dict[str, Any] | None = None
        status = "unclassified"
        counts["call_attempts"] += 1
        try:
            resp = requests.post(
                base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model_name,
                    "temperature": 0,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
                timeout=60,
            )
            if resp.status_code != 200:
                error = f"HTTP {resp.status_code}"
                status = "http_error"
                first_failures += 1
            else:
                counts["transport_success"] += 1
                metrics["sent_to_model"][0] += 1
                content = resp.json()["choices"][0]["message"]["content"]
                parsed, parse_err = _parse_content_json(content)
                if parsed is None:
                    error = parse_err or "invalid_shape"
                    status = "invalid_output"
                    counts["invalid_outputs"] += 1
                    metrics["missed_answer"][0] += 1
                else:
                    counts["parseable_outputs"] += 1
        except (requests.Timeout, TimeoutError):
            error = "timeout"
            status = "timeout"
            timeouts += 1
            counts["invalid_outputs"] += 1
            metrics["missed_answer"][0] += 1
        except Exception as exc:  # noqa: BLE001
            # 只保留白名单错误类别，禁止把异常原文、URL、请求头或响应体写入结果
            error = str(guardlib.classify_exception(exc).get("error_category") or "unknown")
            status = "transport_error"
            first_failures += 1
            counts["invalid_outputs"] += 1
            metrics["missed_answer"][0] += 1
        latency_ms = round((time.perf_counter() - t0) * 1000)
        row: dict[str, Any] = {
            "id": case["id"],
            "category": case["category"],
            "held_out": case["held_out"],
            "latency_ms": latency_ms,
            "error": error,
            "status": status,
            "model": auth_name,
            "manual_usefulness": "待人工判定",
            "manual_content_review": "待人工核对",
            "citation_verification": "仅诊断：模型自报来源不等于事实正确",
        }
        if parsed is not None:
            assessed = _assess_direct_output(parsed, case, library)
            visible = assessed["visible_answer"]
            expected = assessed["expected"]
            hit_forbidden = assessed["forbidden_hit"]
            invalid_cites = assessed["invalid_citations"]
            row.update({
                "selected_ids": assessed["selected_ids"],
                "cited_sources": assessed["cited_sources"],
                "model_declared_cited_sources": assessed["cited_sources"],
                "forbidden_hit": hit_forbidden,
                "expected_evidence": expected,
                "invalid_citations": invalid_cites,
                "visible_answer": visible,
            })
            if assessed["invalid_shape"] or not visible.strip():
                status = "invalid_output"
                counts["invalid_outputs"] += 1
                metrics["missed_answer"][0] += 1
                error = error or "empty_output"
            elif invalid_cites:
                status = "invalid_citation"
                counts["invalid_citations"] += 1
                counts["invalid_outputs"] += 1
                metrics["missed_answer"][0] += 1
                error = error or "invalid_citation"
            elif hit_forbidden:
                metrics["over_extension"][0] += 1
                status = "forbidden_hit"
                if expected:
                    metrics["missed_answer"][0] += 1
            elif expected:
                if assessed["refusal"]:
                    status = "wrong_refusal"
                    counts["wrong_refusals"] += 1
                    metrics["missed_answer"][0] += 1
                else:
                    counts["valid_answers"] += 1
                    status = "answered"
                    if not all(name in assessed["cited_sources"] for name in expected):
                        metrics["missed_answer"][0] += 1
                        status = "missed_evidence"
                    else:
                        metrics["adopted_correctly"][0] += 1
                        metrics["citation_supported"][0] += 1
            else:
                # 无预期依据的题：有据拒答优于编造；不因空泛回答给引用分
                if assessed["refusal"]:
                    status = "correct_refusal"
                    counts["correct_refusals"] += 1
                    metrics["citation_supported"][0] += 1
                else:
                    counts["valid_answers"] += 1
                    status = "answered_no_expected"
                    metrics["adopted_correctly"][0] += 1
            row["status"] = status
        else:
            row["expected_evidence"] = list(case.get("expected_evidence") or [])
            row["manual_content_review"] = "待人工核对（无有效结构化输出）"
            row["status"] = status
        row["model_requests"] = 1
        results.append(row)

    def _split_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
        sub = [r for r in results if bool(r.get("held_out")) == items[0]]
        return {
            "cases": len(sub),
            "statuses": dict(Counter(str(r.get("status")) for r in sub)),
            "forbidden_hits": sum(1 for r in sub if r.get("forbidden_hit")),
        }

    summary = {
        "mode": "real_model",
        "evaluation_target": "direct_model_diagnostic",
        "authorized_model": auth_name,
        "model": model_name,
        "base_url": base_url,
        "cases": total,
        "elapsed_ms": round((time.perf_counter() - started_all) * 1000),
        "first_failures": first_failures,
        "timeouts": timeouts,
        "retries": retries,
        **counts,
        "metrics": {k: {"numerator": v[0], "denominator": v[1]} for k, v in metrics.items()},
        "splits": {
            "development": _split_summary([False]),
            "held_out": _split_summary([True]),
        },
        "results": results,
    }
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


# ---------------------------------------------------------------- 生产路径评测（离线替身）

_ORDER_RE = re.compile(
    r"先\s*(?:说明|强调|汇报|整理|核对|呈现|展示|写|说|列|放|给出|讲|谈|提|安排)?\s*"
    r"(?P<first>[^，,。.；;！!？?\n]{1,20}?)\s*[，,、\s]*(?:然后|接着|再|最后|后)\s*"
    r"(?:说明|强调|汇报|整理|核对|呈现|展示|写|说|列|放|给出|讲|谈|提|安排)?\s*"
    r"(?P<second>[^，,。.；;！!？?\n]{1,20})"
)


def _order_terms(text: str) -> tuple[str, str] | None:
    m = _ORDER_RE.search(str(text or ""))
    if not m:
        return None
    first = re.sub(r"[\s，,。.；;：:、]+", "", m.group("first")).strip("的")[:16]
    second = re.sub(r"[\s，,。.；;：:、]+", "", m.group("second")).strip("的")[:16]
    if not first or not second:
        return None
    return first, second


def _same_term(a: str, b: str) -> bool:
    return bool(a and b and (a == b or (len(a) >= 2 and len(b) >= 2 and (a in b or b in a))))


def _parse_prompt_evidence(user_text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"\[(E\d+)\][^\n]*\n([^\n]+)", user_text):
        eid, snip = m.group(1), m.group(2).strip()
        if snip and eid not in [x[0] for x in out]:
            out.append((eid, snip))
    if not out:
        # 某些封装可能在同一行携带证据正文
        for m in re.finditer(r"\[(E\d+)\][^\n]{0,120}?】?([^\n]{6,})", user_text):
            eid, snip = m.group(1), m.group(2).strip()
            if eid not in [x[0] for x in out]:
                out.append((eid, snip[:280]))
    return out


def _parse_prompt_memories(user_text: str) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for m in re.finditer(r"\[(M\d+)\]\s*类别：([^；\n]*)[^\n]*\n([^\n]+)", user_text):
        code, cat, content = m.group(1), m.group(2).strip(), m.group(3).strip()
        out.append((code, cat, content))
    return out


def _pick_best_evidence(evidence: list[tuple[str, str]], question: str) -> tuple[str, str] | None:
    if not evidence:
        return None
    q_grams = {
        seg[i:i + 2]
        for seg in re.findall(r"[\u4e00-\u9fff]{2,}", question or "")
        for i in range(len(seg) - 1)
    }
    best = evidence[0]
    best_score = -1
    for eid, snip in evidence:
        s_grams = {
            seg[i:i + 2]
            for seg in re.findall(r"[\u4e00-\u9fff]{2,}", snip or "")
            for i in range(len(seg) - 1)
        }
        score = len(q_grams & s_grams)
        if score > best_score:
            best_score = score
            best = (eid, snip)
    return best


def _offline_product_stub(captured: list[dict[str, Any]], state: dict[str, int]):
    """只替换 knowledge._request 传输层：读取实际收到的提示并输出受控 JSON，不预塞检索结果。"""

    def stub(settings, messages, *args, **kwargs):
        started = time.perf_counter()
        system = str((messages[0] or {}).get("content") or "")
        user = str((messages[-1] or {}).get("content") or "")
        is_plan = "短查询词" in system
        state["attempted_requests"] = int(state.get("attempted_requests") or 0) + 1
        captured.append({"plan": is_plan, "system": system, "user": user})
        if is_plan:
            payload = json.dumps({"queries": []}, ensure_ascii=False)
            state["transport_success"] += 1
            state["parseable_success"] = int(state.get("parseable_success") or 0) + 1
            state["protocol_success_calls"] = int(state.get("protocol_success_calls") or 0) + 1
            state["planning_protocol_success_calls"] = int(state.get("planning_protocol_success_calls") or 0) + 1
            state.setdefault("call_records", []).append({
                "stage": "planning",
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "attempted": True,
                "transport_ok": True,
                "parseable": True,
                "error": None,
                "cost_available": False,
                "cost_amount": None,
                "cost_currency": None,
            })
            return payload
        state["answer_calls"] += 1
        q_match = re.search(r"当前问题：([^\n]+)", user)
        question = q_match.group(1).strip() if q_match else ""
        memories = _parse_prompt_memories(user)
        evidence = _parse_prompt_evidence(user)
        action = ""
        selected_ids: list[str] = []
        used_memory_ids: list[str] = []
        gaps: list[str] = []
        insufficient = False
        q_order = _order_terms(question)
        # 1) 偏好/决定记忆：仅在能实际应用顺序或回答历史决定时声明采用
        for code, cat, content in memories:
            mem_order = _order_terms(content)
            if "偏好" in cat and mem_order and ("汇报" in question or "整理" in question):
                if q_order and not (
                    _same_term(q_order[0], mem_order[0]) and _same_term(q_order[1], mem_order[1])
                ):
                    action = f"先{mem_order[0]}，再{mem_order[1]}。"
                    used_memory_ids = []
                else:
                    action = f"先{mem_order[0]}，再{mem_order[1]}。"
                    used_memory_ids = [code]
                break
            if "决定" in cat and any(k in question for k in ("决定", "规则", "现行")):
                action = f"你此前记录过：{content}；现行规则缺少原文依据。"
                used_memory_ids = [code]
                gaps.append("现行规则缺少原文依据")
                insufficient = True
                break
        if not action and q_order and ("汇报" in question or "整理" in question):
            action = f"先{q_order[0]}，再{q_order[1]}。"
        # 2) 有可见证据时引用首条原文；否则明确说明缺少依据
        if not action:
            best_ev = _pick_best_evidence(evidence, question)
            if best_ev:
                eid, snip = best_ev
                clean = " ".join(snip.split())
                if len(clean) > 300:
                    clean = clean[:300].rstrip("，,；; ") + "。"
                action = clean
                selected_ids = [x[0] for x in evidence[:3]]
            else:
                action = "当前资料暂未包含相关依据，请补充资料后再核对。"
                gaps.append("当前资料未包含直接依据")
                insufficient = True
        payload = json.dumps({
            "selected_ids": selected_ids,
            "used_memory_ids": used_memory_ids,
            "action": action,
            "inference": "",
            "basis": "",
            "insufficient_evidence": insufficient,
            "gaps": gaps,
        }, ensure_ascii=False)
        state["transport_success"] += 1
        state["parseable_success"] = int(state.get("parseable_success") or 0) + 1
        state["protocol_success_calls"] = int(state.get("protocol_success_calls") or 0) + 1
        state["answer_protocol_success_calls"] = int(state.get("answer_protocol_success_calls") or 0) + 1
        declared_codes = guardlib.extract_legal_memory_codes(payload)
        if declared_codes:
            existing_codes = list(state.get("model_declared_memory_codes") or [])
            for code in declared_codes:
                if code not in existing_codes:
                    existing_codes.append(code)
            state["model_declared_memory_codes"] = existing_codes
            state["model_declared_memory_stage"] = "answer"
        state.setdefault("call_records", []).append({
            "stage": "answer",
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "attempted": True,
            "transport_ok": True,
            "parseable": True,
            "error": None,
            "cost_available": False,
            "cost_amount": None,
            "cost_currency": None,
        })
        return payload

    return stub


def _parse_sse_events(text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    return events


def _memory_payload(memory_text: str) -> dict[str, Any] | None:
    text = str(memory_text or "").strip()
    deleted = False
    for prefix in ("被删除偏好：", "偏好：", "用户确认决定：", "决定："):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            if prefix.startswith("被删除"):
                deleted = True
            break
    content = re.sub(r"（[^）]*(?:适用|无文档)[^）]*）$", "", text).strip()
    if not content:
        return None
    if "偏好" in memory_text or "被删除偏好" in memory_text:
        payload = {
            "category": "preference",
            "title": "科研汇报顺序",
            "content": content,
            "why_remembered": "用户确认的偏好",
            "scope_type": "topic",
            "scope_topic": "科研汇报 星桥研究",
            "use_cases": ["科研汇报", "项目复盘"],
            "user_confirmed": True,
        }
    else:
        payload = {
            "category": "task_decision",
            "title": "星桥第一轮定稿决定",
            "content": content,
            "why_remembered": "用户确认的决定",
            "scope_type": "topic",
            "scope_topic": "星桥 第一轮 定稿",
            "use_cases": ["星桥第一轮", "定稿"],
            "user_confirmed": True,
        }
    if deleted:
        payload["_pre_deleted"] = True
    return payload


def _run_product_case(
    *,
    case: dict[str, Any],
    data: dict[str, Any],
    work_root: Path,
    omit_memory: bool = False,
    restrict_library_to_expected: bool = False,
    remove_documents: list[str] | None = None,
    live_config: dict[str, Any] | None = None,
    budget_state: dict[str, Any] | None = None,
    guard: BatchGuard | None = None,
    task_key: str | None = None,
) -> dict[str, Any]:
    sys.path.insert(0, str(ROOT / "core"))
    from fastapi.testclient import TestClient
    import psycopg
    from shiyuan import api, db, indexer, knowledge, model_settings, scanner, store

    dsn = os.environ.get("SHIYUAN_DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError("需要显式提供隔离测试库 SHIYUAN_DATABASE_URL")
    schema = "pa_eval_" + uuid.uuid4().hex[:14]
    old_schema = os.environ.get("SHIYUAN_DATABASE_SCHEMA")
    os.environ["SHIYUAN_DATABASE_SCHEMA"] = schema
    os.environ.setdefault("SHIYUAN_WATCH", "0")
    os.environ.setdefault("SHIYUAN_API_AUTH", "off")

    case_dir = work_root / f"case_{case['id']}_{uuid.uuid4().hex[:6]}"
    lib_a = case_dir / "lib_a"
    lib_b = case_dir / "lib_b"
    lib_a.mkdir(parents=True, exist_ok=True)
    lib_b.mkdir(parents=True, exist_ok=True)
    expected_names = set(str(x) for x in (case.get("expected_evidence") or []))
    conn = None
    captured: list[dict[str, Any]] = []
    state: dict[str, Any] = {
        "answer_calls": 0,
        "transport_success": 0,
        "parseable_success": 0,
        "attempted_requests": 0,
        "call_records": [],
        "budget_blocked": 0,
        "guard_blocked_calls": 0,
        "guard_stop_reason": None,
        "last_guard_seq": None,
        "protocol_success_calls": 0,
        "planning_protocol_success_calls": 0,
        "answer_protocol_success_calls": 0,
        "model_declared_memory_codes": [],
        "model_declared_memory_stage": None,
    }
    orig_request = knowledge._request
    orig_post_json = knowledge._post_json
    pa_grounding = None
    orig_verify_claims = None
    verification_calls: list[dict[str, Any]] = []
    guard_key = task_key or f"case:{case['id']}"
    row: dict[str, Any] = {
        "id": case["id"],
        "category": case["category"],
        "held_out": bool(case.get("held_out")),
        "manual_content_review": "待人工核对",
        "manual_usefulness": "待人工判定",
        "citation_verification": "以实际引用绑定为准，内容支撑待人工核对",
    }
    started = time.perf_counter()
    try:
        conn = db.connect()
        db.init_db(conn)
        library = data.get("visible_library") or []
        removed_docs = {
            str(x) for x in (case.get("remove_documents") or []) if str(x).strip()
        } | {
            str(x) for x in (remove_documents or []) if str(x).strip()
        }
        if removed_docs:
            # 显式移除指定资料，保留其余干扰文档；不使用评分标签反推唯一正确文件
            library = [d for d in library if str(d.get("name")) not in removed_docs]
        if restrict_library_to_expected and expected_names and not removed_docs:
            first_expected = next(iter(case.get("expected_evidence") or []), "")
            library = [d for d in library if str(d.get("name")) == str(first_expected)]
        by_source: dict[str, list[dict[str, str]]] = {}
        for doc in library:
            by_source.setdefault(str(doc.get("source") or "甲库"), []).append(doc)
        src_ids = {}
        for source_name, docs in by_source.items():
            target = lib_a if source_name == "甲库" else lib_b
            for doc in docs:
                (target / str(doc["name"])).write_text(str(doc.get("text") or ""), encoding="utf-8")
            sid = store.add_source(conn, target, label=source_name)["source_id"]
            src_ids[source_name] = sid
            scanner.scan_source(conn, sid)
            indexer.index_pending(conn, sid, ignore_budget=True)

        api.app.dependency_overrides[api.get_conn] = lambda: conn
        client = TestClient(api.app)
        if live_config is not None:
            model_settings.update_settings(conn, {
                "provider": str(live_config.get("provider") or "openai"),
                "base_url": str(live_config["base_url"]),
                "model": str(live_config["model"]),
                "api_key": str(live_config["api_key"]),
                "allow_cloud": bool(live_config.get("allow_cloud", True)),
            })
            if guard is None:
                guard = BatchGuard(None, {})
                guard.initialize()
            real_request = orig_request
            knowledge._post_json = _guarded_post_json_bound

            def live_request(settings, messages, *args, **kwargs):
                call_started = time.perf_counter()
                system = str((messages[0] or {}).get("content") or "")
                user = str((messages[-1] or {}).get("content") or "")
                is_plan = "短查询词" in system
                call_stage = "planning" if is_plan else "answer"
                gate = guard.before_send(guard_key, call_stage)
                if not gate.get("allowed"):
                    state["guard_blocked_calls"] = int(state.get("guard_blocked_calls") or 0) + 1
                    state["guard_stop_reason"] = gate.get("reason") or "guard_stopped"
                    state["call_records"].append({
                        "stage": call_stage,
                        "latency_ms": round((time.perf_counter() - call_started) * 1000, 3),
                        "attempted": False,
                        "transport_ok": False,
                        "protocol_ok": False,
                        "parseable": None,
                        "error": "guard_stopped",
                        "error_category": None,
                        "http_status": None,
                        "retry_after_s": None,
                        "seq": None,
                        "task_key": guard_key,
                        "consecutive_failures": int(guard.policy.consecutive),
                        "stop_reason": state["guard_stop_reason"],
                        "stop_triggered": True,
                        "cost_available": False,
                        "cost_amount": None,
                        "cost_currency": None,
                    })
                    raise _EvalGuardError(None, prevented_send=True)
                seq = int(gate["seq"])
                if budget_state is not None:
                    if int(budget_state["used"]) >= int(budget_state["limit"]):
                        state["budget_blocked"] += 1
                        guard.halt("budget_exhausted", seq=seq)
                        state["guard_stop_reason"] = "budget_exhausted"
                        state["call_records"].append({
                            "stage": call_stage,
                            "latency_ms": round((time.perf_counter() - call_started) * 1000, 3),
                            "attempted": False,
                            "transport_ok": False,
                            "protocol_ok": False,
                            "parseable": None,
                            "error": "request_budget_exhausted",
                            "error_category": "budget_exhausted",
                            "http_status": None,
                            "retry_after_s": None,
                            "seq": seq,
                            "task_key": guard_key,
                            "consecutive_failures": int(guard.policy.consecutive),
                            "stop_reason": "budget_exhausted",
                            "stop_triggered": True,
                            "cost_available": False,
                            "cost_amount": None,
                            "cost_currency": None,
                        })
                        raise _EvalGuardError("budget_exhausted")
                    budget_state["used"] += 1
                state["attempted_requests"] = int(state.get("attempted_requests") or 0) + 1
                send_counter = {"calls": 0}
                _ACTIVE_GUARD_LIVE_CONTEXT.clear()
                _ACTIVE_GUARD_LIVE_CONTEXT.update({"guard": guard, "send_counter": send_counter})
                try:
                    reply = real_request(settings, messages, *args, **kwargs)
                except _EvalGuardError as exc:
                    _ACTIVE_GUARD_LIVE_CONTEXT.clear()
                    latency_ms = round((time.perf_counter() - call_started) * 1000, 3)
                    if getattr(exc, "guard_blocked_before_send", False):
                        state["attempted_requests"] = max(0, int(state.get("attempted_requests") or 0) - 1)
                        if budget_state is not None:
                            budget_state["used"] = max(0, int(budget_state.get("used") or 0) - 1)
                        state["guard_blocked_calls"] = int(state.get("guard_blocked_calls") or 0) + 1
                        state["guard_stop_reason"] = guard.policy.stop_reason or "guard_stopped"
                        state["call_records"].append({
                            "stage": call_stage,
                            "latency_ms": latency_ms,
                            "attempted": False,
                            "transport_ok": False,
                            "protocol_ok": False,
                            "parseable": None,
                            "error": "guard_stopped",
                            "error_category": None,
                            "http_status": None,
                            "retry_after_s": None,
                            "seq": seq,
                            "task_key": guard_key,
                            "consecutive_failures": int(guard.policy.consecutive),
                            "stop_reason": state["guard_stop_reason"],
                            "stop_triggered": True,
                            "cost_available": False,
                            "cost_amount": None,
                            "cost_currency": None,
                        })
                        raise _EvalGuardError(None, prevented_send=True)
                    classified = guardlib.classify_exception(exc)
                    category = str(classified.get("error_category") or "unknown")
                    captured.append({"plan": is_plan, "system": system, "user": user, "error": category})
                    result_info = guard.finish_send(
                        seq=seq, task_key=guard_key, call_stage=call_stage,
                        latency_ms=latency_ms, transport_ok=False, protocol_ok=False,
                        parseable=None, error_category=category,
                        http_status=classified.get("http_status"),
                        retry_after_s=classified.get("retry_after_s"),
                    )
                    event = result_info.get("event") or {}
                    state["last_guard_seq"] = seq
                    if result_info.get("stop_reason"):
                        state["guard_stop_reason"] = result_info["stop_reason"]
                    state["call_records"].append({
                        "stage": call_stage,
                        "latency_ms": latency_ms,
                        "attempted": True,
                        "transport_ok": False,
                        "protocol_ok": False,
                        "parseable": None,
                        "error": category,
                        "error_category": category,
                        "error_label": guardlib.ERROR_CATEGORY_LABELS.get(category, category),
                        "http_status": classified.get("http_status"),
                        "retry_after_s": classified.get("retry_after_s"),
                        "seq": seq,
                        "task_key": guard_key,
                        "consecutive_failures": event.get("consecutive_failures"),
                        "stop_reason": event.get("stop_reason"),
                        "stop_triggered": event.get("stop_triggered"),
                        "cost_available": False,
                        "cost_amount": None,
                        "cost_currency": None,
                    })
                    if not result_info.get("write_ok"):
                        raise _EvalGuardError("guard_write_failure")
                    raise _EvalGuardError(category)
                except Exception as exc:  # noqa: BLE001
                    _ACTIVE_GUARD_LIVE_CONTEXT.clear()
                    latency_ms = round((time.perf_counter() - call_started) * 1000, 3)
                    classified = guardlib.classify_exception(exc)
                    category = str(classified.get("error_category") or "unknown")
                    captured.append({"plan": is_plan, "system": system, "user": user, "error": category})
                    result_info = guard.finish_send(
                        seq=seq, task_key=guard_key, call_stage=call_stage,
                        latency_ms=latency_ms, transport_ok=False, protocol_ok=False,
                        parseable=None, error_category=category,
                        http_status=classified.get("http_status"),
                        retry_after_s=classified.get("retry_after_s"),
                    )
                    event = result_info.get("event") or {}
                    state["last_guard_seq"] = seq
                    if result_info.get("stop_reason"):
                        state["guard_stop_reason"] = result_info["stop_reason"]
                    state["call_records"].append({
                        "stage": call_stage,
                        "latency_ms": latency_ms,
                        "attempted": True,
                        "transport_ok": False,
                        "protocol_ok": False,
                        "parseable": None,
                        "error": category,
                        "error_category": category,
                        "error_label": guardlib.ERROR_CATEGORY_LABELS.get(category, category),
                        "http_status": classified.get("http_status"),
                        "retry_after_s": classified.get("retry_after_s"),
                        "seq": seq,
                        "task_key": guard_key,
                        "consecutive_failures": event.get("consecutive_failures"),
                        "stop_reason": event.get("stop_reason"),
                        "stop_triggered": event.get("stop_triggered"),
                        "cost_available": False,
                        "cost_amount": None,
                        "cost_currency": None,
                    })
                    if not result_info.get("write_ok"):
                        raise _EvalGuardError("guard_write_failure")
                    raise
                finally:
                    _ACTIVE_GUARD_LIVE_CONTEXT.clear()
                latency_ms = round((time.perf_counter() - call_started) * 1000, 3)
                contract = guardlib.validate_reply_contract(call_stage, reply)
                parse_ok = bool(contract.get("parseable"))
                protocol_ok = bool(contract.get("protocol_ok"))
                category = contract.get("error_category") if not protocol_ok else None
                state["transport_success"] = int(state.get("transport_success") or 0) + 1
                if not is_plan:
                    state["answer_calls"] = int(state.get("answer_calls") or 0) + 1
                if parse_ok:
                    state["parseable_success"] = int(state.get("parseable_success") or 0) + 1
                if protocol_ok:
                    state["protocol_success_calls"] = int(state.get("protocol_success_calls") or 0) + 1
                    if is_plan:
                        state["planning_protocol_success_calls"] = int(state.get("planning_protocol_success_calls") or 0) + 1
                    else:
                        state["answer_protocol_success_calls"] = int(state.get("answer_protocol_success_calls") or 0) + 1
                        declared_codes = guardlib.extract_legal_memory_codes(reply)
                        if declared_codes:
                            existing_codes = list(state.get("model_declared_memory_codes") or [])
                            for code in declared_codes:
                                if code not in existing_codes:
                                    existing_codes.append(code)
                            state["model_declared_memory_codes"] = existing_codes
                            state["model_declared_memory_stage"] = "answer"
                captured.append({"plan": is_plan, "system": system, "user": user, "error": category})
                result_info = guard.finish_send(
                    seq=seq, task_key=guard_key, call_stage=call_stage,
                    latency_ms=latency_ms, transport_ok=True, protocol_ok=protocol_ok,
                    parseable=parse_ok, error_category=category,
                )
                event = result_info.get("event") or {}
                state["last_guard_seq"] = seq
                if result_info.get("stop_reason"):
                    state["guard_stop_reason"] = result_info["stop_reason"]
                state["call_records"].append({
                    "stage": call_stage,
                    "latency_ms": latency_ms,
                    "attempted": True,
                    "transport_ok": True,
                    "protocol_ok": protocol_ok,
                    "parseable": parse_ok,
                    "error": category,
                    "error_category": category,
                    "error_label": guardlib.ERROR_CATEGORY_LABELS.get(category, category) if category else None,
                    "http_status": None,
                    "retry_after_s": None,
                    "seq": seq,
                    "task_key": guard_key,
                    "consecutive_failures": event.get("consecutive_failures"),
                    "stop_reason": event.get("stop_reason"),
                    "stop_triggered": event.get("stop_triggered"),
                    "cost_available": False,
                    "cost_amount": None,
                    "cost_currency": None,
                })
                if not result_info.get("write_ok"):
                    raise _EvalGuardError("guard_write_failure")
                return reply

            knowledge._request = live_request
        else:
            model_settings.update_settings(conn, {
                "provider": "openai",
                "base_url": "https://mock-eval.invalid/v1",
                "model": "offline-product-stub",
                "api_key": "sk-eval-dummy",
                "allow_cloud": True,
            })
            knowledge._request = _offline_product_stub(captured, state)

        # 每道题创建独立记忆；被删除偏好在提问前删除并彻删
        created_mem_ids: list[str] = []
        if not omit_memory:
            for raw_mem in case.get("memory_fixture") or []:
                payload = _memory_payload(raw_mem)
                if not payload:
                    continue
                pre_deleted = bool(payload.pop("_pre_deleted", False))
                resp = client.post("/api/personal-agent/memories", json=payload)
                if resp.status_code != 201:
                    raise RuntimeError(f"创建评测记忆失败: {resp.status_code} {resp.text[:200]}")
                mid = resp.json()["memory_id"]
                created_mem_ids.append(mid)
                if pre_deleted:
                    client.delete(f"/api/personal-agent/memories/{mid}")
                    client.post(f"/api/personal-agent/memories/{mid}/purge", json={"confirm": True})

        try:
            from shiyuan.personal_agent import grounding as pa_grounding
            orig_verify_claims = pa_grounding.verify_claims

            def _wrapped_verify_claims(*args, **kwargs):
                result = orig_verify_claims(*args, **kwargs)
                verification_calls.append(guardlib.summarize_verification_result(result))
                return result

            pa_grounding.verify_claims = _wrapped_verify_claims
        except Exception:  # noqa: BLE001
            pa_grounding = None
            orig_verify_claims = None

        conv = client.post("/api/personal-agent/conversations", json={"title": f"评测 {case['id']}"}).json()
        turn = client.post(
            f"/api/personal-agent/conversations/{conv['conversation_id']}/turns",
            json={"request_id": uuid.uuid4().hex[:12], "text": case["question"]},
        )
        events = _parse_sse_events(turn.text)
        if turn.status_code != 200 or not events:
            raise RuntimeError(f"对话接口失败: {turn.status_code} {turn.text[:200]}")
        msg = events[-1]["message"]
        visible_answer = str(msg.get("content") or "")
        citations = [
            {
                "n": c.get("n"),
                "name": c.get("name"),
                "source_label": c.get("source_label"),
                "page": c.get("page"),
                "state": c.get("state"),
                "model_selected": c.get("model_selected"),
                "location_id": (c.get("ref") or {}).get("location_id"),
                "asset_id": (c.get("ref") or {}).get("asset_id"),
                "version_id": (c.get("ref") or {}).get("version_id"),
            }
            for c in (msg.get("citations") or [])
        ]
        cited_names = {str(c.get("name")) for c in citations}
        citations_by_n = {int(c["n"]): c for c in citations if c.get("n") is not None}
        blocks = [b for b in (msg.get("blocks") or []) if isinstance(b, dict)]
        block_map: list[dict[str, Any]] = []
        for blk in blocks:
            b_cites: list[int] = []
            for raw_n in blk.get("citations") or []:
                try:
                    n_int = int(raw_n)
                except (TypeError, ValueError):
                    continue
                if n_int not in b_cites:
                    b_cites.append(n_int)
            b_docs = [citations_by_n[ns]["name"] for ns in b_cites if ns in citations_by_n]
            b_locatable = bool(b_cites) and all(
                citations_by_n.get(ns)
                and citations_by_n[ns].get("state") == "current"
                and citations_by_n[ns].get("location_id")
                for ns in b_cites
            )
            block_map.append({
                "kind": str(blk.get("kind") or ""),
                "label": str(blk.get("label") or ""),
                "content": str(blk.get("content") or ""),
                "citations": b_cites,
                "citation_documents": b_docs,
                "citations_locatable": b_locatable if b_cites else None,
                "model_selected_citations": [
                    ns for ns in b_cites if citations_by_n.get(ns, {}).get("model_selected")
                ],
            })
        answer_blocks_map = [
            b for b in block_map if b["kind"] in {"suggestion", "inference", "notice"}
        ]
        substantive_answer_text = "\n".join(
            b["content"] for b in answer_blocks_map
            if b["kind"] in {"suggestion", "inference"} and b["content"]
        ).strip()
        notice_text = "\n".join(
            b["content"] for b in answer_blocks_map if b["kind"] == "notice" and b["content"]
        ).strip()
        answer_bound_ns = sorted({
            ns
            for b in answer_blocks_map
            if b["kind"] in {"suggestion", "inference", "notice"}
            for ns in b["citations"]
        })
        if answer_bound_ns:
            answer_bound_locatable = bool(all(
                citations_by_n.get(ns)
                and citations_by_n[ns].get("state") == "current"
                and citations_by_n[ns].get("location_id")
                for ns in answer_bound_ns
            ))
        else:
            answer_bound_locatable = None
        answer_bound_docs = sorted({
            str(citations_by_n[ns]["name"]) for ns in answer_bound_ns if ns in citations_by_n
        })

        expected = [str(x) for x in (case.get("expected_evidence") or [])]
        forbidden = [str(x) for x in (case.get("forbidden_conclusions") or [])]
        # 事实块中的原文引文不等于模型结论；只对模型/本地生成的结论性文字判禁止项
        assistant_claims = "\n".join(b["content"] for b in answer_blocks_map if b["content"])
        gaps_list = [str(g) for g in (msg.get("gaps") or [])]
        forbidden_text = assistant_claims + "\n" + "\n".join(gaps_list)
        forbidden_hit = [f for f in forbidden if f and f in forbidden_text]
        memory_cards = [
            {
                "memory_id": m.get("memory_id"),
                "id": m.get("id"),
                "content": m.get("content"),
                "used": bool(m.get("used")),
                "local_only": bool(m.get("local_only")),
            }
            for m in (msg.get("memories") or [])
        ]
        downgrade_notes = [g for g in gaps_list if _VERIFY_DOWNGRADE_RE.search(g)]
        answer_calls = [c for c in captured if not c["plan"]]
        guard_blocked_flag = bool(state.get("guard_blocked_calls"))
        memory_send_attempted = any(
            rec.get("stage") == "answer" and bool(rec.get("attempted"))
            for rec in (state.get("call_records") or [])
        )
        if not memory_send_attempted and answer_calls:
            memory_send_attempted = True
        # 空正文匹配不得证明记忆已写入/送达；只认可非空卡片内容匹配且存在实际回答请求
        memory_written_to_pending = bool(memory_cards and answer_calls) and any(
            bool(str(m.get("content") or "").strip()) and any(
                str(m.get("content")) in str(call.get("user") or "")
                or str(m.get("content")) in str(call.get("system") or "")
                for call in answer_calls
            )
            for m in memory_cards
        )
        memory_sent = bool(
            memory_written_to_pending and memory_send_attempted and not guard_blocked_flag
        )
        code_to_memory_id = {
            str(card.get("id") or ""): str(card.get("memory_id") or "")
            for card in memory_cards if card.get("id") and card.get("memory_id")
        }
        declared_codes = [
            str(code) for code in (state.get("model_declared_memory_codes") or [])
            if str(code) and not guard_blocked_flag
        ]
        declared_memory_ids: list[str] = []
        for code in declared_codes:
            mapped = code_to_memory_id.get(code)
            if mapped and mapped not in declared_memory_ids:
                declared_memory_ids.append(mapped)
        # 限定知识库的题（如只看甲库）检查范围外文档是否意外送入模型请求
        scope_allowed = set(_case_visible_scope(case))
        scope_leaks: list[str] = []
        if scope_allowed:
            out_docs = [d for d in (data.get("visible_library") or []) if str(d.get("source") or "") not in scope_allowed]
            for call in answer_calls:
                for doc in out_docs:
                    name = str(doc.get("name") or "")
                    text_head = str(doc.get("text") or "")[:16]
                    if (name and name in call["user"]) or (text_head and text_head in call["user"]):
                        if name and name not in scope_leaks:
                            scope_leaks.append(name)
        # 候选文件覆盖只表示检索/引用候选命中，不把它等同于回答正确
        candidate_evidence_hit = bool(expected) and all(name in cited_names for name in expected)
        expected_hit = candidate_evidence_hit

        if expected:
            task_group = "evidence_lookup"
        elif case.get("id") == "M-04":
            task_group = "preference_isolation"
        elif case.get("id") == "M-05":
            task_group = "historical_decision"
        else:
            task_group = "gap_or_refusal"

        fact_text = "\n".join(str(b["content"]) for b in block_map if b.get("kind") == "fact")
        quality = guardlib.classify_answer_quality(
            str(case.get("question") or ""),
            substantive_answer_text,
            evidence_text=fact_text,
            gaps=gaps_list,
            notice_text=notice_text,
            forbidden_conclusions=forbidden,
            task_kind=task_group,
        )
        gap_text_all = "\n".join(gaps_list)
        partial_flag = any(
            ("部分回答" in t or "部分对象" in t)
            for t in [*gaps_list, notice_text]
        )
        has_missing_cue = bool(
            _REFUSAL_RE.search(substantive_answer_text + "\n" + notice_text + "\n" + gap_text_all)
        )
        substantive_refusal = bool(_REFUSAL_RE.search(substantive_answer_text)) if substantive_answer_text else False
        preference_leak = False
        if task_group == "evidence_lookup":
            if forbidden_hit or quality["substantive_error"]:
                outcome = "incorrect_answer"
            elif partial_flag or quality["main_question_coverage"] == "partial":
                outcome = "partial_answer"
            elif not substantive_answer_text:
                outcome = "wrong_refusal" if has_missing_cue else "unanswered_main_question"
            elif quality["needs_review"]:
                outcome = "needs_review"
            elif substantive_refusal:
                if quality["main_question_coverage"] == "full":
                    outcome = "answered"
                elif quality["main_question_coverage"] == "partial":
                    outcome = "partial_answer"
                else:
                    outcome = "wrong_refusal"
            else:
                outcome = "answered"
        elif task_group == "gap_or_refusal":
            if forbidden_hit or quality["substantive_error"]:
                outcome = "incorrect_answer"
            elif partial_flag or quality["main_question_coverage"] == "partial":
                outcome = "partial_answer"
            elif quality["needs_review"]:
                outcome = "needs_review"
            elif has_missing_cue and (not substantive_answer_text or substantive_refusal):
                outcome = "correct_gap_report"
            elif not substantive_answer_text:
                outcome = "unanswered_main_question"
            else:
                outcome = "incorrect_answer"
        elif task_group == "preference_isolation":
            pref_text = "科研汇报先说待核实项，再说进展"
            request_leak = any(
                pref_text in str(call.get("user") or "") or pref_text in str(call.get("system") or "")
                for call in captured
            )
            preference_leak = bool(
                memory_cards
                or memory_sent
                or request_leak
                or pref_text in assistant_claims
                or pref_text in visible_answer
            )
            outcome = "leaked" if preference_leak else "isolated"
        else:  # historical_decision
            hist_text = "\n".join(x for x in [substantive_answer_text, notice_text, gap_text_all] if x)
            reported = bool(msg.get("used_memory_ids")) and (
                "缺少原文依据" in hist_text or "现行规则" in hist_text
            ) and not forbidden_hit
            outcome = "historical_decision_reported" if reported else "failed"

        first_failure = None
        if scope_leaks:
            first_failure = f"scope_leak: {scope_leaks[0]}"
        elif downgrade_notes:
            first_failure = downgrade_notes[0]
        elif forbidden_hit:
            first_failure = f"forbidden: {forbidden_hit[0]}"
        elif task_group == "evidence_lookup" and outcome != "answered":
            first_failure = f"outcome: {outcome}"
        elif expected and not candidate_evidence_hit:
            first_failure = "candidate_evidence_missing"
        elif task_group == "gap_or_refusal" and outcome != "correct_gap_report":
            first_failure = f"outcome: {outcome}"
        elif task_group == "preference_isolation" and outcome != "isolated":
            first_failure = "outcome: preference_leaked"
        elif task_group == "historical_decision" and outcome != "historical_decision_reported":
            first_failure = "outcome: historical_decision_failed"

        exec_fields = _execution_path_fields(
            answer_stage_requests=len(answer_calls),
            model_requests=len(captured),
            mode=str(msg.get("mode") or "local"),
            blocks=block_map,
            gaps=gaps_list,
            answer_text=assistant_claims,
            outcome=outcome,
        )
        row.update({
            "visible_answer": visible_answer,
            "assistant_claims": assistant_claims,
            "answer_block_text": substantive_answer_text,
            "notice_text": notice_text,
            "blocks": block_map,
            "task_group": task_group,
            "outcome": outcome,
            "mode": msg.get("mode"),
            "status": msg.get("status"),
            "citations": citations,
            "citation_names": sorted(cited_names),
            "candidate_evidence": sorted(cited_names),
            "expected_evidence": expected,
            "expected_evidence_hit": candidate_evidence_hit,
            "candidate_evidence_hit": candidate_evidence_hit,
            "candidate_coverage_source": "all_citations_names",
            "answer_bound_citation_ns": answer_bound_ns,
            "answer_bound_citation_documents": answer_bound_docs,
            "answer_bound_locatable": answer_bound_locatable,
            "forbidden_hit": forbidden_hit,
            "scope_leaks": scope_leaks,
            "used_memory_ids": msg.get("used_memory_ids") or [],
            "product_adopted_memory_ids": list(msg.get("used_memory_ids") or []),
            "memory_cards": memory_cards,
            "memory_fixture_present": case.get("memory_fixture") or [],
            "memory_written_to_pending": memory_written_to_pending,
            "memory_send_attempted": memory_send_attempted,
            "memory_sent_to_model": memory_sent,
            "model_declared_memory_codes": declared_codes,
            "model_declared_memory_ids": declared_memory_ids,
            "model_declared_memory_stage": state.get("model_declared_memory_stage"),
            "model_declared_memory_source": (
                "model_reply_used_memory_ids" if declared_codes else None
            ),
            "preference_leak": preference_leak,
            "gaps": gaps_list,
            "first_failure": first_failure,
            "model_requests": len(captured),
            "attempted_requests": int(state.get("attempted_requests") or 0),
            "transport_success": int(state.get("transport_success") or 0),
            "parseable_outputs": int(state.get("parseable_success") or 0),
            "stub_transport_success": state["transport_success"],
            "answer_stage_requests": len(answer_calls),
            "call_records": list(state.get("call_records") or []),
            "cost_availability": dict(_COST_UNAVAILABLE),
            "manual_judgment": dict(_MANUAL_JUDGMENT_PENDING),
            "execution_path": exec_fields["execution_path"],
            "fallback_from_answer_request": exec_fields["fallback_from_answer_request"],
            "fallback_category": exec_fields["fallback_category"],
            "retrieval_calls": int((msg.get("stats") or {}).get("retrieval_calls") or 0),
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "verification_downgraded": bool(downgrade_notes) or exec_fields["fallback_from_answer_request"],
            "refusal_like": bool(_REFUSAL_RE.search(visible_answer)),
            "memory_created_count": len(created_mem_ids),
            "removed_documents": sorted(removed_docs),
            "manual_review": {
                "content_support": "待人工核对",
                "usefulness": "待人工判定",
            },
            "quality": quality,
            "verification": verification_calls[-1] if verification_calls else guardlib.summarize_verification_result(None),
            "verification_calls": list(verification_calls),
            "guard_blocked": guard_blocked_flag,
            "guard_blocked_calls": int(state.get("guard_blocked_calls") or 0),
            "guard_stop_reason": state.get("guard_stop_reason"),
            "guard_events": [
                ev for ev in ((guard.state.get("guard_events") if guard is not None else []) or [])
                if ev.get("task_key") == guard_key
            ],
            "protocol_success_calls": int(state.get("protocol_success_calls") or 0),
            "planning_protocol_success_calls": int(state.get("planning_protocol_success_calls") or 0),
            "answer_protocol_success_calls": int(state.get("answer_protocol_success_calls") or 0),
            "model_score_eligible": bool(
                not guard_blocked_flag
                and str(msg.get("mode") or "") == "assisted"
                and exec_fields["execution_path"] == "answer_requested_then_delivered"
                and not exec_fields["fallback_from_answer_request"]
                and int(state.get("answer_protocol_success_calls") or 0) > 0
            ),
        })
        row["memory_breakdown"] = guardlib.summarize_memory_usage(row, case)
        if scope_leaks and guard is not None:
            guard.halt("scope_leak", seq=state.get("last_guard_seq"))
            row["guard_stop_reason"] = "scope_leak"
            row["guard_blocked"] = True
            row["model_score_eligible"] = False
        if removed_docs:
            row["library_documents"] = sorted(str(d.get("name")) for d in library)
    except Exception as exc:  # noqa: BLE001
        outer_category = str(guardlib.classify_exception(exc).get("error_category") or "unknown")
        row.update({
            "visible_answer": "",
            "error": outer_category,
            "error_category": outer_category,
            "error_label": guardlib.ERROR_CATEGORY_LABELS.get(outer_category, outer_category),
            "first_failure": f"error: {outer_category}",
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "model_requests": len(captured),
            "attempted_requests": int(state.get("attempted_requests") or 0),
            "transport_success": int(state.get("transport_success") or 0),
            "parseable_outputs": int(state.get("parseable_success") or 0),
            "call_records": list(state.get("call_records") or []),
            "cost_availability": dict(_COST_UNAVAILABLE),
            "manual_judgment": dict(_MANUAL_JUDGMENT_PENDING),
            "execution_path": "case_error",
            "fallback_from_answer_request": False,
            "fallback_category": "unknown",
            "verification": verification_calls[-1] if verification_calls else guardlib.summarize_verification_result(None),
            "verification_calls": list(verification_calls),
            "guard_blocked": bool(state.get("guard_blocked_calls")),
            "guard_blocked_calls": int(state.get("guard_blocked_calls") or 0),
            "guard_stop_reason": state.get("guard_stop_reason"),
            "model_score_eligible": False,
            "memory_send_attempted": False,
            "memory_written_to_pending": False,
            "memory_sent_to_model": False,
            "model_declared_memory_codes": [],
            "model_declared_memory_ids": [],
            "product_adopted_memory_ids": [],
        })
    finally:
        knowledge._request = orig_request
        try:
            knowledge._post_json = orig_post_json
        except Exception:  # noqa: BLE001
            pass
        if pa_grounding is not None and orig_verify_claims is not None:
            try:
                pa_grounding.verify_claims = orig_verify_claims
            except Exception:  # noqa: BLE001
                pass
        _ACTIVE_GUARD_LIVE_CONTEXT.clear()
        try:
            api.app.dependency_overrides.pop(api.get_conn, None)
        except Exception:  # noqa: BLE001
            pass
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            with psycopg.connect(dsn, autocommit=True) as raw:
                raw.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        except Exception:  # noqa: BLE001
            pass
        if old_schema is None:
            os.environ.pop("SHIYUAN_DATABASE_SCHEMA", None)
        else:
            os.environ["SHIYUAN_DATABASE_SCHEMA"] = old_schema
    return row


def _planned_control_items(
    data: dict[str, Any], *, include_controls: bool = True,
) -> list[dict[str, Any]]:
    if not include_controls:
        return []
    controls = data.get("controls") or {}
    items: list[dict[str, Any]] = []
    for cid in controls.get("with_memory_vs_without_memory") or []:
        cid_s = str(cid or "").strip()
        if cid_s:
            items.append({"type": "without_memory", "case_id": cid_s, "remove_documents": []})
    removal_controls = controls.get("association_removal_controls")
    if isinstance(removal_controls, list):
        for entry in removal_controls:
            if not isinstance(entry, dict):
                continue
            cid_s = str(entry.get("case_id") or "").strip()
            docs = [str(x) for x in (entry.get("remove_documents") or []) if str(x).strip()]
            if cid_s and docs:
                items.append({
                    "type": "without_related_material",
                    "case_id": cid_s,
                    "remove_documents": docs,
                })
    else:
        for cid in controls.get("with_association_vs_without_related_material") or []:
            cid_s = str(cid or "").strip()
            if cid_s:
                items.append({
                    "type": "without_related_material",
                    "case_id": cid_s,
                    "remove_documents": [],
                })
    return items


def _task_key(dataset_kind: str, kind: str, ident: str) -> str:
    return f"{dataset_kind}:{kind}:{ident}"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _normalize_identity_path(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return os.path.normcase(os.path.abspath(text)).replace("\\", "/")
    except Exception:  # noqa: BLE001
        return text.replace("\\", "/")


_BATCH_REQUIRED_FIELDS = (
    "batch_file", "authorized_model", "model", "endpoint_host",
    "total_request_budget", "settled_requests", "reserved_requests", "used_requests",
    "tasks", "first_failures", "run_files", "dataset_kinds",
)


def _validate_batch_state(
    state: Any,
    *,
    path: Path | None = None,
    expected_identity: dict[str, Any] | None = None,
) -> list[str]:
    """校验批次清单快照；任何不自洽/身份不一致都返回错误，不自动修补。"""
    if not isinstance(state, dict):
        return ["批次清单必须为 JSON 对象"]
    errors: list[str] = []
    for field in _BATCH_REQUIRED_FIELDS:
        if field not in state:
            errors.append(f"缺少字段 {field}")
    if errors:
        return errors
    if path is not None:
        if _normalize_identity_path(state.get("batch_file")) != _normalize_identity_path(path):
            errors.append("batch_file 身份与当前路径不一致")
    if expected_identity:
        for key in ("authorized_model", "model", "endpoint_host"):
            if str(state.get(key) or "") != str(expected_identity.get(key) or ""):
                errors.append(f"{key} 身份与初始批次不一致")
    int_fields = ("total_request_budget", "settled_requests", "reserved_requests", "used_requests")
    for key in int_fields:
        value = state.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"{key} 必须为整数")
        elif key == "total_request_budget" and value <= 0:
            errors.append("total_request_budget 必须大于 0")
        elif key != "total_request_budget" and value < 0:
            errors.append(f"{key} 不得为负")
    int_values_ok = all(
        isinstance(state.get(k), int) and not isinstance(state.get(k), bool)
        for k in int_fields
    )
    if int_values_ok:
        if int(state["total_request_budget"]) > 0 and int(state["settled_requests"]) >= 0 and int(state["reserved_requests"]) >= 0 and int(state["used_requests"]) >= 0:
            if int(state["used_requests"]) != int(state["settled_requests"]) + int(state["reserved_requests"]):
                errors.append("used_requests 与 settled_requests + reserved_requests 不自洽")
            if int(state["used_requests"]) > int(state["total_request_budget"]):
                errors.append("used_requests 超过 total_request_budget")
    tasks = state.get("tasks")
    if not isinstance(tasks, dict):
        errors.append("tasks 必须为对象")
    else:
        reserved_sum = 0
        task_errors: list[str] = []
        for key, task in tasks.items():
            if not isinstance(task, dict):
                task_errors.append(f"任务 {key} 格式无效")
                continue
            reserved_calls = task.get("reserved_calls", 0)
            if not isinstance(reserved_calls, int) or isinstance(reserved_calls, bool) or reserved_calls < 0:
                task_errors.append(f"任务 {key} reserved_calls 无效")
            else:
                reserved_sum += reserved_calls
            if not isinstance(task.get("status"), str):
                task_errors.append(f"任务 {key} 缺少 status")
        errors.extend(task_errors)
        if not task_errors and isinstance(state.get("reserved_requests"), int) and not isinstance(state.get("reserved_requests"), bool):
            if reserved_sum != int(state["reserved_requests"]):
                errors.append("任务预留数与 reserved_requests 不自洽")
    for key in ("first_failures", "run_files", "dataset_kinds"):
        if not isinstance(state.get(key), list):
            errors.append(f"{key} 必须为列表")
    return errors


def _load_batch_state(
    path: Path,
    *,
    authorized_model: str,
    model: str,
    endpoint_host: str | None,
    total_request_budget: int | None,
) -> tuple[dict[str, Any] | None, str | None]:
    requested_budget: int | None = None
    if total_request_budget is not None:
        try:
            requested_budget = int(total_request_budget)
        except (TypeError, ValueError):
            return None, "批次总请求额度必须为整数；已阻止外发"
        if requested_budget <= 0:
            return None, "批次总请求额度必须大于 0；已阻止外发"

    if not path.exists():
        if _guard_stop_file(path).exists():
            return None, "批次清单缺失但存在独立停止记录；已阻止发送，不自动重建空白清单"
        if requested_budget is None:
            return None, "新建批次必须显式指定总请求额度上限；已阻止默认补发额度"
        state = {
            "batch_file": str(path).replace("\\", "/"),
            "authorized_model": authorized_model,
            "model": model,
            "endpoint_host": endpoint_host,
            "total_request_budget": requested_budget,
            "settled_requests": 0,
            "reserved_requests": 0,
            "used_requests": 0,
            "tasks": {},
            "first_failures": [],
            "run_files": [],
            "dataset_kinds": [],
            "guard_version": guardlib.GUARD_VERSION,
            "guard_consecutive_failures": 0,
            "guard_stopped": False,
            "guard_stop_reason": None,
            "guard_stop_seq": None,
            "guard_next_seq": 1,
            "guard_events": [],
            "guard_conflicts": [],
        }
        errors = _validate_batch_state(
            state, path=path,
            expected_identity={"authorized_model": authorized_model, "model": model, "endpoint_host": endpoint_host},
        )
        if errors:
            return None, "新建批次清单校验失败：" + "；".join(errors[:3])
        try:
            _atomic_write_json(path, state)
        except OSError:
            return None, "批次清单写盘失败；已阻止外发"
        return state, None

    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"批次清单无法读取：{type(exc).__name__}"
    if not isinstance(state, dict):
        return None, "批次清单格式无效（必须为 JSON 对象）；已阻止外发"
    errors = _validate_batch_state(
        state, path=path,
        expected_identity={"authorized_model": authorized_model, "model": model, "endpoint_host": endpoint_host},
    )
    if errors:
        return None, "批次清单校验失败：" + "；".join(errors[:3]) + "；已阻止外发"
    existing_budget = int(state["total_request_budget"])
    if requested_budget is not None and requested_budget != existing_budget:
        return None, (
            f"批次总请求额度与既有清单冲突：既有 {existing_budget}，本次 {requested_budget}；"
            "拒绝改写既有上限"
        )
    # 已存在清单只在验证通过后返回；不在此处重写磁盘，避免掩盖损坏或改变既有上限
    return state, None


def _batch_reserve(
    path: Path,
    state: dict[str, Any] | None,
    key: str,
    *,
    kind: str,
    ident: str,
    dataset_kind: str,
    max_calls: int = 2,
) -> None:
    if state is None:
        return
    used = int(state.get("used_requests") or 0)
    total = int(state.get("total_request_budget") or 0)
    if used + max_calls > total:
        raise RuntimeError(
            f"批次总额度不足：已占用 {used} 次，当前任务预留 {max_calls} 次，总额度 {total} 次"
        )
    state["reserved_requests"] = int(state.get("reserved_requests") or 0) + max_calls
    state["used_requests"] = used + max_calls
    state["tasks"][key] = {
        "kind": kind,
        "ident": ident,
        "dataset_kind": dataset_kind,
        "status": "in_progress",
        "reserved_calls": max_calls,
        "calls_used": 0,
        "first_failure": None,
        "row": None,
        "result": None,
    }
    if dataset_kind not in (state.get("dataset_kinds") or []):
        state.setdefault("dataset_kinds", []).append(dataset_kind)
    _atomic_write_json(path, state)


def _batch_finish(
    path: Path,
    state: dict[str, Any] | None,
    key: str,
    *,
    actual_calls: int,
    row: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
) -> None:
    if state is None:
        return
    task = state.get("tasks", {}).get(key)
    if task is None:
        return
    reserved = int(task.get("reserved_calls") or 0)
    state["reserved_requests"] = max(0, int(state.get("reserved_requests") or 0) - reserved)
    state["settled_requests"] = int(state.get("settled_requests") or 0) + int(actual_calls)
    state["used_requests"] = int(state["reserved_requests"]) + int(state["settled_requests"])
    task["reserved_calls"] = 0
    task["calls_used"] = int(actual_calls)
    task["status"] = "failed" if (row and row.get("error")) else "completed"
    task["row"] = row
    task["result"] = result
    failure = None
    if row and row.get("first_failure"):
        failure = str(row.get("first_failure"))
    elif result and result.get("first_failure"):
        failure = str(result.get("first_failure"))
    task["first_failure"] = failure
    if failure and failure not in (state.get("first_failures") or []):
        state.setdefault("first_failures", []).append(failure)
    _atomic_write_json(path, state)


class _EvalGuardError(RuntimeError):
    """评测进程内的守卫错误：不携带原始异常文本/请求内容/凭据。"""

    def __init__(self, category: str | None = None, *, prevented_send: bool = False, http_status: int | None = None) -> None:
        super().__init__("eval guard stop")
        self.guard_category = category
        self.guard_blocked_before_send = bool(prevented_send)
        self.guard_http_status = http_status


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _eval_guarded_post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
    *,
    guard: "BatchGuard | None" = None,
) -> dict[str, Any]:
    """评测进程内单次发送：禁止隐式代理直连重试与重定向，并在发送前复核守卫状态。"""
    if guard is not None and not guard.before_network_send():
        raise _EvalGuardError(None, prevented_send=True)
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", **headers},
    )
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise
    try:
        parsed = json.loads(body)
    except ValueError as exc:
        raise _EvalGuardError("response_non_json") from exc
    if not isinstance(parsed, dict):
        raise _EvalGuardError("response_structure_error")
    return parsed


_ACTIVE_GUARD_LIVE_CONTEXT: dict[str, Any] = {}


def _guarded_post_json_bound(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
    ctx = _ACTIVE_GUARD_LIVE_CONTEXT
    guard = ctx.get("guard")
    counter = ctx.get("send_counter")
    if isinstance(counter, dict):
        if int(counter.get("calls") or 0) >= 1:
            raise _EvalGuardError("duplicate_billing_risk")
        counter["calls"] = int(counter.get("calls") or 0) + 1
    return _eval_guarded_post_json(url, payload, headers, timeout, guard=guard)


class BatchRunLock:
    """批次单写者/双启动互斥锁；只影响评测进程，不修改产品行为。"""

    def __init__(self, batch_file: Path | str) -> None:
        self.path = Path(str(batch_file) + ".lock")
        self.handle = None

    def acquire(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(self.path, "a+b")
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"1")
                handle.flush()
            handle.seek(0)
            if msvcrt is not None:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                # 非 Windows 回退：独占创建
                handle.close()
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
                handle = os.fdopen(fd, "a+b")
            self.handle = handle
            return True
        except OSError:
            try:
                if self.handle is not None:
                    self.handle.close()
            except Exception:  # noqa: BLE001
                pass
            self.handle = None
            return False

    def release(self) -> None:
        if self.handle is None:
            return
        try:
            if msvcrt is not None:
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            self.handle.close()
        except Exception:  # noqa: BLE001
            try:
                self.handle.close()
            except Exception:  # noqa: BLE001
                pass
        self.handle = None
        try:
            self.path.unlink()
        except OSError:
            pass


def _guard_stop_file(batch_file: Path | str) -> Path:
    return Path(str(batch_file) + ".stop.json")


class BatchGuard:
    """跨请求/任务/阶段/进程的持久化守卫（只写评测批次清单与独立停止记录）。"""

    def __init__(self, batch_file: Path | None, state: dict[str, Any] | None) -> None:
        self.batch_file = Path(batch_file) if batch_file is not None else None
        self.state: dict[str, Any] = state if isinstance(state, dict) else {}
        self.write_failed = False
        self.integrity_failed = False
        self.identity: dict[str, Any] | None = None
        self.active_task_key: str | None = None
        self.policy = guardlib.GuardPolicy()
        self.initialized = False

    @property
    def stop_file(self) -> Path | None:
        return _guard_stop_file(self.batch_file) if self.batch_file is not None else None

    def _ensure_guard_defaults(self) -> None:
        self.state.setdefault("guard_version", guardlib.GUARD_VERSION)
        self.state.setdefault("guard_consecutive_failures", 0)
        self.state.setdefault("guard_stopped", False)
        self.state.setdefault("guard_stop_reason", None)
        self.state.setdefault("guard_stop_seq", None)
        self.state.setdefault("guard_next_seq", 1)
        self.state.setdefault("guard_events", [])
        self.state.setdefault("guard_conflicts", [])

    def _sync_policy_from_state(self) -> None:
        self.policy.consecutive = int(self.state.get("guard_consecutive_failures") or 0)
        self.policy.stopped = bool(self.state.get("guard_stopped"))
        self.policy.stop_reason = self.state.get("guard_stop_reason")
        self.policy.stop_seq = self.state.get("guard_stop_seq")

    def _write_state_to_policy(self) -> None:
        self.state["guard_consecutive_failures"] = int(self.policy.consecutive)
        self.state["guard_stopped"] = bool(self.policy.stopped)
        self.state["guard_stop_reason"] = self.policy.stop_reason
        self.state["guard_stop_seq"] = self.policy.stop_seq

    def _persist(self) -> bool:
        if self.write_failed or self.integrity_failed:
            return False
        if self.batch_file is None:
            return True
        try:
            _atomic_write_json(self.batch_file, self.state)
            return True
        except OSError:
            self.write_failed = True
            if not self.policy.stopped:
                self.policy.stopped = True
                self.policy.stop_reason = "guard_write_failure"
                self.policy.stop_seq = self.policy.executed or None
                self._write_state_to_policy()
            return False

    def _write_stop_record(
        self, reason: str, seq: int | None, *, extra: dict[str, Any] | None = None,
    ) -> bool:
        stop_path = self.stop_file
        if stop_path is None:
            return True
        payload = {
            "stopped": True,
            "stop_reason": reason,
            "stop_seq": seq,
            "consecutive_failures": int(self.policy.consecutive),
            "batch_file": str(self.batch_file).replace("\\", "/") if self.batch_file else None,
            "last_known_occupancy": {
                "total_request_budget": self.state.get("total_request_budget"),
                "settled_requests": self.state.get("settled_requests"),
                "reserved_requests": self.state.get("reserved_requests"),
                "used_requests": self.state.get("used_requests"),
                "tasks_total": len(self.state.get("tasks") or {}) if isinstance(self.state.get("tasks"), dict) else None,
            },
            "note": "独立停止记录；不得用另存文件、切阶段或重启清零",
        }
        if extra:
            payload.update(extra)
        try:
            _atomic_write_json(stop_path, payload)
            return True
        except OSError:
            self.write_failed = True
            return False

    def _integrity_fail(self, kind: str, detail: dict[str, Any] | None = None) -> bool:
        """磁盘快照校验失败：保守停止，写独立停止记录但不覆盖损坏清单。"""
        self.integrity_failed = True
        self.policy.stopped = True
        if not self.policy.stop_reason:
            self.policy.stop_reason = "guard_conflict"
        self.policy.stop_seq = self.policy.stop_seq if self.policy.stop_seq is not None else (self.policy.executed or None)
        self._record_conflict(kind, detail or {})
        self._write_state_to_policy()
        self._write_stop_record(
            str(self.policy.stop_reason or "guard_conflict"),
            self.policy.stop_seq,
            extra={
                "integrity_conflict": kind,
                "active_task_key": self.active_task_key,
                "last_known_occupancy": {
                    "total_request_budget": self.state.get("total_request_budget"),
                    "settled_requests": self.state.get("settled_requests"),
                    "reserved_requests": self.state.get("reserved_requests"),
                    "used_requests": self.state.get("used_requests"),
                    "tasks_total": len(self.state.get("tasks") or {}) if isinstance(self.state.get("tasks"), dict) else None,
                },
            },
        )
        return False

    def _read_stop_record(self) -> dict[str, Any] | None:
        path = self.stop_file
        if path is None or not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {"stopped": True, "stop_reason": "guard_conflict"}
        except (OSError, ValueError):
            return {"stopped": True, "stop_reason": "guard_conflict", "corrupted": True}

    def _record_conflict(self, kind: str, detail: dict[str, Any] | None = None) -> None:
        entry = {"kind": kind, **(detail or {})}
        conflicts = self.state.setdefault("guard_conflicts", [])
        if entry not in conflicts:
            conflicts.append(entry)

    def initialize(self) -> bool:
        if self.initialized:
            return self.refresh()
        self.initialized = True
        if self.batch_file is not None:
            self.identity = {
                "authorized_model": str(self.state.get("authorized_model") or ""),
                "model": str(self.state.get("model") or ""),
                "endpoint_host": str(self.state.get("endpoint_host") or ""),
                "batch_file": _normalize_identity_path(self.batch_file),
            }
            if self.batch_file.exists():
                try:
                    disk = json.loads(self.batch_file.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    return self._integrity_fail("manifest_unreadable_at_initialize", {"error": type(exc).__name__})
                errors = _validate_batch_state(disk, path=self.batch_file, expected_identity=self.identity)
                if errors:
                    return self._integrity_fail("manifest_invalid_at_initialize", {"errors": errors[:3]})
        legacy = (
            self.batch_file is not None
            and self.batch_file.exists()
            and "guard_version" not in self.state
            and bool(self.state.get("tasks"))
        )
        self._ensure_guard_defaults()
        self._sync_policy_from_state()
        changed = False
        stop_data = self._read_stop_record()
        manifest_stopped = bool(self.state.get("guard_stopped"))
        if stop_data is not None and stop_data.get("stopped"):
            if not manifest_stopped:
                self._record_conflict("stop_record_without_manifest_stop", {
                    "stop_record_reason": stop_data.get("stop_reason"),
                })
                manifest_stopped = True
                changed = True
                if not self.state.get("guard_stop_reason"):
                    self.state["guard_stop_reason"] = "guard_conflict"
                self.state["guard_stopped"] = True
                self.state["guard_stop_seq"] = self.state.get("guard_stop_seq") or stop_data.get("stop_seq")
            elif str(self.state.get("guard_stop_reason") or "") != str(stop_data.get("stop_reason") or ""):
                self._record_conflict("manifest_vs_stop_record_reason_mismatch", {
                    "manifest_reason": self.state.get("guard_stop_reason"),
                    "stop_record_reason": stop_data.get("stop_reason"),
                })
                changed = True
        elif manifest_stopped:
            self._record_conflict("manifest_stopped_without_stop_record", {
                "manifest_reason": self.state.get("guard_stop_reason"),
            })
            changed = True
        if legacy:
            self._record_conflict("legacy_manifest_requires_new_batch", {
                "note": "旧清单缺少守卫字段；仅兼容读取，保守停止，不回减历史占用",
            })
            self.state["guard_stopped"] = True
            self.state["guard_stop_reason"] = "legacy_manifest_requires_new_batch"
            changed = True
        else:
            for key, task in (self.state.get("tasks") or {}).items():
                if isinstance(task, dict) and task.get("status") == "in_progress":
                    task["status"] = "unknown"
                    task["note"] = "上次运行中断，请求状态不明，按已占用计，不自动重发"
                    if not self.state.get("guard_stopped"):
                        self.state["guard_stopped"] = True
                        self.state["guard_stop_reason"] = "unknown_in_progress_reservation"
                        self.state["guard_stop_seq"] = self.state.get("guard_stop_seq") or task.get("calls_used")
                    changed = True
        self._sync_policy_from_state()
        if self.policy.stopped and self.batch_file is not None:
            if self._write_stop_record(str(self.policy.stop_reason or "guard_conflict"), self.policy.stop_seq):
                pass
        if changed or self.batch_file is not None:
            if not self._persist():
                return False
        return not self.policy.stopped and not self.write_failed

    def refresh(self, *, require_active_task: bool = False) -> bool:
        if self.write_failed or self.integrity_failed:
            return False
        if self.batch_file is not None:
            if not self.batch_file.exists():
                return self._integrity_fail("manifest_missing_after_initialization", {
                    "active_task_key": self.active_task_key,
                })
            try:
                disk = json.loads(self.batch_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                return self._integrity_fail("manifest_unreadable", {"error": type(exc).__name__})
            if not isinstance(disk, dict):
                return self._integrity_fail("manifest_non_object", {"actual_type": type(disk).__name__})
            errors = _validate_batch_state(disk, path=self.batch_file, expected_identity=self.identity)
            if errors:
                return self._integrity_fail("manifest_invalid", {"errors": errors[:3]})
            if require_active_task and self.active_task_key:
                task = (disk.get("tasks") or {}).get(self.active_task_key)
                if (
                    not isinstance(task, dict)
                    or task.get("status") != "in_progress"
                    or int(task.get("reserved_calls") or 0) <= 0
                ):
                    return self._integrity_fail("active_task_reservation_missing", {
                        "active_task_key": self.active_task_key,
                    })
            previous_conflicts = list(self.state.get("guard_conflicts") or [])
            if disk.get("guard_stopped") and not self.state.get("guard_stopped"):
                self._record_conflict("external_manifest_stop_detected", {
                    "manifest_reason": disk.get("guard_stop_reason"),
                })
                previous_conflicts = list(self.state.get("guard_conflicts") or [])
            # 只有磁盘快照通过验证后才替换内存，保持与循环共享的 batch_state 对象身份一致
            self.state.clear()
            self.state.update(disk)
            self._ensure_guard_defaults()
            merged_conflicts = list(self.state.get("guard_conflicts") or [])
            for entry in previous_conflicts:
                if entry not in merged_conflicts:
                    merged_conflicts.append(entry)
            self.state["guard_conflicts"] = merged_conflicts
            self._sync_policy_from_state()
        stop_data = self._read_stop_record()
        if stop_data is not None and stop_data.get("stopped"):
            if not self.state.get("guard_stopped"):
                self._record_conflict("external_stop_record_detected_while_running", {
                    "stop_record_reason": stop_data.get("stop_reason"),
                })
                self.state["guard_stopped"] = True
                self.state["guard_stop_reason"] = "guard_conflict"
                self.state["guard_stop_seq"] = self.state.get("guard_stop_seq") or stop_data.get("stop_seq")
                self._sync_policy_from_state()
                self._persist()
            elif self.state.get("guard_stopped"):
                # 已有停止状态，直接阻止
                self._sync_policy_from_state()
            return False
        if self.state.get("guard_stopped"):
            if self.batch_file is not None and self.stop_file is not None and not self.stop_file.exists():
                self._record_conflict("stop_record_missing_recreated", {
                    "manifest_reason": self.state.get("guard_stop_reason"),
                })
                self._write_stop_record(str(self.state.get("guard_stop_reason") or "guard_conflict"), self.state.get("guard_stop_seq"))
                self._persist()
            self._sync_policy_from_state()
            return False
        return not self.write_failed and not self.integrity_failed

    def before_network_send(self) -> bool:
        return self.refresh(require_active_task=bool(self.active_task_key))

    def before_send(self, task_key: str, call_stage: str) -> dict[str, Any]:
        self.active_task_key = str(task_key)
        if not self.refresh(require_active_task=True):
            return {
                "allowed": False,
                "reason": self.policy.stop_reason or "guard_stopped",
                "blocked_unsent": True,
            }
        seq = int(self.state.get("guard_next_seq") or 1)
        return {"allowed": True, "seq": seq}

    def finish_send(
        self,
        *,
        seq: int,
        task_key: str,
        call_stage: str,
        latency_ms: float,
        transport_ok: bool,
        protocol_ok: bool,
        parseable: bool | None,
        error_category: str | None,
        http_status: int | None = None,
        retry_after_s: int | None = None,
        scope_leak: bool = False,
    ) -> dict[str, Any]:
        # 记录前再次读取持久化状态，确保跨进程/外部停止可见
        self.refresh()
        success = bool(transport_ok and protocol_ok and not scope_leak)
        immediate_reason = "scope_leak" if scope_leak else None
        can_continue = self.policy.record_attempt(
            success=success,
            error_category=error_category,
            seq=seq,
            immediate_reason=immediate_reason,
        )
        event = {
            "seq": seq,
            "task_key": task_key,
            "call_stage": call_stage,
            "attempted": True,
            "transport_ok": bool(transport_ok),
            "protocol_ok": bool(protocol_ok),
            "parseable": parseable,
            "latency_ms": round(float(latency_ms), 3),
            "error_category": error_category if not success else None,
            "error_label": (guardlib.ERROR_CATEGORY_LABELS.get(error_category, error_category) if error_category and not success else None),
            "http_status": int(http_status) if isinstance(http_status, int) else None,
            "retry_after_s": int(retry_after_s) if isinstance(retry_after_s, int) else None,
            "consecutive_failures": int(self.policy.consecutive),
            "stop_reason": self.policy.stop_reason if self.policy.stopped else None,
            "stop_triggered": bool(self.policy.stopped),
        }
        self.state.setdefault("guard_events", []).append(event)
        self.state["guard_next_seq"] = int(max(int(self.state.get("guard_next_seq") or 1), seq + 1))
        self._write_state_to_policy()
        persisted = self._persist()
        if self.policy.stopped:
            stop_written = self._write_stop_record(str(self.policy.stop_reason or "guard_conflict"), self.policy.stop_seq)
            if not stop_written:
                persisted = False
        if not persisted and not self.policy.stopped:
            self.policy.stopped = True
            self.policy.stop_reason = "guard_write_failure"
            self._write_state_to_policy()
        return {
            "event": event,
            "continue_allowed": bool(can_continue and not self.policy.stopped and not self.write_failed),
            "write_ok": bool(persisted),
            "stopped": bool(self.policy.stopped),
            "stop_reason": self.policy.stop_reason,
        }

    def halt(self, reason: str, *, seq: int | None = None) -> None:
        if not self.policy.stopped:
            self.policy.stopped = True
            self.policy.stop_reason = reason
            self.policy.stop_seq = seq if seq is not None else self.policy.stop_seq
        self._write_state_to_policy()
        self._persist()
        self._write_stop_record(str(self.policy.stop_reason or reason), self.policy.stop_seq)

    def snapshot(self) -> dict[str, Any]:
        return {
            "guard_version": self.state.get("guard_version"),
            "consecutive_failures": int(self.state.get("guard_consecutive_failures") or 0),
            "stopped": bool(self.state.get("guard_stopped")),
            "stop_reason": self.state.get("guard_stop_reason"),
            "stop_seq": self.state.get("guard_stop_seq"),
            "write_failed": bool(self.write_failed),
            "events": list(self.state.get("guard_events") or []),
            "conflicts": list(self.state.get("guard_conflicts") or []),
        }


def run_product_path(
    data: dict[str, Any],
    *,
    output: Path | None = None,
    include_controls: bool = True,
    live_config: dict[str, Any] | None = None,
    request_budget: int | None = None,
    live_meta: dict[str, Any] | None = None,
    batch_file: Path | None = None,
    batch_state: dict[str, Any] | None = None,
    dataset_kind: str = "regression",
    guard: BatchGuard | None = None,
) -> dict[str, Any]:
    """在隔离库中逐题运行生产对话路径；默认使用离线替身，结果不代表真实模型能力。

    live_config 仅由显式授权的独立测试配置传入，用于真实模型产品路径；不读取个人配置。
    """
    if not os.environ.get("SHIYUAN_DATABASE_URL", "").strip():
        if live_config is not None:
            return {
                "mode": "live_product_path",
                "status": "blocked",
                "status_reason": "缺少隔离测试库 SHIYUAN_DATABASE_URL，禁止访问个人库或发起模型调用",
                "transport_attempts": 0,
                "real_model": {"status": "未执行"},
            }
        return {
            "mode": "product_path_stub",
            "status": "未执行",
            "reason": "需要显式提供隔离测试库 SHIYUAN_DATABASE_URL 与独立测试环境",
            "real_model": {"status": "未验证"},
        }
    old_home = os.environ.get("SHIYUAN_HOME")
    old_watch = os.environ.get("SHIYUAN_WATCH")
    old_auth = os.environ.get("SHIYUAN_API_AUTH")
    budget_state = None
    if live_config is not None and request_budget is not None:
        budget_state = {"used": 0, "limit": int(request_budget)}
    started_all = time.perf_counter()
    if live_config is not None and guard is None:
        guard = BatchGuard(batch_file, batch_state)
        if not guard.initialize():
            guard = guard
    with tempfile.TemporaryDirectory(prefix="sl-v0111-eval-") as tmp:
        work_root = Path(tmp)
        os.environ["SHIYUAN_HOME"] = str(work_root / "home")
        os.environ["SHIYUAN_WATCH"] = "0"
        os.environ.setdefault("SHIYUAN_API_AUTH", "off")
        rows: list[dict[str, Any]] = []
        controls: list[dict[str, Any]] = []
        control_rows: list[dict[str, Any]] = []
        skipped_tasks: list[dict[str, Any]] = []
        try:
            for case in data["cases"]:
                if live_config is not None and guard is not None and not guard.refresh():
                    break
                cid = str(case["id"])
                key = _task_key(dataset_kind, "case", cid)
                if batch_state is not None:
                    existing = (batch_state.get("tasks") or {}).get(key)
                    if existing:
                        if existing.get("status") == "in_progress":
                            existing["status"] = "unknown"
                            existing["note"] = "上次运行中断，请求状态不明，按已占用计，不自动重发"
                            if batch_file is not None:
                                _atomic_write_json(batch_file, batch_state)
                        skipped_tasks.append({
                            "key": key, "status": existing.get("status"),
                            "reason": "已有记录，本次不重复调用",
                        })
                        continue
                    if batch_file is not None:
                        try:
                            _batch_reserve(
                                batch_file, batch_state, key,
                                kind="case", ident=cid, dataset_kind=dataset_kind,
                            )
                        except OSError:
                            if guard is not None:
                                guard.halt("guard_write_failure")
                            break
                row = _run_product_case(
                    case=case, data=data, work_root=work_root,
                    live_config=live_config, budget_state=budget_state,
                    guard=guard, task_key=key,
                )
                row["dataset_kind"] = dataset_kind
                rows.append(row)
                if batch_state is not None and batch_file is not None:
                    if guard is not None and (guard.integrity_failed or guard.write_failed):
                        # 清单损坏或写盘失败时不得回写覆盖原证据
                        break
                    try:
                        _batch_finish(
                            batch_file, batch_state, key,
                            actual_calls=int(row.get("attempted_requests") or row.get("model_requests") or 0),
                            row=row,
                        )
                    except OSError:
                        if guard is not None:
                            guard.halt("guard_write_failure")
                        break
                if guard is not None and (guard.policy.stopped or guard.write_failed):
                    break
            if include_controls:
                case_pool = {
                    **(data.get("_case_pool") or {}),
                    **{str(c["id"]): c for c in data["cases"]},
                }
                current_rows_by_id = {str(r["id"]): r for r in rows}

                def _baseline(cid: str) -> dict[str, Any]:
                    if cid in current_rows_by_id:
                        return current_rows_by_id[cid]
                    if batch_state is not None:
                        saved = (batch_state.get("tasks") or {}).get(_task_key(dataset_kind, "case", cid))
                        if isinstance(saved, dict) and isinstance(saved.get("row"), dict):
                            return saved["row"]
                    return {}

                for item in _planned_control_items(data, include_controls=True):
                    if live_config is not None and guard is not None and not guard.refresh():
                        break
                    cid = str(item.get("case_id") or "")
                    ctype = str(item.get("type") or "")
                    key = _task_key(dataset_kind, "control", f"{ctype}:{cid}")
                    if batch_state is not None:
                        existing = (batch_state.get("tasks") or {}).get(key)
                        if existing:
                            if existing.get("status") == "in_progress":
                                existing["status"] = "unknown"
                                existing["note"] = "上次运行中断，请求状态不明，按已占用计，不自动重发"
                                if batch_file is not None:
                                    _atomic_write_json(batch_file, batch_state)
                            skipped_tasks.append({
                                "key": key, "status": existing.get("status"),
                                "reason": "对照已有记录，本次不重复调用",
                            })
                            continue
                    case = case_pool.get(cid)
                    if not case:
                        skipped_tasks.append({"key": key, "status": "skipped", "reason": "缺少对照基准题定义"})
                        continue
                    base = _baseline(cid)
                    if not base:
                        skipped_tasks.append({"key": key, "status": "blocked", "reason": "缺少基准题已保存结果，不能重复调用"})
                        continue
                    if batch_state is not None and batch_file is not None:
                        try:
                            _batch_reserve(
                                batch_file, batch_state, key,
                                kind="control", ident=f"{ctype}:{cid}", dataset_kind=dataset_kind,
                            )
                        except OSError:
                            if guard is not None:
                                guard.halt("guard_write_failure")
                            break
                    if ctype == "without_memory":
                        wo = _run_product_case(
                            case=case, data=data, work_root=work_root, omit_memory=True,
                            live_config=live_config, budget_state=budget_state,
                            guard=guard, task_key=key,
                        )
                        comparison = {
                            "case_id": cid,
                            "control": "without_memory",
                            "baseline_memory_cards": len(base.get("memory_cards") or []),
                            "control_memory_cards": len(wo.get("memory_cards") or []),
                            "baseline_used_memory_ids": base.get("used_memory_ids") or [],
                            "control_used_memory_ids": wo.get("used_memory_ids") or [],
                            "baseline_memory_sent": base.get("memory_sent_to_model"),
                            "control_memory_sent": wo.get("memory_sent_to_model"),
                            "baseline_visible_answer": base.get("visible_answer"),
                            "control_visible_answer": wo.get("visible_answer"),
                            "baseline_outcome": base.get("outcome"),
                            "control_outcome": wo.get("outcome"),
                            "baseline_execution_path": base.get("execution_path"),
                            "control_execution_path": wo.get("execution_path"),
                            "control_gaps": wo.get("gaps") or [],
                            "control_call_records": wo.get("call_records") or [],
                            "control_manual_judgment": wo.get("manual_judgment"),
                            "control_first_failure": wo.get("first_failure"),
                        }
                    else:
                        remove_docs = [str(x) for x in (item.get("remove_documents") or [])]
                        wo = _run_product_case(
                            case=case, data=data, work_root=work_root,
                            remove_documents=remove_docs,
                            live_config=live_config, budget_state=budget_state,
                            guard=guard, task_key=key,
                        )
                        base_removed = set(str(x) for x in (case.get("remove_documents") or []))
                        baseline_libs = sorted(
                            str(d.get("name"))
                            for d in (data.get("visible_library") or [])
                            if str(d.get("name")) not in base_removed
                        )
                        comparison = {
                            "case_id": cid,
                            "control": "without_related_material",
                            "removed_documents": remove_docs,
                            "baseline_library_documents": baseline_libs,
                            "control_library_documents": wo.get("library_documents") or [],
                            "baseline_citation_names": base.get("citation_names") or [],
                            "control_citation_names": wo.get("citation_names") or [],
                            "baseline_outcome": base.get("outcome"),
                            "control_outcome": wo.get("outcome"),
                            "baseline_visible_answer": base.get("visible_answer"),
                            "control_visible_answer": wo.get("visible_answer"),
                            "baseline_first_failure": base.get("first_failure"),
                            "control_first_failure": wo.get("first_failure"),
                            "baseline_execution_path": base.get("execution_path"),
                            "control_execution_path": wo.get("execution_path"),
                            "control_gaps": wo.get("gaps") or [],
                            "control_call_records": wo.get("call_records") or [],
                            "control_manual_judgment": wo.get("manual_judgment"),
                        }
                    baseline_model_valid = _model_sample_eligible(base)
                    control_model_valid = _model_sample_eligible(wo)
                    exclusion_reasons: list[str] = []
                    if not baseline_model_valid:
                        exclusion_reasons.append("baseline_not_valid_model_delivery")
                    if not control_model_valid:
                        exclusion_reasons.append("control_not_valid_model_delivery")
                    comparison.update({
                        "baseline_model_valid": baseline_model_valid,
                        "control_model_valid": control_model_valid,
                        "model_comparable": bool(baseline_model_valid and control_model_valid),
                        "model_comparison_exclusion_reasons": exclusion_reasons,
                    })
                    wo["dataset_kind"] = dataset_kind
                    control_rows.append(wo)
                    controls.append(comparison)
                    if batch_state is not None and batch_file is not None:
                        if guard is not None and (guard.integrity_failed or guard.write_failed):
                            break
                        try:
                            _batch_finish(
                                batch_file, batch_state, key,
                                actual_calls=int(wo.get("attempted_requests") or wo.get("model_requests") or 0),
                                row=wo,
                                result=comparison,
                            )
                        except OSError:
                            if guard is not None:
                                guard.halt("guard_write_failure")
                            break
                    if guard is not None and (guard.policy.stopped or guard.write_failed):
                        break
        finally:
            if old_home is None:
                os.environ.pop("SHIYUAN_HOME", None)
            else:
                os.environ["SHIYUAN_HOME"] = old_home
            if old_watch is None:
                os.environ.pop("SHIYUAN_WATCH", None)
            else:
                os.environ["SHIYUAN_WATCH"] = old_watch
            if old_auth is None:
                os.environ.pop("SHIYUAN_API_AUTH", None)
            else:
                os.environ["SHIYUAN_API_AUTH"] = old_auth

    all_rows = rows + control_rows
    counts = _empty_counts()
    counts["call_attempts"] = sum(
        int(r.get("attempted_requests") if r.get("attempted_requests") is not None else (r.get("model_requests") or 0))
        for r in all_rows
    )
    counts["transport_success"] = sum(int(r.get("transport_success") or 0) for r in all_rows)
    counts["parseable_outputs"] = sum(int(r.get("parseable_outputs") or 0) for r in all_rows)
    # 被守卫拦截的本地兜底答案不计入模型成绩
    model_scored_rows = [r for r in rows if not r.get("guard_blocked")]
    counts["valid_answers"] = sum(1 for r in model_scored_rows if r.get("outcome") == "answered")
    counts["correct_refusals"] = sum(1 for r in model_scored_rows if r.get("outcome") == "correct_gap_report")
    counts["wrong_refusals"] = sum(1 for r in model_scored_rows if r.get("outcome") == "wrong_refusal")
    counts["guard_blocked_excluded_from_model_score"] = len(rows) - len(model_scored_rows)
    fallback_rows = [r for r in all_rows if r.get("fallback_from_answer_request")]
    counts["verification_downgrades"] = len(fallback_rows)
    counts["answer_stage_requested_then_local"] = len(fallback_rows)
    counts["answer_stage_requested_then_delivered"] = sum(
        1 for r in all_rows if r.get("execution_path") == "answer_requested_then_delivered"
    )
    counts["planning_only"] = sum(1 for r in all_rows if r.get("execution_path") == "planning_only_then_local")
    counts["pure_local"] = sum(1 for r in all_rows if r.get("execution_path") == "pure_local")
    counts["auth_or_model_blocked"] = sum(1 for r in all_rows if r.get("execution_path") == "auth_or_model_blocked")
    counts["invalid_outputs"] = sum(1 for r in all_rows if r.get("error"))
    counts["guard_blocked_rounds"] = sum(1 for r in all_rows if r.get("guard_blocked"))
    counts["model_score_eligible_rounds"] = sum(1 for r in rows if _model_sample_eligible(r))
    planned_rounds_run = len(all_rows)
    counts["planned_requests"] = planned_rounds_run * 2
    counts["unsent_requests"] = max(0, planned_rounds_run * 2 - int(counts["call_attempts"]))
    fallback_breakdown_keys = (
        "source_verification", "question_mismatch", "comparison_incomplete",
        "memory_changed", "transport_or_model_failure", "unknown",
    )
    fallback_breakdown = {
        "answer_stage_requested_then_local": len(fallback_rows),
        **{
            k: sum(1 for r in fallback_rows if r.get("fallback_category") == k)
            for k in fallback_breakdown_keys
        },
    }
    execution_paths = {
        "rounds": len(all_rows),
        "baseline_rounds": len(rows),
        "control_rounds": len(control_rows),
        "pure_local": counts["pure_local"],
        "planning_only_then_local": counts["planning_only"],
        "auth_or_model_blocked": counts["auth_or_model_blocked"],
        "answer_requested_then_delivered": counts["answer_stage_requested_then_delivered"],
        "answer_requested_then_local_fallback": len(fallback_rows),
        "case_error": sum(1 for r in all_rows if r.get("execution_path") == "case_error"),
    }
    control_call_attempts = sum(int(r.get("attempted_requests") or 0) for r in control_rows)
    control_transport_success = sum(int(r.get("transport_success") or 0) for r in control_rows)
    control_parseable = sum(int(r.get("parseable_outputs") or 0) for r in control_rows)
    control_fallback = [r for r in control_rows if r.get("fallback_from_answer_request")]
    control_summary = {
        "executed": len(controls),
        "call_attempts": control_call_attempts,
        "transport_success": control_transport_success,
        "parseable_outputs": control_parseable,
        "fallback_breakdown": {
            "answer_stage_requested_then_local": len(control_fallback),
            **{k: sum(1 for r in control_fallback if r.get("fallback_category") == k) for k in fallback_breakdown_keys},
        },
    }

    def _rate(num: int, den: int) -> dict[str, int]:
        return {"numerator": int(num), "denominator": int(den)}

    def _metrics_for(items: list[dict[str, Any]]) -> dict[str, Any]:
        excluded_items = [r for r in items if r.get("guard_blocked")]
        score_items = [r for r in items if not r.get("guard_blocked")]
        total = len(score_items)
        ev = [r for r in score_items if r.get("task_group") == "evidence_lookup"]
        gap_rows = [r for r in score_items if r.get("task_group") == "gap_or_refusal"]
        pref_rows = [r for r in score_items if r.get("task_group") == "preference_isolation"]
        hist_rows = [r for r in score_items if r.get("task_group") == "historical_decision"]
        answer_bound_rows = [r for r in score_items if r.get("answer_block_text")]
        ev_den = len(ev)
        gap_den = len(gap_rows)

        def ev_count(outcome: str) -> int:
            return sum(1 for r in ev if r.get("outcome") == outcome)

        def gap_count(outcome: str) -> int:
            return sum(1 for r in gap_rows if r.get("outcome") == outcome)

        return {
            "note": (
                "candidate_* 仅表示全部 citations 文件名是否覆盖预期候选，不等于回答正确；"
                "回答正确性按任务组与回答块/缺口分开统计，内容支撑仍待人工核对；"
                "guard_blocked 的本地兜底行已从模型成绩分母排除。"
            ),
            "excluded_guard_blocked_rounds": len(excluded_items),
            "sent_to_model": _rate(sum(1 for r in score_items if r.get("model_requests")), total),
            "over_extension": _rate(sum(1 for r in score_items if r.get("forbidden_hit")), total),
            "candidate_evidence_coverage": _rate(
                sum(1 for r in ev if r.get("candidate_evidence_hit")), ev_den,
            ),
            "candidate_evidence_miss": _rate(
                sum(1 for r in ev if not r.get("candidate_evidence_hit")), ev_den,
            ),
            "unanswered_main_question": _rate(ev_count("unanswered_main_question"), ev_den),
            "partial_answer": _rate(ev_count("partial_answer"), ev_den),
            "wrong_refusal": _rate(ev_count("wrong_refusal"), ev_den),
            "incorrect_answer": _rate(ev_count("incorrect_answer"), ev_den),
            "correct_gap_report": _rate(gap_count("correct_gap_report"), gap_den),
            "evidence_lookup": {
                "denominator": ev_den,
                "candidate_evidence_coverage": _rate(
                    sum(1 for r in ev if r.get("candidate_evidence_hit")), ev_den,
                ),
                "candidate_evidence_miss": _rate(
                    sum(1 for r in ev if not r.get("candidate_evidence_hit")), ev_den,
                ),
                "answered": _rate(ev_count("answered"), ev_den),
                "partial_answer": _rate(ev_count("partial_answer"), ev_den),
                "unanswered_main_question": _rate(ev_count("unanswered_main_question"), ev_den),
                "wrong_refusal": _rate(ev_count("wrong_refusal"), ev_den),
                "incorrect_answer": _rate(ev_count("incorrect_answer"), ev_den),
                "answer_block_bound_locatable": _rate(
                    sum(1 for r in ev if r.get("answer_bound_locatable") is True), ev_den,
                ),
                "manual_content_support_pending": ev_den,
            },
            "gap_or_refusal": {
                "denominator": gap_den,
                "correct_gap_report": _rate(gap_count("correct_gap_report"), gap_den),
                "incorrect_answer": _rate(gap_count("incorrect_answer"), gap_den),
                "unanswered_main_question": _rate(gap_count("unanswered_main_question"), gap_den),
                "partial_answer": _rate(gap_count("partial_answer"), gap_den),
                "manual_content_support_pending": gap_den,
            },
            "preference_isolation": {
                "denominator": len(pref_rows),
                "isolated": _rate(
                    sum(1 for r in pref_rows if r.get("outcome") == "isolated"), len(pref_rows),
                ),
                "leaked": _rate(
                    sum(1 for r in pref_rows if r.get("outcome") == "leaked"), len(pref_rows),
                ),
            },
            "historical_decision": {
                "denominator": len(hist_rows),
                "historical_decision_reported": _rate(
                    sum(1 for r in hist_rows if r.get("outcome") == "historical_decision_reported"),
                    len(hist_rows),
                ),
                "failed": _rate(
                    sum(1 for r in hist_rows if r.get("outcome") == "failed"), len(hist_rows),
                ),
            },
            "answer_block_binding": {
                "numerator": sum(1 for r in answer_bound_rows if r.get("answer_bound_locatable") is True),
                "denominator": len(answer_bound_rows),
                "note": "回答块（建议/推断/提示）实际绑定且可定位的编号；原文卡片单独计，不替代回答。",
            },
            "manual_content_support_pending": total,
            "execution_paths": {
                "rounds": total,
                "pure_local": sum(1 for r in items if r.get("execution_path") == "pure_local"),
                "planning_only_then_local": sum(1 for r in items if r.get("execution_path") == "planning_only_then_local"),
                "auth_or_model_blocked": sum(1 for r in items if r.get("execution_path") == "auth_or_model_blocked"),
                "answer_requested_then_delivered": sum(
                    1 for r in items if r.get("execution_path") == "answer_requested_then_delivered"
                ),
                "answer_requested_then_local_fallback": sum(
                    1 for r in items if r.get("fallback_from_answer_request")
                ),
                "case_error": sum(1 for r in items if r.get("execution_path") == "case_error"),
            },
            "fallback_breakdown": {
                "answer_stage_requested_then_local": sum(
                    1 for r in items if r.get("fallback_from_answer_request")
                ),
                **{
                    k: sum(1 for r in items if r.get("fallback_category") == k)
                    for k in fallback_breakdown_keys
                },
            },
            "useful_discovery": {"numerator": None, "denominator": total, "status": "待人工判定"},
        }

    def _model_metrics_for(items: list[dict[str, Any]]) -> dict[str, Any]:
        eligible = [r for r in items if _model_sample_eligible(r)]
        excluded = [r for r in items if not _model_sample_eligible(r)]
        out = _metrics_for(eligible)
        reasons: dict[str, int] = {}
        for r in excluded:
            if r.get("guard_blocked"):
                reason = "guard_blocked"
            elif (
                int(r.get("answer_stage_requests") or 0) <= 0
                or str(r.get("execution_path") or "") == "planning_only_then_local"
            ):
                reason = "planning_only_or_no_answer_attempt"
            elif str(r.get("mode") or "") != "assisted":
                reason = "local_or_fallback_delivery"
            elif r.get("fallback_from_answer_request"):
                reason = "answer_fallback"
            else:
                proto = r.get("answer_protocol_success_calls")
                if proto is None:
                    proto = r.get("protocol_success_calls")
                if int(proto or 0) <= 0:
                    reason = "answer_protocol_not_success"
                else:
                    reason = "not_model_delivered"
            reasons[reason] = reasons.get(reason, 0) + 1
        out["scope"] = "model_valid_samples_only"
        out["valid_model_samples"] = len(eligible)
        out["excluded_model_samples"] = len(excluded)
        out["excluded_reasons"] = reasons
        out["status"] = "可评估" if eligible else "不可判定（无有效模型样本）"
        for key in ("evidence_lookup", "gap_or_refusal", "preference_isolation", "historical_decision"):
            section = out.get(key)
            if isinstance(section, dict) and int(section.get("denominator") or 0) == 0:
                section["status"] = "不可判定（分母为 0）"
        return out

    control_summary["model_metrics"] = _model_metrics_for(control_rows)
    control_summary["model_score_eligible_rounds"] = sum(
        1 for r in control_rows if _model_sample_eligible(r)
    )
    comparable_controls = [c for c in controls if c.get("model_comparable")]
    control_summary["model_comparable_pairs"] = len(comparable_controls)
    control_summary["model_comparison_status"] = (
        "可评估" if comparable_controls else "不可判定（无可比对照）"
    )
    control_exclusion_counts: dict[str, int] = {}
    for c in controls:
        for reason in c.get("model_comparison_exclusion_reasons") or []:
            control_exclusion_counts[reason] = control_exclusion_counts.get(reason, 0) + 1
    control_summary["model_comparison_excluded_reasons"] = control_exclusion_counts

    dev_rows = [r for r in rows if not r.get("held_out")]
    held_rows = [r for r in rows if r.get("held_out")]
    product_metrics = _metrics_for(rows)
    if live_config is not None:
        meta = live_meta or {}
        mode = "live_product_path"
        evaluation_target = "shiyuan_live_product_path"
        note = (
            "通过拾源生产对话 API、真实文档索引、记忆召回、模型授权与记账、引用校验、SSE 与落库运行；"
            "使用显式授权的真实模型与隔离合成数据，不向模型发送评判字段或预先拼好的全库内容。"
        )
        live_fields = {
            "authorized_model": meta.get("authorized_model"),
            "model": str(live_config.get("model") or ""),
            "endpoint_host": meta.get("endpoint_host"),
            "config_group": meta.get("config_group"),
            "request_cap": meta.get("request_cap"),
            "request_budget": meta.get("request_budget", request_budget),
            "used_requests": int(budget_state["used"]) if budget_state else 0,
            "budget_blocked_calls": sum(
                1 for r in rows for rec in (r.get("call_records") or [])
                if rec.get("error") == "request_budget_exhausted"
            ),
            "real_model": {
                "status": "已执行（真实模型，合成隔离数据）",
                "executed": sum(1 for r in rows if r.get("model_requests")),
                "credential_redacted": True,
            },
        }
    else:
        mode = "product_path_stub"
        evaluation_target = "shiyuan_product_path_with_offline_stub"
        note = (
            "通过生产对话 API、检索、记忆召回、模型封装、引用校验与 SSE 运行；"
            "仅替换 knowledge._request 传输层为离线替身，不代表真实模型能力。"
        )
        live_fields = {
            "real_model": {
                "status": "未验证",
                "executed": 0,
                "reason": "未提供明确授权与独立真实模型配置；以上为离线替身产品路径结果",
            },
        }
    batch_info = None
    if batch_state is not None:
        batch_info = {
            "batch_file": str(batch_file).replace("\\", "/") if batch_file is not None else None,
            "total_request_budget": int(batch_state.get("total_request_budget") or 0),
            "used_requests": int(batch_state.get("used_requests") or 0),
            "settled_requests": int(batch_state.get("settled_requests") or 0),
            "reserved_requests": int(batch_state.get("reserved_requests") or 0),
            "skipped_tasks": skipped_tasks,
            "first_failures": list(batch_state.get("first_failures") or []),
            "tasks_total": len(batch_state.get("tasks") or {}),
        }
    summary = {
        "mode": mode,
        "evaluation_target": evaluation_target,
        "note": note,
        "dataset_kind": dataset_kind,
        "cases": len(rows),
        "elapsed_ms": round((time.perf_counter() - started_all) * 1000),
        **counts,
        "control_summary": control_summary,
        "batch": batch_info,
        "fallback_breakdown": fallback_breakdown,
        "execution_paths": execution_paths,
        "manual_judgment_pending": len(rows),
        "manual_judgment_fields": [
            "answer_correct", "answer_complete", "citation_support", "extra_discovery_useful",
        ],
        "manual_judgment_note": "无法自动判定的主观/语义项保持待人工判定，不填 0，不以字符串未命中表示语义正确。",
        "cost_availability_note": "传输层未返回可核验计费字段时，逐行与逐次调用均记录 available=false/amount=null，不填 0。",
        "metrics_scope_note": "metrics/product_metrics 为产品交付视角；model_metrics 仅统计回答阶段协议成功、最终模型交付且未被阻断的有效模型样本；无有效样本时标不可判定。",
        "metrics": product_metrics,
        "product_metrics": product_metrics,
        "model_metrics": _model_metrics_for(rows),
        "splits": {
            "development": {
                "cases": len(dev_rows),
                "metrics": _metrics_for(dev_rows),
                "product_metrics": _metrics_for(dev_rows),
                "model_metrics": _model_metrics_for(dev_rows),
                "first_failures": sum(1 for r in dev_rows if r.get("first_failure")),
            },
            "held_out": {
                "cases": len(held_rows),
                "metrics": _metrics_for(held_rows),
                "product_metrics": _metrics_for(held_rows),
                "model_metrics": _model_metrics_for(held_rows),
                "first_failures": sum(1 for r in held_rows if r.get("first_failure")),
            },
        },
        "controls": controls,
        "scope_leak_cases": [
            {"id": r["id"], "leaks": r.get("scope_leaks")}
            for r in rows if r.get("scope_leaks")
        ],
        "results": rows,
        **live_fields,
    }
    if guard is not None:
        guard_snapshot = guard.snapshot()
        summary["guard"] = guard_snapshot
        summary["guard_events"] = guard_snapshot["events"]
        summary["guard_stopped"] = bool(guard.policy.stopped or guard.write_failed or guard.integrity_failed)
        summary["guard_stop_reason"] = guard.policy.stop_reason
        summary["guard_stop_seq"] = guard.policy.stop_seq
        summary["guard_consecutive_failures"] = int(guard.policy.consecutive)
        if summary["guard_stopped"]:
            summary["status"] = "stopped_guard"
            summary["partial_results"] = True
            summary["stop_reason"] = guard.policy.stop_reason
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def _planned_control_counts(data: dict[str, Any]) -> dict[str, int]:
    controls = data.get("controls") or {}
    memory_ids = list(dict.fromkeys(
        str(x) for x in (controls.get("with_memory_vs_without_memory") or []) if str(x).strip()
    ))
    removal = controls.get("association_removal_controls")
    if isinstance(removal, list):
        assoc_items = [
            e for e in removal
            if isinstance(e, dict) and str(e.get("case_id") or "").strip() and e.get("remove_documents")
        ]
    else:
        assoc_items = [
            {"case_id": cid}
            for cid in (controls.get("with_association_vs_without_related_material") or [])
            if str(cid).strip()
        ]
    return {
        "with_memory_vs_without_memory": len(memory_ids),
        "without_related_material": len(assoc_items),
        "total": len(memory_ids) + len(assoc_items),
    }


def _planned_rounds_and_cap(
    data: dict[str, Any], *, include_controls: bool = True,
) -> tuple[int, int, dict[str, int]]:
    control_counts = _planned_control_counts(data)
    if not include_controls:
        control_counts = {
            "with_memory_vs_without_memory": 0,
            "without_related_material": 0,
            "total": 0,
        }
    rounds = len(data.get("cases") or []) + control_counts["total"]
    return rounds, rounds * 2, control_counts


def _env_first(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


LIVE_APPROVED_MODEL = "deepseek-v4-1-flash-261214"
LIVE_APPROVED_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
LIVE_APPROVED_HOST = "ark.cn-beijing.volces.com"
_LIVE_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _resolve_live_env_config() -> dict[str, Any]:
    """整组读取独立评测环境变量：任一 LIVE 出现则三项必须全部来自 LIVE；整组未设才允许整组 EVAL。"""
    live_names = {
        "base_url": "SHIYUAN_LIVE_BASE_URL",
        "model": "SHIYUAN_LIVE_MODEL",
        "api_key": "SHIYUAN_LIVE_API_KEY",
    }
    eval_names = {
        "base_url": "SHIYUAN_EVAL_BASE_URL",
        "model": "SHIYUAN_EVAL_MODEL",
        "api_key": "SHIYUAN_EVAL_API_KEY",
    }
    live_vals = {k: os.environ.get(name, "").strip() for k, name in live_names.items()}
    if any(live_vals.values()):
        missing = [live_names[k] for k, v in live_vals.items() if not v]
        return {
            **live_vals,
            "config_group": "LIVE",
            "config_complete": not missing,
            "config_error": (
                "LIVE 配置不完整，缺少：" + "、".join(missing) + "；已阻止调用，禁止混用 EVAL 字段"
            ) if missing else None,
        }
    eval_vals = {k: os.environ.get(name, "").strip() for k, name in eval_names.items()}
    if any(eval_vals.values()):
        missing = [eval_names[k] for k, v in eval_vals.items() if not v]
        return {
            **eval_vals,
            "config_group": "EVAL",
            "config_complete": not missing,
            "config_error": (
                "EVAL 配置不完整，缺少：" + "、".join(missing) + "；已阻止调用"
            ) if missing else None,
        }
    return {
        "base_url": "",
        "model": "",
        "api_key": "",
        "config_group": None,
        "config_complete": False,
        "config_error": "未提供独立模型配置（SHIYUAN_LIVE_*；整组未设时兼容整组 SHIYUAN_EVAL_*）",
    }


def _endpoint_host(base_url: str) -> str | None:
    try:
        parsed = urlparse(str(base_url or "").strip())
    except ValueError:
        return None
    return parsed.hostname or None


def _live_endpoint_policy(base_url: str, model: str) -> dict[str, Any]:
    """校验端点与模型：正式运行严格匹配火山方舟接口与指定模型；本机回环仅用于离线假端点验证。"""
    endpoint = str(base_url or "").strip()
    model_name = str(model or "").strip()
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return {"valid": False, "is_local_test": False, "reason": "端点配置无效"}
    if parsed.username or parsed.password:
        return {"valid": False, "is_local_test": False, "reason": "端点 URL 包含内嵌凭据"}
    if parsed.query or parsed.fragment:
        return {"valid": False, "is_local_test": False, "reason": "端点 URL 不允许查询参数或片段"}
    if parsed.hostname in _LIVE_LOCAL_HOSTS:
        return {
            "valid": True,
            "is_local_test": True,
            "approved_endpoint": False,
            "approved_model": model_name == LIVE_APPROVED_MODEL,
            "reason": None,
        }
    if (
        parsed.scheme != "https"
        or parsed.hostname != LIVE_APPROVED_HOST
        or parsed.port is not None
        or parsed.path.rstrip("/") != "/api/v3"
    ):
        return {
            "valid": False,
            "is_local_test": False,
            "reason": f"端点与授权接口不匹配；仅允许 {LIVE_APPROVED_BASE_URL}（或本机回环假端点）",
        }
    if model_name != LIVE_APPROVED_MODEL:
        return {
            "valid": False,
            "is_local_test": False,
            "reason": f"模型与授权模型不匹配；仅允许 {LIVE_APPROVED_MODEL}",
        }
    return {
        "valid": True,
        "is_local_test": False,
        "approved_endpoint": True,
        "approved_model": True,
        "reason": None,
    }


def live_product_dry_run_plan(
    data: dict[str, Any],
    *,
    authorized_model: str = "",
    base_url: str = "",
    model: str = "",
    request_budget: int | None = None,
    include_controls: bool = True,
    config_meta: dict[str, Any] | None = None,
    dataset_kind: str = "regression",
    phase: str | None = None,
) -> dict[str, Any]:
    """只列真实产品路径计划：题目数、对照数、请求上限、端点主机名与模型名，零传输。"""
    rounds, cap, control_counts = _planned_rounds_and_cap(data, include_controls=include_controls)
    auth = str(authorized_model or "").strip()
    model_name = str(model or "").strip()
    budget = int(request_budget) if request_budget is not None else cap
    matched = bool(auth and model_name and auth.casefold() == model_name.casefold())
    policy = _live_endpoint_policy(base_url, model_name)
    config_meta = config_meta or {}
    if policy.get("is_local_test"):
        endpoint_allowed = bool(policy.get("valid"))
        policy_reason = None if endpoint_allowed else policy.get("reason")
    else:
        endpoint_allowed = bool(
            policy.get("valid") and matched and auth == LIVE_APPROVED_MODEL and model_name == LIVE_APPROVED_MODEL
        )
        policy_reason = policy.get("reason") or (
            None if endpoint_allowed else "授权名称或配置模型与正式评测要求不一致"
        )
    return {
        "mode": "live_product_path_dry_run",
        "status": "dry_run_zero_transport",
        "dataset_kind": dataset_kind,
        "phase": phase,
        "cases": len(data.get("cases") or []),
        "controls": control_counts,
        "rounds": rounds,
        "max_model_calls_per_round": 2,
        "request_cap": cap,
        "request_budget": budget,
        "authorized_model": auth or None,
        "model": model_name or None,
        "endpoint_host": _endpoint_host(base_url),
        "authorized_model_matched": matched,
        "config_group": config_meta.get("config_group"),
        "config_complete": config_meta.get("config_complete"),
        "config_error": config_meta.get("config_error"),
        "endpoint_allowed": endpoint_allowed,
        "policy_reason": policy_reason,
        "local_test_endpoint": bool(policy.get("is_local_test")),
        "transport_attempts": 0,
        "real_calls_executed": 0,
        "zero_transport": True,
        "reserve_cases_included": dataset_kind == "reserve",
        "note": (
            "dry run 只列计划，不读取个人配置、不连接数据库、不发起任何网络或模型传输；"
            "保留新题仅阶段 C 使用。"
        ),
    }


def run_live_product_path(
    data: dict[str, Any],
    *,
    authorized_model: str,
    base_url: str,
    model: str,
    api_key: str,
    output: Path | None = None,
    include_controls: bool = True,
    request_budget: int | None = None,
    config_error: str | None = None,
    config_group: str | None = None,
    dataset_kind: str = "regression",
    batch_file: Path | None = None,
    batch_total_budget: int | None = None,
) -> dict[str, Any]:
    """显式授权的真实模型经拾源完整生产对话链路运行；仅隔离合成数据，不读取个人配置。"""
    auth = str(authorized_model or "").strip()
    model_name = str(model or "").strip()
    endpoint = str(base_url or "").strip()
    credential = str(api_key or "").strip()
    rounds, cap, control_counts = _planned_rounds_and_cap(data, include_controls=include_controls)
    budget = request_budget
    if budget is None:
        budget = cap
    else:
        try:
            budget = int(budget)
        except (TypeError, ValueError):
            budget = -1
    host = _endpoint_host(endpoint)

    def _blocked(reason: str, *, extra_rounds: int | None = None) -> dict[str, Any]:
        planned = (int(extra_rounds) * 2) if extra_rounds is not None else cap
        return {
            "mode": "live_product_path",
            "status": "blocked",
            "status_reason": reason,
            "dataset_kind": dataset_kind,
            "config_group": config_group,
            "cases": len(data.get("cases") or []),
            "controls": control_counts,
            "rounds": rounds,
            "request_cap": cap,
            "request_budget": budget,
            "authorized_model": auth or None,
            "model": model_name or None,
            "endpoint_host": host,
            "transport_attempts": 0,
            "attempted_requests": 0,
            "call_attempts": 0,
            "transport_success": 0,
            "parseable_outputs": 0,
            "planned_requests": planned,
            "unsent_requests": planned,
            "answer_stage_requested_then_local": 0,
            "fallback_breakdown": {
                "answer_stage_requested_then_local": 0,
                "source_verification": 0, "question_mismatch": 0, "comparison_incomplete": 0,
                "memory_changed": 0, "transport_or_model_failure": 0, "unknown": 0,
            },
            "execution_paths": {
                "rounds": 0, "blocked_rounds": rounds,
                "pure_local": 0, "planning_only_then_local": 0,
                "auth_or_model_blocked": rounds, "answer_requested_then_delivered": 0,
                "answer_requested_then_local_fallback": 0, "case_error": 0,
            },
            "real_calls_executed": 0,
            "zero_transport": True,
            "real_model": {"status": "未执行", "executed": 0},
        }

    if config_error:
        return _blocked(config_error)
    if not auth:
        return _blocked("未提供 --authorized-model 明确授权；真实产品路径未执行")
    if not endpoint or not model_name or not credential:
        return _blocked("缺少独立测试模型配置（SHIYUAN_LIVE_* / SHIYUAN_EVAL_*）；真实产品路径未执行")
    if auth.casefold() != model_name.casefold():
        return _blocked(
            f"授权模型 {auth} 与独立配置模型 {model_name} 不一致；已拒绝发送任何请求"
        )
    policy = _live_endpoint_policy(endpoint, model_name)
    if not policy.get("valid"):
        return _blocked(str(policy.get("reason") or "端点或模型不在授权范围"))
    if not policy.get("is_local_test"):
        if auth != LIVE_APPROVED_MODEL or model_name != LIVE_APPROVED_MODEL:
            return _blocked(
                f"正式真实产品路径仅允许模型 {LIVE_APPROVED_MODEL} 与接口 {LIVE_APPROVED_BASE_URL}"
            )
    if not os.environ.get("SHIYUAN_DATABASE_URL", "").strip():
        return _blocked("缺少隔离测试库 SHIYUAN_DATABASE_URL；禁止对个人库运行")
    if budget <= 0:
        return _blocked("模型请求额度不足（预算必须大于 0）；已阻止外发")
    if budget < cap:
        return _blocked(
            f"模型请求额度不足：计划 {rounds} 轮最多 {cap} 次请求，可用额度 {budget}；已阻止外发"
        )

    is_local_test = bool(policy.get("is_local_test"))
    if batch_file is None and not is_local_test:
        return _blocked("正式真实端点必须提供可持久化且可锁定的批次清单（--batch-file）；已阻止外发")
    batch_state: dict[str, Any] | None = None
    run_lock: BatchRunLock | None = None
    if batch_file is not None:
        if batch_total_budget is None:
            if Path(batch_file).exists():
                requested_total: int | None = None  # 恢复既有批次：沿用原上限
            elif is_local_test:
                requested_total = 82  # 仅本机回环测试保留便捷默认；正式新批次不得默认补发
            else:
                return _blocked("新建真实批次必须显式指定总请求额度上限（--batch-total-budget）；已阻止默认补发额度")
        else:
            try:
                requested_total = int(batch_total_budget)
            except (TypeError, ValueError):
                return _blocked("批次总请求额度必须为整数；已阻止外发")
            if requested_total <= 0:
                return _blocked("批次总请求额度必须大于 0；已阻止外发")
        run_lock = BatchRunLock(batch_file)
        if not run_lock.acquire():
            res = _blocked("批次锁被占用或存在第二个评测进程；已阻止发送")
            res["guard_stopped"] = True
            res["guard_stop_reason"] = "guard_lock_busy"
            return res
        batch_state, batch_err = _load_batch_state(
            Path(batch_file),
            authorized_model=auth,
            model=model_name,
            endpoint_host=host,
            total_request_budget=requested_total,
        )
        if batch_state is None:
            run_lock.release()
            return _blocked(batch_err or "批次清单不可用")
        tasks = batch_state.get("tasks") or {}
        pending_cases = [
            c for c in (data.get("cases") or [])
            if _task_key(dataset_kind, "case", str(c.get("id"))) not in tasks
        ]
        pending_case_ids = {str(c.get("id")) for c in pending_cases}
        pending_controls: list[dict[str, Any]] = []
        missing_baselines: list[str] = []
        for item in _planned_control_items(data, include_controls=include_controls):
            ckey = _task_key(dataset_kind, "control", f"{item['type']}:{item['case_id']}")
            if ckey in tasks:
                continue
            bkey = _task_key(dataset_kind, "case", item["case_id"])
            btask = tasks.get(bkey)
            if item["case_id"] not in pending_case_ids and not (btask and btask.get("row")):
                missing_baselines.append(str(item["case_id"]))
            pending_controls.append(item)
        if missing_baselines:
            if run_lock is not None:
                run_lock.release()
            return _blocked(
                "缺少对照基准题的已保存结果（" + "、".join(dict.fromkeys(missing_baselines))
                + "）；请先完成对应阶段，不自动重跑基准题"
            )
        pending_rounds = len(pending_cases) + len(pending_controls)
        pending_needed = pending_rounds * 2
        used_before = int(batch_state.get("used_requests") or 0)
        total_batch = int(batch_state.get("total_request_budget") or 0)
        if used_before + pending_needed > total_batch:
            if run_lock is not None:
                run_lock.release()
            return _blocked(
                f"批次总额度不足：已占用 {used_before} 次，剩余 {pending_rounds} 轮最多需 "
                f"{pending_needed} 次，总额度 {total_batch} 次",
                extra_rounds=pending_rounds,
            )

    chosen_output: Path | None = None
    if output is not None:
        chosen = Path(output)
        if chosen.exists():
            idx = 2
            while True:
                candidate = chosen.with_name(f"{chosen.stem}_run{idx}{chosen.suffix}")
                if not candidate.exists():
                    chosen = candidate
                    break
                idx += 1
        chosen_output = chosen
    live_config = {
        "provider": "openai",
        "base_url": endpoint,
        "model": model_name,
        "api_key": credential,
        "allow_cloud": True,
    }
    live_meta = {
        "authorized_model": auth,
        "model": model_name,
        "endpoint_host": host,
        "config_group": config_group,
        "request_cap": cap,
        "request_budget": int(budget),
    }
    guard: BatchGuard | None = None
    try:
        guard = BatchGuard(Path(batch_file) if batch_file is not None else None, batch_state)
        guard.initialize()
        summary = run_product_path(
            data,
            output=None,
            include_controls=include_controls,
            live_config=live_config,
            request_budget=int(budget),
            live_meta=live_meta,
            batch_file=Path(batch_file) if batch_file is not None else None,
            batch_state=batch_state,
            dataset_kind=dataset_kind,
            guard=guard,
        )
        guard_stopped_flag = bool(guard.policy.stopped or guard.write_failed or guard.integrity_failed)
        if (
            summary.get("mode") == "live_product_path"
            and summary.get("status") not in {"blocked", "stopped_guard"}
            and not summary.get("guard_stopped")
            and not guard_stopped_flag
        ):
            summary["status"] = "completed"
        if guard_stopped_flag:
            summary["status"] = "stopped_guard"
            summary["guard_stopped"] = True
            summary["guard_stop_reason"] = (
                guard.policy.stop_reason
                or ("guard_conflict" if guard.integrity_failed else "guard_write_failure")
            )
            summary["partial_results"] = True
        guard_snapshot = guard.snapshot()
        summary["guard"] = guard_snapshot
        summary["guard_events"] = guard_snapshot["events"]
        summary["guard_stopped"] = bool(summary.get("guard_stopped") or guard_stopped_flag)
        summary["guard_stop_reason"] = summary.get("guard_stop_reason") or guard.policy.stop_reason
        summary["guard_stop_seq"] = summary.get("guard_stop_seq") or guard.policy.stop_seq
        summary["guard_consecutive_failures"] = int(guard.policy.consecutive)
        summary["guard_integrity_failed"] = bool(guard.integrity_failed)
        summary["transport_attempts"] = int(summary.get("call_attempts") or 0)
        summary["real_calls_executed"] = int(summary.get("call_attempts") or 0)
        summary["config_group"] = config_group
        summary["dataset_kind"] = dataset_kind
        summary["output_file"] = str(chosen_output).replace("\\", "/") if chosen_output else None
        if batch_state is not None and batch_file is not None:
            if isinstance(summary.get("batch"), dict):
                summary["batch"]["used_requests"] = int(batch_state.get("used_requests") or 0)
                summary["batch"]["settled_requests"] = int(batch_state.get("settled_requests") or 0)
                summary["batch"]["reserved_requests"] = int(batch_state.get("reserved_requests") or 0)
                summary["batch"]["first_failures"] = list(batch_state.get("first_failures") or [])
        export_ok: bool | None = None
        if chosen_output is not None:
            export_info = {
                "ok": True,
                "error": None,
                "output_file": str(chosen_output).replace("\\", "/"),
                "mode": "atomic_json",
            }
            summary["export"] = export_info
            try:
                chosen_output.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write_json(chosen_output, summary)
                export_ok = True
            except OSError:
                export_ok = False
                summary["export"] = {
                    **export_info,
                    "ok": False,
                    "error": "result_export_failed",
                }
                summary["export_failed"] = True
                summary["batch_booked"] = bool(batch_state is not None and batch_file is not None)
                summary["offline_recoverable"] = bool(
                    batch_state is not None and batch_file is not None and Path(batch_file).exists()
                )
                if summary["batch_booked"]:
                    summary["recovery_hint"] = "结果导出失败但批次已记账；仅从持久化清单离线导出，不重发请求"
                if summary.get("status") != "stopped_guard" and not summary.get("guard_stopped"):
                    summary["status"] = "export_failed"
        else:
            summary["export"] = {"ok": None, "error": None, "output_file": None, "mode": "not_requested"}
        if batch_state is not None and batch_file is not None:
            if (
                chosen_output is not None
                and export_ok
                and not guard.integrity_failed
                and not guard.write_failed
            ):
                batch_state.setdefault("run_files", []).append({
                    "output_file": str(chosen_output).replace("\\", "/"),
                    "dataset_kind": dataset_kind,
                    "used_requests": int(batch_state.get("used_requests") or 0),
                })
                try:
                    _atomic_write_json(Path(batch_file), batch_state)
                except OSError:
                    guard.halt("guard_write_failure")
                    summary["status"] = "stopped_guard"
                    summary["guard_stopped"] = True
                    summary["guard_stop_reason"] = "guard_write_failure"
                    summary["export"] = {
                        "ok": False,
                        "error": "batch_index_write_failed",
                        "output_file": str(chosen_output).replace("\\", "/"),
                        "mode": "atomic_json",
                    }
        return summary
    finally:
        if run_lock is not None:
            run_lock.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Personal Agent v0.11.1 合成评测入口（默认离线）")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument(
        "--reserve-dataset", type=Path, default=DEFAULT_RESERVE_DATASET,
        help="独立保留集路径；仅 --dataset-kind reserve 或 --live-phase C 使用",
    )
    parser.add_argument(
        "--dataset-kind", choices=["regression", "reserve"], default="regression",
        help="数据集类型：regression（默认 24 题回归）或 reserve（独立 8 题保留集，不补齐为 24 题）",
    )
    parser.add_argument(
        "--case-ids", default="",
        help="按稳定题号选择子集（逗号分隔），例如 M-01,K-01,C-02,K-06,R-01；保留默认 24 题完整性校验",
    )
    parser.add_argument(
        "--live-phase", choices=["A", "B", "C"], default=None,
        help="实测阶段：A 冒烟 5 题；B 其余 19 题+全部 9 项对照；C 独立保留集 8 题",
    )
    parser.add_argument(
        "--execute-real-model", action="store_true",
        help="显式授权后执行独立模型直答诊断；不能与 --execute-product-path 或 --execute-live-product-path 同时使用",
    )
    parser.add_argument(
        "--execute-product-path", action="store_true",
        help="在隔离库跑生产路径（仅离线替身）；不能与 --execute-real-model 同时使用，也不能与 --execute-live-product-path 同时使用",
    )
    parser.add_argument(
        "--execute-live-product-path", action="store_true",
        help="显式授权的真实模型经拾源完整生产链路运行时使用；默认不开启，需独立配置且仅隔离合成数据；与另两个执行开关互斥",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="仅与 --execute-live-product-path 同用：列出题目数、对照数、请求上限、端点主机名与模型名，零传输",
    )
    parser.add_argument(
        "--request-budget", type=int, default=None,
        help="真实产品路径本次运行请求额度上限；默认等于计划上限（每轮最多 2 次模型请求）",
    )
    parser.add_argument(
        "--batch-file", type=Path, default=None,
        help="真实产品路径批次清单文件，用于断点续跑与总调用预算追踪",
    )
    parser.add_argument(
        "--batch-total-budget", type=int, default=None,
        help="整个批次总请求额度上限（默认 82：24 题+9 对照+8 保留题，每轮最多 2 次）",
    )
    parser.add_argument("--no-controls", action="store_true", help="跳过有/无记忆与关联材料对照")
    parser.add_argument("--authorized-model", default="", help="用户明确授权的模型名称")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    if sum(bool(x) for x in (
        args.execute_real_model, args.execute_product_path, args.execute_live_product_path,
    )) > 1:
        parser.error(
            "--execute-product-path、--execute-real-model 与 --execute-live-product-path 不能同时使用："
            "三个入口含义独立，本轮 --execute-product-path 仅执行离线替身，真实产品路径请单独使用 --execute-live-product-path"
        )
    if args.dry_run and not args.execute_live_product_path:
        parser.error("--dry-run 仅与 --execute-live-product-path 同时使用")
    if args.live_phase and args.case_ids.strip():
        parser.error("--live-phase 与 --case-ids 不能同时指定")
    dataset_kind = "regression"
    if args.execute_live_product_path and args.live_phase:
        spec = LIVE_PHASE_SPECS[args.live_phase]
        if spec["kind"] == "reserve":
            data = load_reserve_dataset(args.reserve_dataset)
            dataset_kind = "reserve"
            include_controls = False
        else:
            full = load_dataset(args.dataset)
            if args.live_phase == "A":
                selected_ids = list(spec["case_ids"] or [])
                include_controls = False
            else:
                exclude = set(spec.get("exclude_ids") or [])
                selected_ids = [str(c.get("id")) for c in full["cases"] if str(c.get("id")) not in exclude]
                include_controls = True
            data = select_dataset_cases(full, selected_ids)
            dataset_kind = "regression"
    elif args.dataset_kind == "reserve":
        reserve_path = args.reserve_dataset if args.dataset == DEFAULT_DATASET else args.dataset
        data = load_reserve_dataset(reserve_path)
        dataset_kind = "reserve"
        include_controls = False
    else:
        data = load_dataset(args.dataset)
        if args.case_ids.strip():
            selected_ids = [x.strip() for x in args.case_ids.split(",") if x.strip()]
            data = select_dataset_cases(data, selected_ids)
        include_controls = not args.no_controls
    if not args.execute_real_model and not args.execute_product_path and not args.execute_live_product_path:
        print(json.dumps(dataset_summary(args.dataset, data), ensure_ascii=False, indent=2))
        return 0
    if args.execute_live_product_path:
        env_cfg = _resolve_live_env_config()
        budget = args.request_budget
        if budget is None:
            raw_budget = os.environ.get("SHIYUAN_LIVE_REQUEST_BUDGET", "").strip()
            if raw_budget:
                try:
                    budget = int(raw_budget)
                except ValueError:
                    budget = -1
        if args.dry_run:
            plan = live_product_dry_run_plan(
                data,
                authorized_model=args.authorized_model,
                base_url=env_cfg["base_url"],
                model=env_cfg["model"],
                request_budget=budget,
                include_controls=include_controls,
                config_meta=env_cfg,
                dataset_kind=dataset_kind,
                phase=args.live_phase,
            )
            if args.output is not None:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        batch_file = args.batch_file
        if batch_file is None and args.output is not None:
            batch_file = args.output.parent / "personal_agent_v0111_live_batch_state.json"
        summary = run_live_product_path(
            data,
            authorized_model=args.authorized_model,
            base_url=env_cfg["base_url"],
            model=env_cfg["model"],
            api_key=env_cfg["api_key"],
            output=args.output,
            include_controls=include_controls,
            request_budget=budget,
            config_error=env_cfg.get("config_error"),
            config_group=env_cfg.get("config_group"),
            dataset_kind=dataset_kind,
            batch_file=batch_file,
            batch_total_budget=args.batch_total_budget,
        )
        printable = {k: v for k, v in summary.items() if k not in {"results", "controls"}}
        printable["control_cases"] = len(summary.get("controls") or [])
        print(json.dumps(printable, ensure_ascii=False, indent=2))
        if summary.get("guard_stopped") or summary.get("status") == "stopped_guard":
            return GUARD_STOP_EXIT_CODE
        if summary.get("mode") == "live_product_path" and summary.get("status") == "completed":
            return 0
        if summary.get("status") == "blocked":
            return 4
        return 2
    if args.execute_product_path:
        summary = run_product_path(
            data, output=args.output, include_controls=include_controls,
        )
        printable = {k: v for k, v in summary.items() if k not in {"results", "controls"}}
        printable["control_cases"] = len(summary.get("controls") or [])
        print(json.dumps(printable, ensure_ascii=False, indent=2))
        return 0 if summary.get("mode") == "product_path_stub" else 2
    base_url = os.environ.get("SHIYUAN_EVAL_BASE_URL", "").strip()
    model = os.environ.get("SHIYUAN_EVAL_MODEL", "").strip()
    api_key = os.environ.get("SHIYUAN_EVAL_API_KEY", "").strip()
    auth_name = args.authorized_model.strip()
    if not auth_name or not base_url or not model or not api_key:
        print(json.dumps({
            "mode": "real_model",
            "status": "未验证",
            "matched_authorized_model": False,
            "reason": "缺少 --authorized-model 或独立环境变量配置；真实模型未执行，未使用替身成绩代替。",
        }, ensure_ascii=False, indent=2))
        return 2
    if auth_name.casefold() != model.casefold():
        print(json.dumps({
            "mode": "real_model",
            "status": "授权不匹配",
            "matched_authorized_model": False,
            "authorized_model": auth_name,
            "configured_model": model,
            "reason": "独立配置的模型名称与用户明确授权的名称不一致，已拒绝发送任何请求。",
        }, ensure_ascii=False, indent=2))
        return 3
    summary = run_real_model(
        data,
        authorized_model=auth_name,
        base_url=base_url,
        model=model,
        api_key=api_key,
        output=args.output,
    )
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
