"""M3 懒加载 Skills（程序性记忆）：最多动态激活 1–2 个只读 SOP，严防 Harness Tax。"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .. import store
from .models import PaError

SkillScopeType = Literal["global", "task", "topic"]


class SkillCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    trigger_keywords: list[str] = Field(default_factory=list, max_length=20)
    prompt_template: str = Field(min_length=1, max_length=4000)
    allowed_tools: list[str] = Field(default_factory=list, max_length=8)
    scope_type: SkillScopeType = "global"
    scope_task_id: str | None = Field(default=None, max_length=64)
    enabled: bool = True


class SkillUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    trigger_keywords: list[str] | None = Field(default=None, max_length=20)
    prompt_template: str | None = Field(default=None, min_length=1, max_length=4000)
    allowed_tools: list[str] | None = Field(default=None, max_length=8)
    scope_type: SkillScopeType | None = None
    scope_task_id: str | None = Field(default=None, max_length=64)
    enabled: bool | None = None


BUILTIN_SKILLS: tuple[dict[str, Any], ...] = (
    {
        "slug": "version-diff-audit",
        "name": "多版本差异核查",
        "description": "按条款对比新旧版本，输出变更表与生效状态。",
        "trigger_keywords": ["版本差异", "新旧版本", "变更对比", "多版本", "版本核查"],
        "prompt_template": (
            "按条款逐项对比新旧版本：先列变更表（条款、旧版、新版、变更类型），"
            "再标注每份文档的生效状态（现行/讨论稿/已撤销），引用必须使用 E# 编号。"
        ),
        "allowed_tools": ["search_kb", "read_chunk_window", "compare_versions", "verify_draft_claims"],
    },
    {
        "slug": "batch-scope-check",
        "name": "跨批次适用范围审计",
        "description": "逐条区分不同批次/轮次/日期的适用边界，标注讨论稿与未定项。",
        "trigger_keywords": ["跨批次", "批次适用", "适用范围", "批次范围", "轮次范围"],
        "prompt_template": (
            "逐条区分不同批次/轮次/日期的适用边界，明确哪些是现行规定、哪些是讨论稿或未定项，"
            "不得跨批次套用条件，引用必须使用 E# 编号。"
        ),
        "allowed_tools": ["search_kb", "read_chunk_window", "verify_draft_claims"],
    },
    {
        "slug": "evidence-inventory",
        "name": "资料证据清单汇总",
        "description": "按主题汇总关键事实、数值、出处页码与缺失依据。",
        "trigger_keywords": ["证据清单", "资料汇总", "出处清单", "证据汇总", "缺失依据"],
        "prompt_template": (
            "按主题汇总关键事实、数值、出处页码/工作表与缺失依据；每条事实必须给出 E# 编号与原文子串，"
            "找不到依据时诚实标注缺口。"
        ),
        "allowed_tools": ["search_kb", "read_chunk_window", "verify_draft_claims"],
    },
)


def _loads_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x or "").strip()]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x) for x in parsed if str(x or "").strip()]
        except ValueError:
            return []
    return []


def _normalize_slug(raw: str | None, name: str) -> str:
    text = (raw or "").strip().lower()
    text = re.sub(r"[^a-z0-9\-]+", "-", text).strip("-")
    if text:
        return text[:64]
    ascii_name = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    if ascii_name:
        return ascii_name[:64]
    return "skill-" + store.new_id("x")[2:8]


def _validate_tools(tools: list[str]) -> list[str]:
    from . import agent_loop

    cleaned: list[str] = []
    for tool in tools:
        name = str(tool or "").strip()
        if not name:
            continue
        allowed_names = set(agent_loop.TOOL_NAMES) | set(agent_loop.TABLE_TOOL_NAMES)
        if name not in allowed_names:
            raise PaError(400, "invalid_tool", f"技能只能使用已注册的只读工具，拒绝：{name}")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def _project_skill(row) -> dict[str, Any]:
    return {
        "skill_id": row["skill_id"],
        "slug": row["slug"],
        "name": row["name"],
        "description": row["description"],
        "trigger_keywords": _loads_list(row["trigger_keywords_json"]),
        "prompt_template": row["prompt_template"],
        "allowed_tools": _loads_list(row["allowed_tools_json"]),
        "scope_type": row["scope_type"],
        "scope_task_id": row["scope_task_id"],
        "is_builtin": bool(row["is_builtin"]),
        "enabled": bool(row["enabled"]),
        "usage_count": int(row["usage_count"] or 0),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def ensure_builtin_skills(conn) -> int:
    """首次查询时幂等播种 3 个内置只读模板 Skill。"""
    created = 0
    with conn:
        for item in BUILTIN_SKILLS:
            exists = conn.execute(
                "SELECT 1 FROM pa_skills WHERE slug = ? LIMIT 1", (item["slug"],)
            ).fetchone()
            if exists is not None:
                continue
            conn.execute(
                "INSERT INTO pa_skills (skill_id, slug, name, description, trigger_keywords_json,"
                " prompt_template, allowed_tools_json, scope_type, is_builtin, enabled, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'global', TRUE, TRUE, ?, ?)"
                " ON CONFLICT (slug) DO NOTHING",
                (
                    store.new_id("paskill"),
                    item["slug"],
                    item["name"],
                    item["description"],
                    json.dumps(item["trigger_keywords"], ensure_ascii=False),
                    item["prompt_template"],
                    json.dumps(_validate_tools(item["allowed_tools"]), ensure_ascii=False),
                    store.now_iso_us(),
                    store.now_iso_us(),
                ),
            )
            created += 1
    return created


def list_skills(conn, *, include_disabled: bool = True) -> dict[str, Any]:
    ensure_builtin_skills(conn)
    sql = "SELECT * FROM pa_skills"
    if not include_disabled:
        sql += " WHERE enabled = TRUE"
    sql += " ORDER BY is_builtin DESC, name ASC"
    rows = conn.execute(sql).fetchall()
    return {"items": [_project_skill(r) for r in rows], "total": len(rows)}


def _require_skill(conn, skill_id: str):
    row = conn.execute("SELECT * FROM pa_skills WHERE skill_id = ?", (skill_id,)).fetchone()
    if row is None:
        raise PaError(404, "skill_not_found", "技能不存在")
    return row


def _unique_slug(conn, base: str, *, exclude_id: str | None = None) -> str:
    candidate = base
    n = 1
    while True:
        row = conn.execute(
            "SELECT skill_id FROM pa_skills WHERE slug = ?", (candidate,)
        ).fetchone()
        if row is None or (exclude_id and row["skill_id"] == exclude_id):
            return candidate
        n += 1
        candidate = f"{base}-{n}"[:64]


def create_skill(conn, raw: SkillCreateRequest | dict[str, Any]) -> dict[str, Any]:
    req = raw if isinstance(raw, SkillCreateRequest) else SkillCreateRequest.model_validate(raw)
    ensure_builtin_skills(conn)
    tools = _validate_tools(req.allowed_tools)
    now = store.now_iso_us()
    with conn:
        slug = _unique_slug(conn, _normalize_slug(req.slug, req.name))
        skill_id = store.new_id("paskill")
        conn.execute(
            "INSERT INTO pa_skills (skill_id, slug, name, description, trigger_keywords_json,"
            " prompt_template, allowed_tools_json, scope_type, scope_task_id, is_builtin, enabled,"
            " usage_count, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, FALSE, ?, 0, ?, ?)",
            (
                skill_id, slug, req.name.strip(), req.description.strip(),
                json.dumps(req.trigger_keywords, ensure_ascii=False),
                req.prompt_template.strip(),
                json.dumps(tools, ensure_ascii=False),
                req.scope_type, req.scope_task_id, bool(req.enabled), now, now,
            ),
        )
    return _project_skill(_require_skill(conn, skill_id))


def update_skill(conn, skill_id: str, raw: SkillUpdateRequest | dict[str, Any]) -> dict[str, Any]:
    req = raw if isinstance(raw, SkillUpdateRequest) else SkillUpdateRequest.model_validate(raw)
    ensure_builtin_skills(conn)
    now = store.now_iso_us()
    with conn:
        row = _require_skill(conn, skill_id)
        tools = (
            _validate_tools(req.allowed_tools)
            if req.allowed_tools is not None
            else _loads_list(row["allowed_tools_json"])
        )
        conn.execute(
            "UPDATE pa_skills SET name = ?, description = ?, trigger_keywords_json = ?,"
            " prompt_template = ?, allowed_tools_json = ?, scope_type = ?, scope_task_id = ?,"
            " enabled = ?, updated_at = ? WHERE skill_id = ?",
            (
                (req.name.strip() if req.name is not None else row["name"]),
                (req.description.strip() if req.description is not None else row["description"]),
                json.dumps(
                    req.trigger_keywords if req.trigger_keywords is not None
                    else _loads_list(row["trigger_keywords_json"]),
                    ensure_ascii=False,
                ),
                (req.prompt_template.strip() if req.prompt_template is not None else row["prompt_template"]),
                json.dumps(tools, ensure_ascii=False),
                (req.scope_type if req.scope_type is not None else row["scope_type"]),
                (req.scope_task_id if req.scope_task_id is not None else row["scope_task_id"]),
                (bool(req.enabled) if req.enabled is not None else bool(row["enabled"])),
                now,
                skill_id,
            ),
        )
    return _project_skill(_require_skill(conn, skill_id))


def delete_skill(conn, skill_id: str) -> dict[str, Any]:
    ensure_builtin_skills(conn)
    now = store.now_iso_us()
    with conn:
        row = _require_skill(conn, skill_id)
        if bool(row["is_builtin"]):
            conn.execute(
                "UPDATE pa_skills SET enabled = FALSE, updated_at = ? WHERE skill_id = ?",
                (now, skill_id),
            )
            return {"skill_id": skill_id, "deleted": False, "disabled": True, "is_builtin": True}
        conn.execute("DELETE FROM pa_skills WHERE skill_id = ?", (skill_id,))
    return {"skill_id": skill_id, "deleted": True, "disabled": False, "is_builtin": False}


def activate_skills(
    conn,
    message: str,
    *,
    max_active: int = 2,
    task_id: str | None = None,
) -> list[dict[str, Any]]:
    """按显式 /slug、@名称 与关键词匹配，最多激活 1–2 个启用中的 Skill。"""
    ensure_builtin_skills(conn)
    text = str(message or "")
    rows = conn.execute(
        "SELECT * FROM pa_skills WHERE enabled = TRUE ORDER BY is_builtin DESC, name ASC"
    ).fetchall()
    skills = [_project_skill(r) for r in rows]
    explicit: list[tuple[int, dict[str, Any]]] = []
    keyword: list[tuple[int, dict[str, Any]]] = []
    low = text.lower()
    for sk in skills:
        if sk["scope_type"] == "task" and task_id and sk["scope_task_id"] and sk["scope_task_id"] != task_id:
            continue
        slug = sk["slug"].lower()
        if f"/{slug}" in low or f"@{sk['name']}" in text or f"@{slug}" in low:
            explicit.append((100, {**sk, "activation_reason": "explicit"}))
            continue
        score = sum(1 for kw in sk["trigger_keywords"] if kw and kw in text)
        if score > 0:
            keyword.append((score, {**sk, "activation_reason": "keyword"}))
    keyword.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    ordered = explicit + keyword
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _, sk in ordered:
        if sk["skill_id"] in seen:
            continue
        seen.add(sk["skill_id"])
        selected.append(sk)
        if len(selected) >= max(1, min(int(max_active), 2)):
            break
    return selected


def save_as_skill(
    conn,
    conversation_id: str,
    message_id: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把一条满意的回答流程一键提炼保存为个人 Skill。"""
    payload = payload or {}
    msg = conn.execute(
        "SELECT * FROM pa_messages WHERE conversation_id = ? AND message_id = ?",
        (conversation_id, message_id),
    ).fetchone()
    if msg is None:
        raise PaError(404, "message_not_found", "未找到要保存为技能的回答")
    content = " ".join(str(msg["content"] or "").split())
    if not content:
        raise PaError(400, "empty_message", "该回答没有可提炼的正文")
    name = str(payload.get("name") or "").strip() or f"流程技能：{content[:18]}"
    description = str(payload.get("description") or "").strip() or f"从对话回答提炼：{content[:60]}"
    prompt_template = str(payload.get("prompt_template") or "").strip() or (
        f"按以下已验证的流程回答同类问题：\n{content[:600]}\n"
        "要求：只依据编号证据 E#，逐条核验数值、单位与文档状态，缺少依据时诚实说明缺口。"
    )
    raw_keywords = payload.get("trigger_keywords")
    if isinstance(raw_keywords, list) and raw_keywords:
        keywords = [str(k).strip() for k in raw_keywords if str(k or "").strip()][:20]
    else:
        keywords = [w for w in re.findall(r"[\u4e00-\u9fff]{2,6}|[A-Za-z][A-Za-z0-9_\-]{2,}", name)[:6]]
    allowed = payload.get("allowed_tools")
    tools = _validate_tools([str(t) for t in allowed]) if isinstance(allowed, list) else []
    return create_skill(conn, SkillCreateRequest(
        slug=payload.get("slug") or None,
        name=name[:120],
        description=description[:400],
        trigger_keywords=keywords,
        prompt_template=prompt_template[:4000],
        allowed_tools=tools,
        scope_type="global",
        enabled=True,
    ))
