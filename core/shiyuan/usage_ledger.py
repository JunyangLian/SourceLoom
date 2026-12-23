"""模型调用、Token、费用与外部搜索持久化账本（v0.8.1 Stage 0）。

弥补原 `budget.py` 仅统计解析文件次数的缺口，为智能回答与后续认知引擎提供
统一的日级用量审计与成本上限控制。
"""

from __future__ import annotations

import os
import uuid


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return default
    return max(0, value)


def daily_llm_call_limit() -> int:
    """每日允许的模型调用次数上限；0 表示不限制。"""
    return _env_int("SHIYUAN_DAILY_LLM_CALLS", 0)


def daily_web_query_limit() -> int:
    """每日允许的外部搜索查询次数上限；默认 50，0 表示不限制。"""
    return _env_int("SHIYUAN_DAILY_WEB_QUERIES", 50)


def estimate_tokens(text: str) -> int:
    """在接口未返回精确 usage 时做保守 Token 估算（中英混合按 ~2.5 字符/token）。"""
    clean = text or ""
    if not clean:
        return 0
    return max(1, int(len(clean) / 2.5))


# 估算价目（人民币元 / 百万 Token，仅用于界面透明展示，不代表账单）。
_DEFAULT_PRICES = {
    "deepseek-chat": (2.0, 8.0),
    "kimi-k3.2-flash": (0.1, 0.4),
    "qwen-plus": (0.8, 2.0),
    "gpt-4o-mini": (1.1, 4.4),
}


def estimate_cost(model: str | None, input_tokens: int, output_tokens: int) -> float:
    """按内置估算价目或环境覆盖价目计算单次调用费用；未知模型返回 0.0。"""
    name = str(model or "").strip()
    if not name:
        return 0.0
    prices = _DEFAULT_PRICES
    raw = os.environ.get("SHIYUAN_MODEL_PRICES_JSON", "").strip()
    if raw:
        try:
            import json
            custom = json.loads(raw)
            if isinstance(custom, dict):
                prices = {
                    str(key): (float(value[0]), float(value[1]))
                    for key, value in custom.items()
                    if isinstance(value, (list, tuple)) and len(value) == 2
                }
        except (TypeError, ValueError):
            prices = _DEFAULT_PRICES
    pair = prices.get(name)
    if not pair and "/" in name:
        pair = prices.get(name.rsplit("/", 1)[-1])
    if not pair:
        return 0.0
    inp, out = pair
    return round((max(0, input_tokens) * inp + max(0, output_tokens) * out) / 1_000_000, 6)


def record(conn, *, action: str, provider: str,
           model: str | None = None,
           project_id: str | None = None,
           job_id: str | None = None,
           input_tokens: int = 0,
           output_tokens: int = 0,
           web_queries: int = 0,
           estimated_cost: float = 0.0,
           redacted: bool = False) -> str:
    usage_id = "usg_" + uuid.uuid4().hex[:16]
    conn.execute(
        "INSERT INTO cognitive_usage_ledger"
        " (usage_id, job_id, project_id, action, provider, model,"
        "  input_tokens, output_tokens, web_queries, estimated_cost, redacted)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            usage_id,
            job_id,
            project_id,
            action,
            provider,
            model,
            max(0, int(input_tokens)),
            max(0, int(output_tokens)),
            max(0, int(web_queries)),
            max(0.0, float(estimated_cost)),
            bool(redacted),
        ),
    )
    return usage_id


def daily_summary(conn, *, project_id: str | None = None) -> dict:
    """统计今日（本地数据库日期）的模型调用、Token、外搜次数与脱敏比例。"""
    params: list = []
    where = "WHERE created_at::date = CURRENT_DATE"
    if project_id:
        where += " AND project_id = ?"
        params.append(project_id)
    row = conn.execute(
        f"SELECT COUNT(*) AS calls,"
        f" COALESCE(SUM(input_tokens), 0) AS input_tokens,"
        f" COALESCE(SUM(output_tokens), 0) AS output_tokens,"
        f" COALESCE(SUM(web_queries), 0) AS web_queries,"
        f" COALESCE(SUM(estimated_cost), 0) AS estimated_cost,"
        f" COALESCE(SUM(CASE WHEN redacted THEN 1 ELSE 0 END), 0) AS redacted_calls"
        f" FROM cognitive_usage_ledger {where}",
        params,
    ).fetchone()
    by_provider = conn.execute(
        f"SELECT provider, COUNT(*) AS calls,"
        f" COALESCE(SUM(input_tokens), 0) AS input_tokens,"
        f" COALESCE(SUM(output_tokens), 0) AS output_tokens"
        f" FROM cognitive_usage_ledger {where}"
        f" GROUP BY provider ORDER BY provider",
        params,
    ).fetchall()
    return {
        "project_id": project_id,
        "calls": int(row["calls"] or 0),
        "input_tokens": int(row["input_tokens"] or 0),
        "output_tokens": int(row["output_tokens"] or 0),
        "web_queries": int(row["web_queries"] or 0),
        "estimated_cost": round(float(row["estimated_cost"] or 0.0), 6),
        "redacted_calls": int(row["redacted_calls"] or 0),
        "limits": {
            "daily_llm_calls": daily_llm_call_limit(),
            "daily_web_queries": daily_web_query_limit(),
        },
        "by_provider": [dict(item) for item in by_provider],
    }


def check_budget(conn, action: str, *, project_id: str | None = None) -> dict:
    """检查今日调用是否触达上限；返回 allowed 与 reason。"""
    summary = daily_summary(conn, project_id=project_id)
    if action == "llm_call":
        limit = daily_llm_call_limit()
        if limit > 0 and summary["calls"] >= limit:
            return {"allowed": False, "reason": "daily_llm_call_limit_reached",
                    "used": summary["calls"], "limit": limit}
    elif action == "web_search":
        limit = daily_web_query_limit()
        if limit > 0 and summary["web_queries"] >= limit:
            return {"allowed": False, "reason": "daily_web_query_limit_reached",
                    "used": summary["web_queries"], "limit": limit}
    return {"allowed": True, "reason": None}
