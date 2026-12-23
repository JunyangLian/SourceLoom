"""生成式模型配置（从已退出的问答模块中保留的公共部分）。

SourceLoom 不再是聊天产品；这里只保留知识增强、Provider 选择与设置页共用的
模型配置读写和密钥保护，不包含任何聊天/答案生成逻辑。
"""

from __future__ import annotations

import ipaddress
import json
import sqlite3
from urllib.parse import urlparse

from . import secrets_store

SETTINGS_KEY = "answer"
PROVIDERS = {"extractive", "openai", "ollama"}
FAST_PROVIDERS = {"openai", "ollama"}
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_PRIVATE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


def is_local_url(base_url: str | None, *, allow_lan: bool = False) -> bool:
    """判断模型服务地址是否指向本机回环地址（可选放行 RFC1918 私网）。"""
    raw = (base_url or "").strip()
    if not raw:
        return False
    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if host in _LOCAL_HOSTS:
        return True
    if not allow_lan or not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in network for network in _PRIVATE_NETWORKS)


def is_local_ollama(settings: dict) -> bool:
    """只有未填 base_url 或满足本机/私网白名单约束的 Ollama 才可视为本地模型。"""
    if settings.get("provider") != "ollama" or not str(settings.get("model") or "").strip():
        return False
    base_url = str(settings.get("base_url") or "").strip()
    if not base_url:
        return True
    return is_local_url(base_url, allow_lan=bool(settings.get("allow_lan_local")))


def uses_ollama_protocol(settings: dict) -> bool:
    """是否使用 Ollama 原生 `/api/chat` 协议（而非 OpenAI `/chat/completions`）。

    兼容两种写法：
    1. 旧配置 `provider == "ollama"`（除非地址显式带 `/v1` OpenAI 兼容后缀）；
    2. 统一「软件本身 + 大模型」模式下填入本机 `:11434` 根地址（未带 `/v1`）。
    """
    raw = (settings.get("base_url") or "").strip()
    provider = settings.get("provider")
    if not raw:
        return provider == "ollama"
    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return provider == "ollama"
    path = (parsed.path or "").rstrip("/")
    if path.endswith("/v1"):
        return False
    if provider == "ollama":
        return True
    return is_local_url(raw) and parsed.port == 11434 and path == ""

DEFAULT_SETTINGS = {
    "provider": "extractive",
    "base_url": "",
    "model": "",
    "api_key": "",
    "allow_cloud": False,
    "top_k": 6,
    "reasoning_effort": "low",
    "max_tokens": 1600,
    "fast_enabled": False,
    "fast_provider": "openai",
    "fast_base_url": "",
    "fast_model": "",
    "fast_api_key": "",
    "local_fallback_enabled": False,
    "local_fallback_base_url": "",
    "local_fallback_model": "",
    "allow_lan_local": False,
}


def load_settings(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    settings = dict(DEFAULT_SETTINGS)
    if row is not None:
        try:
            stored = json.loads(row["value"])
        except (TypeError, ValueError):
            stored = {}
        if isinstance(stored, dict):
            settings.update({key: stored[key] for key in DEFAULT_SETTINGS if key in stored})
    if settings["provider"] not in PROVIDERS:
        settings["provider"] = "extractive"
    try:
        settings["top_k"] = max(1, min(int(settings["top_k"]), 12))
    except (TypeError, ValueError):
        settings["top_k"] = 6
    if settings.get("reasoning_effort") not in {"low", "high", "max"}:
        settings["reasoning_effort"] = "low"
    try:
        settings["max_tokens"] = max(200, min(int(settings.get("max_tokens") or 1600), 4000))
    except (TypeError, ValueError):
        settings["max_tokens"] = 1600
    settings["allow_cloud"] = bool(settings["allow_cloud"])
    settings["fast_enabled"] = bool(settings.get("fast_enabled"))
    settings["local_fallback_enabled"] = bool(settings.get("local_fallback_enabled"))
    settings["allow_lan_local"] = bool(settings.get("allow_lan_local"))
    if settings.get("fast_provider") not in FAST_PROVIDERS:
        settings["fast_provider"] = "openai"
    for key in ("fast_base_url", "fast_model", "local_fallback_base_url", "local_fallback_model"):
        settings[key] = str(settings.get(key) or "").strip()
    for key in ("api_key", "fast_api_key"):
        if settings.get(key):
            try:
                settings[key] = secrets_store.unprotect(settings[key])
            except secrets_store.SecretError:
                settings[key] = ""
    return settings


def public_settings(conn: sqlite3.Connection) -> dict:
    settings = load_settings(conn)
    has_key = bool(settings.pop("api_key", ""))
    has_fast_key = bool(settings.pop("fast_api_key", ""))
    settings["has_key"] = has_key
    settings["has_fast_key"] = has_fast_key
    return settings


def load_slot_settings(conn: sqlite3.Connection, tier: str = "main") -> dict:
    """返回指定模型槽位的有效配置；fast 槽位未启用或未填模型时回退 main。"""
    settings = load_settings(conn)
    settings["tier"] = "main"
    if tier != "fast":
        return settings
    if not settings.get("fast_enabled") or not settings.get("fast_model"):
        settings["tier"] = "fast"
        settings["fast_fallback_to_main"] = True
        return settings
    main_key = settings.get("api_key", "")
    fast_provider = settings.get("fast_provider") or "openai"
    fast_base_url = settings.get("fast_base_url") or ""
    same_provider = fast_provider == settings.get("provider")
    inherit_main_endpoint = (not fast_base_url) and same_provider
    fast = dict(settings)
    fast.update({
        "provider": fast_provider,
        "base_url": (settings.get("base_url") or "") if inherit_main_endpoint else fast_base_url,
        "model": settings.get("fast_model") or "",
        "api_key": settings.get("fast_api_key") or (main_key if inherit_main_endpoint else ""),
        "tier": "fast",
        "fast_fallback_to_main": False,
    })
    return fast


def local_fallback_settings(settings: dict) -> dict | None:
    """从主配置取出可用的私有兜底槽位；未启用或地址不满足本机/私网约束时返回 None。"""
    if not settings.get("local_fallback_enabled"):
        return None
    model = str(settings.get("local_fallback_model") or "").strip()
    if not model:
        return None
    base_url = str(settings.get("local_fallback_base_url") or "").strip()
    if base_url and not is_local_url(base_url, allow_lan=bool(settings.get("allow_lan_local"))):
        return None
    return {
        **settings,
        "provider": "ollama",
        "base_url": base_url or "http://127.0.0.1:11434",
        "model": model,
        "api_key": "",
        "tier": "local_fallback",
    }


def update_settings(conn: sqlite3.Connection, payload: dict) -> dict:
    settings = load_settings(conn)
    provider = payload.get("provider")
    if provider is not None:
        if provider not in PROVIDERS:
            raise ValueError("未知的回答提供商")
        settings["provider"] = provider
    for key in ("base_url", "model"):
        if key in payload and payload[key] is not None:
            settings[key] = str(payload[key]).strip()
    if payload.get("allow_cloud") is not None:
        settings["allow_cloud"] = bool(payload["allow_cloud"])
    if payload.get("top_k") is not None:
        try:
            settings["top_k"] = max(1, min(int(payload["top_k"]), 12))
        except (TypeError, ValueError) as exc:
            raise ValueError("top_k 必须是数字") from exc
    if payload.get("reasoning_effort") is not None:
        effort = str(payload["reasoning_effort"]).strip().lower()
        if effort not in {"low", "high", "max"}:
            raise ValueError("推理强度必须是 low、high 或 max")
        settings["reasoning_effort"] = effort
    if payload.get("max_tokens") is not None:
        try:
            settings["max_tokens"] = max(200, min(int(payload["max_tokens"]), 4000))
        except (TypeError, ValueError) as exc:
            raise ValueError("max_tokens 必须是数字") from exc
    if payload.get("fast_provider") is not None:
        fast_provider = str(payload["fast_provider"]).strip()
        if fast_provider not in FAST_PROVIDERS:
            raise ValueError("未知的快速模型提供商")
        settings["fast_provider"] = fast_provider
    for key in ("fast_base_url", "fast_model", "local_fallback_base_url", "local_fallback_model"):
        if key in payload and payload[key] is not None:
            settings[key] = str(payload[key]).strip()
    for key in ("fast_enabled", "local_fallback_enabled", "allow_lan_local"):
        if payload.get(key) is not None:
            settings[key] = bool(payload[key])
    if payload.get("clear_key"):
        settings["api_key"] = ""
    elif payload.get("api_key"):
        settings["api_key"] = secrets_store.protect(str(payload["api_key"]).strip())
    elif settings.get("api_key"):
        settings["api_key"] = secrets_store.protect(settings["api_key"])
    if payload.get("clear_fast_key"):
        settings["fast_api_key"] = ""
    elif payload.get("fast_api_key"):
        settings["fast_api_key"] = secrets_store.protect(str(payload["fast_api_key"]).strip())
    elif settings.get("fast_api_key"):
        settings["fast_api_key"] = secrets_store.protect(settings["fast_api_key"])
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, json.dumps(settings, ensure_ascii=False)),
    )
    conn.commit()
    return public_settings(conn)
