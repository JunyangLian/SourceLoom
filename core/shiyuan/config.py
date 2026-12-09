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


# 缓存写入权限探测结果（key 用可执行文件路径，避免测试替换 sys.frozen / executable 时串味）。
_FROZEN_HOME: tuple[str, Path | None] | None = None


def _frozen_data_dir() -> Path | None:
    """安装版的数据目录：优先 <安装根>\\data，不可写时返回 None 回退用户目录。

    安装到 Program Files 时普通用户没有写权限，必须回退到
    %LOCALAPPDATA%\\ShiyuanData，否则核心启动写 api-token 就会失败。
    """
    global _FROZEN_HOME
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    key = str(exe)
    if _FROZEN_HOME is not None and _FROZEN_HOME[0] == key:
        return _FROZEN_HOME[1]
    result: Path | None = None
    if len(exe.parents) >= 3:
        candidate = exe.parents[2] / "data"
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            result = candidate
        except OSError:
            result = None
    _FROZEN_HOME = (key, result)
    return result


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


def external_database_url() -> str | None:
    """外部显式配置的 PostgreSQL 连接串（环境变量）；未配置返回 None。"""
    url = os.environ.get("SHIYUAN_DATABASE_URL") or os.environ.get("DATABASE_URL")
    return url.strip() if url else None


def pg0_uri_path() -> Path:
    return app_home() / "pg0-uri"


def database_url() -> str:
    """PostgreSQL 连接串优先级：外部环境变量 > pg0 运行记录 > 本机默认实例。"""
    url = external_database_url()
    if url:
        return url
    try:
        recorded = pg0_uri_path().read_text(encoding="utf-8").strip()
    except OSError:
        recorded = ""
    if recorded:
        return recorded
    return "postgresql://postgres@127.0.0.1:55432/shiyuan"


def database_schema() -> str | None:
    """测试用：为每个用例指定独立的 PostgreSQL schema（后台线程也会继承）。"""
    value = os.environ.get("SHIYUAN_DATABASE_SCHEMA")
    return value.strip() if value else None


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


def origin_poll_seconds() -> int:
    """来源文件更新检测间隔；0 表示关闭（最小 60 秒）。"""
    try:
        value = int(os.environ.get("SHIYUAN_ORIGIN_POLL_SECONDS", "600"))
    except ValueError:
        value = 600
    return 0 if value <= 0 else max(60, value)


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
