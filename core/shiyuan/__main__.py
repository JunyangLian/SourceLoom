"""启动入口：`python -m shiyuan`（桌面端开发时由脚本并行拉起）。"""

from __future__ import annotations

import os

import uvicorn

from .instance import acquire_http_instance


def main() -> None:
    from . import pg0_runtime

    try:
        pg0_runtime.start()
    except Exception as exc:  # noqa: BLE001 - 启动失败直接退出，由桌面端提示
        print(f"PostgreSQL 启动失败：{exc}")
        return

    host = os.environ.get("SHIYUAN_HOST", "127.0.0.1")
    port = int(os.environ.get("SHIYUAN_PORT", "8737"))
    # 绑定非回环地址时强制开启令牌鉴权，避免把本机知识库裸奔到局域网。
    if host not in {"127.0.0.1", "localhost", "::1"}:
        os.environ["SHIYUAN_API_AUTH"] = "1"
    if not acquire_http_instance(port):
        print(f"已有拾源核心在使用端口 {port}，本进程退出")
        pg0_runtime.stop()
        return
    try:
        from . import api as api_module

        server_config = uvicorn.Config(
            api_module.app, host=host, port=port, log_level="info"
        )
        server = uvicorn.Server(server_config)
        api_module.register_shutdown_hook(lambda: setattr(server, "should_exit", True))
        server.run()
    finally:
        pg0_runtime.stop()


if __name__ == "__main__":
    main()
