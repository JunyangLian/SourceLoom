"""运行时路径与配置：所有派生数据只写入应用自有目录，原文件目录只读。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 源码运行时数据目录名（%LOCALAPPDATA%\ShiyuanData）。
# 安装版默认写到安装根目录下的 data\，数据库、向量、令牌都跟着安装位置走。
# 用户在设置页改过位置后，实际目录以固定位置的 data-location.txt 指针为准。
APP_DIR_NAME = "ShiyuanData"
LOCATION_POINTER = "data-location.txt"


def _frozen_data_dir() -> Path | None:
    """安装版的数据目录：<安装根>\\data。

    核心可执行文件位于 <安装根>\\binaries\\shiyuan-core\\shiyuan-core.exe，
    向上三级即安装根；桌面端 Rust 侧按同一规则解析 api-token。
    """
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    if len(exe.parents) < 3:
        return None
    return exe.parents[2] / "data"


def bootstrap_dir() -> Path:
    """固定位置的引导目录：只保存“数据目录指针”，换盘后仍能找回数据。"""
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata) / APP_DIR_NAME
    return Path.home() / f".{APP_DIR_NAME.lower()}"


def data_pointer_path() -> Path:
    """记录用户自选数据目录的文件；它本身不随数据目录移动。"""
    return bootstrap_dir() / LOCATION_POINTER


def pointer_data_dir() -> Path | None:
    """设置页保存的数据目录；目录不存在（换盘未接回）时视为未设置。"""
    try:
        raw = data_pointer_path().read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    if not raw:
        return None
    target = Path(raw)
    try:
        return target if target.is_dir() else None
    except OSError:
        return None


def default_app_home() -> Path:
    """未自定义时的默认位置：安装目录 data\\，源码运行则是 %LOCALAPPDATA%\\ShiyuanData。"""
    frozen = _frozen_data_dir()
    if frozen is not None:
        return frozen
    return bootstrap_dir()


def app_home() -> Path:
    """应用数据目录，优先级：SHIYUAN_HOME > 设置页指针 > 安装目录 data\\ > %LOCALAPPDATA%。

    测试通过 SHIYUAN_HOME 覆盖，避免污染真实用户目录。
    """
    override = os.environ.get("SHIYUAN_HOME")
    if override:
        base = Path(override)
    else:
        base = pointer_data_dir() or default_app_home()
    base.mkdir(parents=True, exist_ok=True)
    return base


def home_source() -> str:
    """当前数据目录的来源，供设置页区分“默认 / 用户指定 / 测试环境变量”。"""
    if os.environ.get("SHIYUAN_HOME"):
        return "env"
    if pointer_data_dir() is not None:
        return "custom"
    return "default"



def db_path() -> Path:
    return app_home() / "shiyuan.db"


def api_token_path() -> Path:
    """本机 API 的进程级访问令牌；桌面端通过 Tauri 命令读取。"""
    return app_home() / "api-token"


def api_auth_enabled() -> bool:
    """默认开启；测试或显式排障时可设 SHIYUAN_API_AUTH=0。"""
    return os.environ.get("SHIYUAN_API_AUTH", "1").strip().lower() not in {
        "0", "false", "off", "no",
    }


def watch_enabled() -> bool:
    """实时监听开关；测试与排障可用 SHIYUAN_WATCH=0 关闭。"""
    return os.environ.get("SHIYUAN_WATCH", "1").strip().lower() not in {"0", "false", "off", "no"}


def reconcile_seconds() -> int:
    """周期对账间隔，兜住监听丢失、休眠与网络盘事件缺失。"""
    try:
        value = int(os.environ.get("SHIYUAN_RECONCILE_SECONDS", "600"))
    except ValueError:
        value = 600
    return max(30, value)


def daily_parse_budget() -> int:
    """每日正文解析文件数上限；0 表示不限制。"""
    try:
        value = int(os.environ.get("SHIYUAN_DAILY_PARSE_BUDGET", "500"))
    except ValueError:
        value = 500
    return value if value > 0 else 10 ** 9


def daily_ocr_budget() -> int:
    """每日 OCR 文件数上限；0 表示不限制。"""
    try:
        value = int(os.environ.get("SHIYUAN_DAILY_OCR_BUDGET", "200"))
    except ValueError:
        value = 200
    return value if value > 0 else 10 ** 9


def daily_knowledge_budget() -> int:
    """每日衍生知识生成（摘要/实体/FAQ）次数上限；0 表示不限制。"""
    try:
        value = int(os.environ.get("SHIYUAN_DAILY_KNOWLEDGE_BUDGET", "200"))
    except ValueError:
        value = 200
    return value if value > 0 else 10 ** 9
