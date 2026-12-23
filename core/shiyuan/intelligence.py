"""Intelligence Provider 抽象（Phase 4B：Task 33–34）。

Core Engine 不依赖 Provider：没有模型时返回 None Provider，知识引擎照常工作。
本模块只负责“选择哪个 Provider、是否允许在这个项目/任务上使用”，
不直接实现模型调用；具体调用仍复用 knowledge / embeddings 的现有请求层。
"""

from __future__ import annotations

import json
import sqlite3

from . import embedded, knowledge, knowledge_atoms, model_settings, projects

NONE = "none"
LOCAL = "local"
EXTERNAL = "external"

# 任务级能力声明：None Provider 全部为 False；Local/External 由配置决定。
TASKS = {
    "document_summary": "supports_knowledge_extraction",
    "semantic_classification": "supports_classification",
    "knowledge_extraction": "supports_knowledge_extraction",
    "relationship_discovery": "supports_relation_extraction",
    "conflict_analysis": "supports_conflict_analysis",
    "knowledge_compilation": "supports_compilation",
    "query_expansion": "supports_query_expansion",
    "agentic_rag": "supports_agentic_rag",
}

_CAPABILITY_MATRIX = {
    NONE: {},
    LOCAL: {
        "supports_knowledge_extraction": True,
        "supports_classification": True,
        "supports_relation_extraction": True,
        "supports_conflict_analysis": False,
        "supports_compilation": True,
        "supports_query_expansion": True,
        "supports_agentic_rag": True,
        "supports_structured_output": False,
    },
    EXTERNAL: {
        "supports_knowledge_extraction": True,
        "supports_classification": True,
        "supports_relation_extraction": True,
        "supports_conflict_analysis": True,
        "supports_compilation": True,
        "supports_query_expansion": True,
        "supports_agentic_rag": True,
        "supports_structured_output": True,
    },
}


def _configured_kind(settings: dict) -> str:
    provider = settings.get("provider")
    allow_lan = bool(settings.get("allow_lan_local"))
    if provider == "openai":
        if not settings.get("model"):
            return NONE
        if model_settings.is_local_url(settings.get("base_url"), allow_lan=allow_lan):
            return LOCAL
        return EXTERNAL if (settings.get("allow_cloud") and settings.get("api_key")) else NONE
    if provider == "ollama":
        if not settings.get("model"):
            return NONE
        if settings.get("base_url") and not model_settings.is_local_url(
            settings.get("base_url"), allow_lan=allow_lan
        ):
            return EXTERNAL if settings.get("allow_cloud") else NONE
        return LOCAL
    return NONE


def _project_policy(conn: sqlite3.Connection,
                    project_id: str | None) -> str:
    if not project_id:
        return "external_allowed"
    row = conn.execute(
        "SELECT privacy_policy FROM projects WHERE project_id = ?",
        (project_id,)).fetchone()
    return row["privacy_policy"] if row is not None else "external_allowed"


def mode(conn: sqlite3.Connection, project_id: str | None = None) -> str:
    """产品层三模式：standalone / local / external（受项目隐私策略降级）。"""
    kind = _configured_kind(model_settings.load_settings(conn))
    if kind == EXTERNAL and _project_policy(conn, project_id) == "local_only":
        return LOCAL if _ollama_available(conn) else NONE
    return kind


def _ollama_available(conn: sqlite3.Connection) -> bool:
    """本地模型只看配置，不做网络探测；公网 Ollama 不得视为本地模型。"""
    settings = model_settings.load_settings(conn)
    return model_settings.is_local_ollama(settings)


def capabilities(conn: sqlite3.Connection,
                 project_id: str | None = None) -> dict:
    kind = mode(conn, project_id)
    return {
        "provider": kind,
        "capabilities": dict(_CAPABILITY_MATRIX.get(kind, {})),
        "tasks": {task: bool(_CAPABILITY_MATRIX.get(kind, {}).get(capability))
                  for task, capability in TASKS.items()},
    }


def resolve(conn: sqlite3.Connection, task: str, *,
            project_id: str | None = None,
            tier: str = "main") -> dict:
    """为任务选择 Provider；不允许时降级为 none 并给出原因。"""
    if task not in TASKS:
        return {"provider": NONE, "task": task, "allowed": False,
                "reason": "unknown_task"}
    settings = model_settings.load_slot_settings(conn, tier)
    kind = _configured_kind(settings)
    if kind == EXTERNAL and _project_policy(conn, project_id) == "local_only":
        kind = LOCAL if _local_available(conn, settings) else NONE
    allowed = bool(_CAPABILITY_MATRIX.get(kind, {}).get(TASKS[task]))
    reason = None
    if kind == NONE:
        configured = _configured_kind(settings)
        reason = ("project_local_only"
                  if configured == EXTERNAL
                  and _project_policy(conn, project_id) == "local_only"
                  else "not_enabled")
    elif not allowed:
        reason = "unsupported_without_model"
    elif kind == EXTERNAL and _project_policy(conn, project_id) == "local_only":
        reason = "project_local_only"
        allowed = False
    return {"provider": kind if allowed else NONE, "task": task,
            "allowed": allowed, "reason": reason, "tier": tier}


def _local_available(conn: sqlite3.Connection, settings: dict) -> bool:
    if model_settings.is_local_ollama(settings):
        return True
    fallback = model_settings.local_fallback_settings(model_settings.load_settings(conn))
    return fallback is not None


def health_check(conn: sqlite3.Connection,
                 project_id: str | None = None) -> dict:
    """配置层健康检查：不发起网络请求，不接触密钥明文。"""
    settings = model_settings.public_settings(conn)
    kind = mode(conn, project_id)
    configured = settings.get("provider") in {"openai", "ollama"}
    return {
        "provider": kind,
        "configured": configured,
        "has_key": bool(settings.get("has_key")),
        "model": settings.get("model") or None,
        "project_id": project_id,
        "policy": _project_policy(conn, project_id),
        "statement": "仅检查本地配置；连通性测试需要用户显式触发。",
    }


def status(conn: sqlite3.Connection) -> dict:
    """给设置页/统计接口使用的总览。"""
    return {
        "mode": mode(conn),
        "capabilities": capabilities(conn),
        "health": health_check(conn),
        "embedded": embedded.status(),
        "allowed_tasks": {task: resolve(conn, task)["allowed"] for task in TASKS},
    }


_PROMPT = (
    "你是知识抽取器。只输出 JSON 对象："
    '{"facts":[{"knowledge_type":"fact|definition|measurement|relation",'
    '"subject":"","predicate":"","value":null,"unit":"","statement":"",'
    '"quote":"","chunk_id":""}]}。'
    "statement 与 quote 必须逐字来自给定 chunk；无法确认时返回空数组。"
    "不要输出解释，不要编造 chunk_id。"
)


def extract_candidates(conn: sqlite3.Connection, asset_id: str, *,
                       limit_chunks: int = 3,
                       project_id: str | None = None) -> dict:
    """可选模型增强：从当前资产抽取候选知识，全部进入候选池，不自动晋升。

    未配置模型、项目禁止外部传输、模型异常或返回非法 JSON 时，
    返回失败状态而不影响 Core Engine。
    """
    resolved = resolve(conn, "knowledge_extraction", project_id=project_id)
    if not resolved["allowed"]:
        return {"status": "not_enabled", "reason": resolved["reason"],
                "candidates": 0, "promoted": 0}
    location = conn.execute(
        "SELECT v.version_id, l.path FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE v.asset_id = ? AND v.is_current = 1"
        "   AND l.availability = 'AVAILABLE' LIMIT 1", (asset_id,)).fetchone()
    if location is None:
        return {"status": "skipped", "reason": "no_current_version",
                "candidates": 0, "promoted": 0}
    chunks = conn.execute(
        "SELECT chunk_id, asset_id, version_id, text, page, sheet,"
        " char_start, char_end FROM chunks WHERE version_id = ?"
        " ORDER BY ordinal LIMIT ?", (location["version_id"],
                                     max(1, min(limit_chunks, 10)))).fetchall()
    if not chunks:
        return {"status": "skipped", "reason": "no_chunks",
                "candidates": 0, "promoted": 0}
    settings = model_settings.load_settings(conn)
    material = "\n\n".join(
        f"[chunk_id={chunk['chunk_id']}]\n{chunk['text'][:1200]}" for chunk in chunks)
    messages = [{"role": "system", "content": _PROMPT},
                {"role": "user", "content": material}]
    try:
        content = knowledge._request(settings, messages, knowledge.timeout())
        payload = knowledge._parse_json(content)
    except Exception as exc:
        return {"status": "failed", "reason": type(exc).__name__,
                "candidates": 0, "promoted": 0}
    by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
    source = "local_model" if resolved["provider"] == LOCAL else "external_model"
    counts = {"candidates": 0, "promoted": 0, "rejected": 0}
    for fact in (payload.get("facts") or [])[:20]:
        if not isinstance(fact, dict):
            continue
        chunk = by_id.get(str(fact.get("chunk_id") or ""))
        if chunk is None:
            continue
        result = knowledge_atoms.submit(conn, {
            "knowledge_type": fact.get("knowledge_type") or "fact",
            "subject": fact.get("subject") or "",
            "predicate": fact.get("predicate") or "",
            "value": fact.get("value"),
            "value_type": ("number" if isinstance(fact.get("value"), (int, float))
                           else "string" if fact.get("value") is not None else ""),
            "unit": fact.get("unit") or "",
            "qualifiers": fact.get("qualifiers") or {},
            "statement": fact.get("statement") or "",
        }, source=source,
            evidence=[{
                "asset_id": chunk["asset_id"], "version_id": chunk["version_id"],
                "chunk_id": chunk["chunk_id"], "page": chunk["page"],
                "sheet": chunk["sheet"], "char_start": chunk["char_start"],
                "char_end": chunk["char_end"],
                "quote": fact.get("quote") or "",
            }])
        counts["candidates"] += 1
        if result["status"] == "rejected":
            counts["rejected"] += 1
        elif result["status"] == "promoted":
            counts["promoted"] += 1
    conn.commit()
    return {"status": "ok", "provider": resolved["provider"], **counts}
