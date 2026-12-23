"""统一隐私与外发脱敏门禁（v0.8.1 Stage 0）。

职责：
1. 在任何云端模型推理或外部请求发出前，强制复核项目 `local_only` 隐私策略；
2. 即便调用方未显式传入 `project_id`（例如全局/单库智能回答），只要命中资产或数据源
   关联到任意活跃的 `local_only` 项目，同样识别并阻断云端外发，自动回退本地模型或确定性链路；
3. 复用 `redaction.py` 提供多段共享映射表的外发前自动脱敏与返回后本地还原。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Iterable

from . import intelligence, model_settings, redaction

CLOUD_REDACTION_KEY = "cloud_redaction_policy"
DEFAULT_CLOUD_REDACTION = {
    "enabled": False,
}


def load_cloud_redaction_policy(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?",
        (CLOUD_REDACTION_KEY,),
    ).fetchone()
    policy = dict(DEFAULT_CLOUD_REDACTION)
    policy["preset"] = "strict_pii"
    if row is not None:
        try:
            stored = json.loads(row["value"])
        except (TypeError, ValueError):
            stored = {}
        if isinstance(stored, dict) and isinstance(stored.get("enabled"), bool):
            policy["enabled"] = stored["enabled"]
        if isinstance(stored, dict) and stored.get("preset") in redaction.REDACTION_PRESETS:
            policy["preset"] = stored["preset"]
    return policy


def update_cloud_redaction_policy(
    conn: sqlite3.Connection,
    enabled: bool,
    *,
    preset: str | None = None,
) -> dict:
    if preset is not None and preset not in redaction.REDACTION_PRESETS:
        raise ValueError("脱敏预设只能是 strict_pii 或 full_entity")
    existing = load_cloud_redaction_policy(conn)
    effective_preset = preset if preset is not None else (existing.get("preset") or "strict_pii")
    policy = {"enabled": bool(enabled), "preset": effective_preset}
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (CLOUD_REDACTION_KEY, json.dumps(policy)),
    )
    conn.commit()
    return policy


def project_is_local_only(conn: sqlite3.Connection, project_id: str | None) -> bool:
    if not project_id:
        return False
    row = conn.execute(
        "SELECT privacy_policy FROM projects WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    return row is not None and row["privacy_policy"] == "local_only"


def source_has_local_only_project(conn: sqlite3.Connection, source_id: str | None) -> bool:
    """检查指定数据源是否被任何活跃的 local_only 项目直接引用。"""
    if not source_id:
        return False
    row = conn.execute(
        "SELECT 1 FROM project_sources ps"
        " JOIN projects p ON p.project_id = ps.project_id"
        " WHERE ps.source_id = ? AND p.status = 'active' AND p.privacy_policy = 'local_only'"
        " LIMIT 1",
        (source_id,),
    ).fetchone()
    return row is not None


def local_only_asset_ids(conn: sqlite3.Connection,
                         asset_ids: Iterable[str]) -> set[str]:
    """返回给定资产集合中，隶属任一活跃 local_only 项目（非 excluded）的资产 ID。"""
    cleaned = sorted({str(aid) for aid in asset_ids if aid})
    if not cleaned:
        return set()
    placeholders = ",".join("?" for _ in cleaned)
    rows = conn.execute(
        f"SELECT DISTINCT pa.asset_id FROM project_assets pa"
        f" JOIN projects p ON p.project_id = pa.project_id"
        f" WHERE pa.asset_id IN ({placeholders})"
        f" AND pa.membership_type != 'excluded'"
        f" AND p.status = 'active' AND p.privacy_policy = 'local_only'",
        cleaned,
    ).fetchall()
    found = {row["asset_id"] for row in rows}
    # 同时检查仅通过 project_sources 关联、尚未物化到 project_assets 的情况
    source_rows = conn.execute(
        f"SELECT DISTINCT l.asset_id FROM asset_locations l"
        f" JOIN project_sources ps ON ps.source_id = l.source_id"
        f" JOIN projects p ON p.project_id = ps.project_id"
        f" WHERE l.asset_id IN ({placeholders})"
        f" AND p.status = 'active' AND p.privacy_policy = 'local_only'"
        f" AND (ps.path_prefix = '' OR l.rel_path LIKE ps.path_prefix || '%')",
        cleaned,
    ).fetchall()
    found.update(row["asset_id"] for row in source_rows)
    return found


def authorize_model(conn: sqlite3.Connection, task: str, *,
                    project_id: str | None = None,
                    source_id: str | None = None,
                    asset_ids: Iterable[str] | None = None,
                    tier: str = "main") -> dict:
    """统一判断给定任务与上下文是否允许调用外部/本地模型。

    返回：
    - allowed: bool
    - provider: "none" | "local" | "external"
    - reason: str | None（拒绝或降级原因）
    - privacy_blocked: bool（是否因 local_only 策略阻断了云端外发）
    - blocked_assets: list[str]
    """
    resolved = intelligence.resolve(conn, task, project_id=project_id, tier=tier)
    provider = resolved["provider"]
    privacy_blocked = resolved.get("reason") == "project_local_only"
    blocked_assets: list[str] = []
    slot_settings = model_settings.load_slot_settings(conn, tier)
    main_settings = model_settings.load_settings(conn)

    if provider == intelligence.EXTERNAL:
        if project_is_local_only(conn, project_id):
            privacy_blocked = True
        elif source_has_local_only_project(conn, source_id):
            privacy_blocked = True
        if asset_ids is not None:
            blocked = local_only_asset_ids(conn, asset_ids)
            if blocked:
                privacy_blocked = True
                blocked_assets = sorted(blocked)

        if privacy_blocked:
            # 私有部署兜底优先于主配置 Ollama；均不可用时降级为 none
            fallback = model_settings.local_fallback_settings(main_settings)
            if fallback is not None:
                return {
                    "allowed": True,
                    "provider": intelligence.LOCAL,
                    "reason": "project_local_only_fallback_slot",
                    "privacy_blocked": True,
                    "blocked_assets": blocked_assets,
                    "settings": fallback,
                }
            if model_settings.is_local_ollama(main_settings):
                return {
                    "allowed": True,
                    "provider": intelligence.LOCAL,
                    "reason": "project_local_only_fallback_local",
                    "privacy_blocked": True,
                    "blocked_assets": blocked_assets,
                    "settings": main_settings,
                }
            return {
                "allowed": False,
                "provider": intelligence.NONE,
                "reason": "project_local_only",
                "privacy_blocked": True,
                "blocked_assets": blocked_assets,
                "settings": None,
            }

    # 主配置为外部模型但项目/资产属于 local_only：即使 intelligence.resolve 已因存在
    # 私有兜底槽位返回 LOCAL，也必须在此显式切换到兜底槽位配置并保留降级原因。
    local_only_context = (
        project_is_local_only(conn, project_id)
        or source_has_local_only_project(conn, source_id)
    )
    if asset_ids is not None:
        blocked = local_only_asset_ids(conn, asset_ids)
        if blocked:
            local_only_context = True
            blocked_assets = sorted(blocked)
    if local_only_context and intelligence._configured_kind(main_settings) == intelligence.EXTERNAL:
        fallback = model_settings.local_fallback_settings(main_settings)
        if fallback is not None:
            return {
                "allowed": True,
                "provider": intelligence.LOCAL,
                "reason": "project_local_only_fallback_slot",
                "privacy_blocked": True,
                "blocked_assets": blocked_assets,
                "settings": fallback,
            }
        if provider == intelligence.LOCAL and model_settings.is_local_ollama(main_settings):
            return {
                "allowed": True,
                "provider": intelligence.LOCAL,
                "reason": "project_local_only_fallback_local",
                "privacy_blocked": True,
                "blocked_assets": blocked_assets,
                "settings": main_settings,
            }
        return {
            "allowed": False,
            "provider": intelligence.NONE,
            "reason": "project_local_only",
            "privacy_blocked": True,
            "blocked_assets": blocked_assets,
            "settings": None,
        }

    return {
        "allowed": bool(resolved["allowed"]),
        "provider": provider,
        "reason": resolved.get("reason"),
        "privacy_blocked": privacy_blocked,
        "blocked_assets": blocked_assets,
        "settings": slot_settings if resolved["allowed"] else None,
    }


def redact_batch_for_cloud(conn: sqlite3.Connection,
                           texts: list[str]) -> dict:
    """对发往云端模型的多段文本执行统一映射脱敏，确保跨段占位符一致。

    返回：
    - texts: 脱敏后的文本列表（长度与输入一致）
    - mapping: 合并后的映射表（供 restore_from_cloud 使用）
    - style: 占位符风格（bracket / plain）
    - redacted_count: 替换掉的敏感项数量
    """
    if not texts:
        return {"texts": [], "mapping": [], "style": "bracket", "redacted_count": 0}
    base_settings = redaction.load_settings(conn)
    style = base_settings.get("placeholder_style", "bracket")
    policy = load_cloud_redaction_policy(conn)
    preset = policy.get("preset") or "strict_pii"
    settings = redaction.preset_settings(preset, placeholder_style=style)
    terms = redaction.list_terms(conn, enabled_only=True)["items"] if preset == "full_entity" else []
    separator = "\n<<<SHIYUAN_BATCH_SEP_9f2a7c>>>\n"
    joined = separator.join(texts)
    result = redaction.apply(joined, settings=settings, terms=terms)
    split_texts = result["redacted_text"].split(separator)
    if len(split_texts) != len(texts):
        # 极端情况下原文包含分隔符时退回逐段脱敏并合并映射
        split_texts = []
        mapping: list[dict] = []
        seen: set[str] = set()
        for item in texts:
            single = redaction.apply(item, settings=settings, terms=terms)
            split_texts.append(single["redacted_text"])
            for entry in single["mapping"]:
                if entry["placeholder"] not in seen:
                    seen.add(entry["placeholder"])
                    mapping.append(entry)
        return {
            "texts": split_texts,
            "mapping": mapping,
            "style": style,
            "redacted_count": len(mapping),
        }
    return {
        "texts": split_texts,
        "mapping": result["mapping"],
        "style": style,
        "redacted_count": len(result["mapping"]),
    }


def restore_from_cloud(text: str, mapping: list[dict],
                       style: str = "bracket") -> str:
    """把云端模型回复中的脱敏占位符还原为本地原值；无映射时原样返回。"""
    if not text or not mapping:
        return text
    try:
        return redaction.restore_text(text, mapping, style=style)["restored_text"]
    except ValueError:
        return text
