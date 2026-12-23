"""M5.1 受控 MCP Client 注册表与 M5.2 统一写操作 HITL 审批门禁（纯离线 / Mock 验证）。

安全约束：
- 不连接任何真实外部服务，不安装第三方 MCP Server；工具由宿主显式注册 handler；
- 每个工具必须显式声明 read_only / allow_cloud / requires_approval / timeout_s；
- 未显式 read_only=True 的工具强制 requires_approval=True；
- 凭证仅通过 secrets_store 在工具执行边界注入，永不进入模型 Prompt 或工具回显文本；
- local_only 上下文下 allow_cloud=False 的工具硬拦截。
"""

from __future__ import annotations

import concurrent.futures
import copy
from dataclasses import dataclass, field
from typing import Any, Callable

from .models import PaError

DEFAULT_TIMEOUT_S = 30


@dataclass
class McpToolSpec:
    name: str
    description: str = ""
    read_only: bool = False
    allow_cloud: bool = False
    requires_approval: bool | None = None
    timeout_s: int = DEFAULT_TIMEOUT_S
    server: str = "local-mock"
    handler: Callable[[dict[str, Any], dict[str, str]], Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def normalized(self) -> "McpToolSpec":
        requires = self.requires_approval
        if requires is None:
            requires = False if self.read_only else True
        elif not self.read_only and not requires:
            # 非只读工具不得通过显式 False 绕过审批
            requires = True
        timeout = max(1, min(int(self.timeout_s or DEFAULT_TIMEOUT_S), 120))
        return McpToolSpec(
            name=str(self.name or "").strip(),
            description=str(self.description or "").strip(),
            read_only=bool(self.read_only),
            allow_cloud=bool(self.allow_cloud),
            requires_approval=bool(requires),
            timeout_s=timeout,
            server=str(self.server or "local-mock"),
            handler=self.handler,
            metadata=dict(self.metadata or {}),
        )

    def public_dict(self) -> dict[str, Any]:
        spec = self.normalized()
        return {
            "name": spec.name,
            "description": spec.description,
            "read_only": spec.read_only,
            "allow_cloud": spec.allow_cloud,
            "requires_approval": spec.requires_approval,
            "timeout_s": spec.timeout_s,
            "server": spec.server,
        }


_REGISTRY: dict[str, McpToolSpec] = {}


def reset_registry() -> None:
    _REGISTRY.clear()


def register_tool(spec: McpToolSpec | dict[str, Any], handler: Callable | None = None) -> dict[str, Any]:
    if isinstance(spec, dict):
        data = dict(spec)
        if handler is not None:
            data["handler"] = handler
        item = McpToolSpec(**{k: v for k, v in data.items() if k in McpToolSpec.__dataclass_fields__})
    else:
        item = spec
        if handler is not None:
            item.handler = handler
    normalized = item.normalized()
    if not normalized.name:
        raise PaError(400, "invalid_tool_name", "工具名称不能为空")
    _REGISTRY[normalized.name] = normalized
    return normalized.public_dict()


def list_tools() -> dict[str, Any]:
    items = [_REGISTRY[name].public_dict() for name in sorted(_REGISTRY)]
    return {"items": items, "total": len(items)}


def get_tool(name: str) -> McpToolSpec:
    spec = _REGISTRY.get(str(name or "").strip())
    if spec is None:
        raise PaError(404, "mcp_tool_not_found", "未找到已注册的 MCP 工具")
    return spec


def _scrub_secrets(value: Any, secrets: dict[str, str]) -> Any:
    secret_values = [str(v) for v in (secrets or {}).values() if str(v or "").strip()]
    if not secret_values:
        return value

    def _walk(item: Any) -> Any:
        if isinstance(item, str):
            text = item
            for secret in secret_values:
                if secret in text:
                    text = text.replace(secret, "[redacted]")
            return text
        if isinstance(item, list):
            return [_walk(v) for v in item]
        if isinstance(item, dict):
            return {_walk(str(k)): _walk(v) for k, v in item.items()}
        return item

    return _walk(value)


def _approval_payload(spec: McpToolSpec, args: dict[str, Any]) -> dict[str, Any]:
    safe_args = {
        str(k): (str(v)[:120] if isinstance(v, (str, int, float, bool)) else type(v).__name__)
        for k, v in (args or {}).items()
        if str(k).lower() not in {"api_key", "token", "password", "secret", "authorization"}
    }
    return {
        "approval_id": "paapproval_" + __import__("uuid").uuid4().hex[:12],
        "tool": spec.name,
        "server": spec.server,
        "read_only": spec.read_only,
        "allow_cloud": spec.allow_cloud,
        "requires_approval": True,
        "timeout_s": spec.timeout_s,
        "risk": "read_only" if spec.read_only else "side_effect",
        "args_summary": safe_args,
        "message": f"即将执行工具「{spec.name}」，请确认是否批准。",
    }


def invoke_tool(
    conn,
    name: str,
    args: dict[str, Any] | None = None,
    *,
    approved: bool = False,
    local_only: bool = False,
    secrets: dict[str, str] | None = None,
    handler_override: Callable | None = None,
) -> dict[str, Any]:
    """受控执行：审批门禁 → local_only 拦截 → 边界注入凭证 → 超时保护 → 回显脱敏。"""
    spec = get_tool(name).normalized()
    clean_args = copy.deepcopy(args or {})
    secret_values = dict(secrets or {})

    if spec.requires_approval and not approved:
        return {
            "executed": False,
            "status": "pending_approval",
            "tool": spec.name,
            "approval": _approval_payload(spec, clean_args),
        }
    if local_only and not spec.allow_cloud:
        return {
            "executed": False,
            "status": "blocked",
            "tool": spec.name,
            "reason": "local_only_cloud_tool_blocked",
        }

    handler = handler_override or spec.handler
    if handler is None:
        return {
            "executed": False,
            "status": "error",
            "tool": spec.name,
            "error": "handler_not_registered",
        }

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(handler, clean_args, secret_values)
    try:
        result = future.result(timeout=spec.timeout_s)
    except concurrent.futures.TimeoutError:
        future.cancel()
        executor.shutdown(wait=False)
        return {
            "executed": False,
            "status": "timeout",
            "tool": spec.name,
            "reason": f"工具执行超过 {spec.timeout_s} 秒上限，已中止",
        }
    except Exception as exc:  # noqa: BLE001
        executor.shutdown(wait=False)
        return {
            "executed": False,
            "status": "error",
            "tool": spec.name,
            "error": type(exc).__name__,
        }
    executor.shutdown(wait=False)
    safe_result = _scrub_secrets(result, secret_values)
    return {
        "executed": True,
        "status": "ok",
        "tool": spec.name,
        "result": safe_result,
    }
