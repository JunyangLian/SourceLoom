from __future__ import annotations

import os
import uuid

import pytest

from shiyuan import db, ocr

# 测试统一连接 PostgreSQL；每个用例通过 db.connect(tmp_path/...db) 映射到独立 schema。
# pg0 初始化时 postgres 用户带固定密码，默认 DSN 必须带上，否则会 fe_sendauth 报错。
os.environ.setdefault(
    "SHIYUAN_DATABASE_URL",
    "postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test",
)


@pytest.fixture(autouse=True)
def _isolated_schema(monkeypatch):
    """每个用例一个独立 schema，主连接与后台解析线程共用，避免互相污染。

    纯单元测试不调用 db.connect() 时跳过连接 PostgreSQL 清理，确保无库环境下毫秒级退出。
    """
    schema = "t_" + uuid.uuid4().hex[:16]
    monkeypatch.setenv("SHIYUAN_DATABASE_SCHEMA", schema)
    used_db = False
    orig_connect = db.connect

    def _tracked_connect(*args, **kwargs):
        nonlocal used_db
        used_db = True
        return orig_connect(*args, **kwargs)

    monkeypatch.setattr(db, "connect", _tracked_connect)
    yield
    if not used_db:
        return
    try:
        import psycopg

        with psycopg.connect(
            os.environ["SHIYUAN_DATABASE_URL"],
            autocommit=True,
            connect_timeout=2,
        ) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    except Exception:  # noqa: BLE001 - 清理失败不影响测试结果
        pass


@pytest.fixture(autouse=True)
def _no_rapidocr(monkeypatch):
    """默认禁用真实 RapidOCR；需要测 OCR 的用例显式打开替身或覆盖为 True。"""
    monkeypatch.setattr(ocr, "_RAPID_AVAILABLE", False)


@pytest.fixture(autouse=True)
def _disable_api_auth(monkeypatch):
    """现有接口测试不逐个携带令牌；安全测试会显式打开。"""
    monkeypatch.setenv("SHIYUAN_API_AUTH", "off")
