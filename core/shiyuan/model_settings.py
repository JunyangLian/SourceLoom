"""生成式模型配置（从已退出的问答模块中保留的公共部分）。

SourceLoom 不再是聊天产品；这里只保留知识增强、Provider 选择与设置页共用的
模型配置读写和密钥保护，不包含任何聊天/答案生成逻辑。
"""

from __future__ import annotations

import json
import sqlite3
from urllib.parse import urlparse

from . import secrets_store

SETTINGS_KEY = "answer"
PROVIDERS = {"extractive", "openai", "ollama"}
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_local_url(base_url: str | None) -> bool:
    """判断模型服务地址是否指向本机回环地址。"""
    raw = (base_url or "").strip()
    if not raw:
        return False
    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return host in _LOCAL_HOSTS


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
    if settings.get("api_key"):
        try:
            settings["api_key"] = secrets_store.unprotect(settings["api_key"])
        except secrets_store.SecretError:
            settings["api_key"] = ""
    return settings


def public_settings(conn: sqlite3.Connection) -> dict:
    settings = load_settings(conn)
    has_key = bool(settings.pop("api_key", ""))
    settings["has_key"] = has_key
    return settings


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
    if payload.get("clear_key"):
        settings["api_key"] = ""
    elif payload.get("api_key"):
        settings["api_key"] = secrets_store.protect(str(payload["api_key"]).strip())
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, json.dumps(settings, ensure_ascii=False)),
    )
    conn.commit()
    return public_settings(conn)
