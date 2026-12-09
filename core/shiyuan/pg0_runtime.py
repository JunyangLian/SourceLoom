"""由核心进程托管的 pg0 内嵌 PostgreSQL。

- 没有配置外部 `SHIYUAN_DATABASE_URL` 时，核心启动时拉起 pg0；
- 数据/安装目录固定到纯 ASCII 路径（Windows 的 initdb 不能吃中文路径）；
- 连接串写入数据目录的 `pg0-uri`，供同机其他进程（如 MCP）复用；
- 退出时停止由本进程启动的实例。
"""

from __future__ import annotations

import atexit
import os
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

from . import config

_instance = None
_owns_instance = False
_started = False


def _ascii_home() -> Path:
    """选一个可写、纯 ASCII 的 PG0_HOME；中文用户目录会被跳过。"""
    candidates: list[Path] = []
    explicit = os.environ.get("SHIYUAN_PG0_HOME")
    if explicit:
        candidates.append(Path(explicit))
    programdata = os.environ.get("PROGRAMDATA")
    if programdata:
        candidates.append(Path(programdata) / "ShiyuanPG")
    candidates.append(Path("C:/ProgramData/ShiyuanPG"))
    for candidate in candidates:
        if not str(candidate).isascii():
            continue
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            continue
    raise RuntimeError(
        "找不到可写的 ASCII 目录来存放内嵌 PostgreSQL；"
        "请设置 SHIYUAN_PG0_HOME 为仅含英文/数字的路径"
    )


def _uri_reachable(uri: str) -> bool:
    try:
        parsed = urlparse(uri)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 5432
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def _bundled_executable() -> str | None:
    """打包后把 pg0.exe 作为资源随核心分发时的定位逻辑。"""
    if not getattr(sys, "frozen", False):
        return None
    base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    candidate = base / "pg0" / "bin" / ("pg0.exe" if os.name == "nt" else "pg0")
    return str(candidate) if candidate.is_file() else None


def _pg_ctl(home: Path) -> Path | None:
    """找到 pg0 安装目录里的 pg_ctl，用于崩溃后的长时间恢复。"""
    for candidate in sorted((home / "installation").glob("*/bin/pg_ctl.exe")):
        if candidate.is_file():
            return candidate
    return None


def _recover_unclean(home: Path) -> None:
    """上次强杀留下 postmaster.pid 时，先自行完成 WAL 恢复。

    pg0 的启动等待只有约 60 秒；崩溃恢复超过这个时间会反复超时。
    这里用独立端口跑一次 pg_ctl（最长 10 分钟），恢复完成后正常关闭，
    之后 pg0.start() 就能很快起来。
    """
    data = home / "data"
    if not (data / "postmaster.pid").exists():
        return
    pg_ctl = _pg_ctl(home)
    if pg_ctl is None:
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    port = str(int(os.environ.get("SHIYUAN_PG_PORT", "55432")) + 1)
    try:
        subprocess.run(
            [str(pg_ctl), "-D", str(data), "-o", f"-p {port}",
             "-w", "-t", "600", "-l", str(data / "recovery.log"), "start"],
            check=False, timeout=660, creationflags=flags,
        )
        subprocess.run(
            [str(pg_ctl), "-D", str(data), "-m", "fast", "-w", "stop"],
            check=False, timeout=120, creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        # 恢复失败时仍交给 pg0 自己处理，避免把启动路径彻底堵死。
        pass


def start() -> str | None:
    """确保 PostgreSQL 可用；返回本次使用的连接串（外部库或 pg0）。"""
    global _instance, _owns_instance, _started
    if _started:
        return config.database_url()

    external = config.external_database_url()
    if external:
        _started = True
        return external

    # 已有可用的 pg0（例如核心重启，或 MCP 先连上）就直接复用。
    try:
        recorded = config.pg0_uri_path().read_text(encoding="utf-8").strip()
    except OSError:
        recorded = ""
    if recorded and _uri_reachable(recorded):
        os.environ.setdefault("SHIYUAN_DATABASE_URL", recorded)
        _started = True
        return recorded

    home = _ascii_home()
    _recover_unclean(home)
    os.environ["PG0_HOME"] = str(home)
    os.environ.setdefault("PG0_INSTALLATION_DIR", str(home / "installation"))
    executable = _bundled_executable()
    if executable:
        os.environ["PG0_EXECUTABLE"] = executable

    from pg0 import Pg0

    port = int(os.environ.get("SHIYUAN_PG_PORT", "55432"))
    instance = Pg0(
        name="shiyuan",
        port=port,
        username="postgres",
        password="postgres",
        database="shiyuan",
        data_dir=str(home / "data"),
    )
    try:
        instance.start()
    except Exception:  # noqa: BLE001 - 已运行则复用
        info = instance.info()
        if not (info and info.running and info.uri):
            raise
    uri = instance.info().uri
    if not uri:
        raise RuntimeError("pg0 启动后没有返回连接串")

    os.environ["SHIYUAN_DATABASE_URL"] = uri
    try:
        config.pg0_uri_path().write_text(uri, encoding="utf-8")
    except OSError:
        pass
    _instance = instance
    _owns_instance = True
    _started = True
    atexit.register(stop)
    return uri


def stop() -> None:
    global _instance, _owns_instance
    instance, _instance = _instance, None
    owns, _owns_instance = _owns_instance, False
    if instance is not None and owns:
        try:
            instance.stop()
        except Exception:  # noqa: BLE001 - 退出阶段尽力而为
            pass
