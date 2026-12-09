from __future__ import annotations

import os
import uuid

import pytest

from shiyuan import ocr

# 测试统一连接 PostgreSQL；每个用例通过 db.connect(tmp_path/...db) 映射到独立 schema。
# pg0 初始化时 postgres 用户带固定密码，默认 DSN 必须带上，否则会 fe_sendauth 报错。
os.environ.setdefault(
    "SHIYUAN_DATABASE_URL",
    "postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test",
)


@pytest.fixture(autouse=True)
def _isolated_schema(monkeypatch):
    """每个用例一个独立 schema，主连接与后台解析线程共用，避免互相污染。"""
    schema = "t_" + uuid.uuid4().hex[:16]
    monkeypatch.setenv("SHIYUAN_DATABASE_SCHEMA", schema)
    yield
    try:
        import psycopg

        with psycopg.connect(os.environ["SHIYUAN_DATABASE_URL"],
                             autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    except Exception:  # noqa: BLE001 - 清理失败不影响测试结果
        pass


@pytest.fixture(autouse=True)
def _no_rapidocr(monkeypatch):
    """默认测试走 Windows OCR；需要测 RapidOCR 时在用例内覆盖为 True。"""
    monkeypatch.setattr(ocr, "_RAPID_AVAILABLE", False)


@pytest.fixture(autouse=True)
def _disable_api_auth(monkeypatch):
    """现有接口测试不逐个携带令牌；安全测试会显式打开。"""
    monkeypatch.setenv("SHIYUAN_API_AUTH", "off")
