"""本地翻译：设置、Markdown 切分与错误路径测试（不依赖真实模型）。"""

from __future__ import annotations

import pytest

from shiyuan import db, translation


def _open(tmp_path):
    conn = db.connect(tmp_path / "translation.db")
    db.init_db(conn)
    return conn


def test_direction_detection():
    assert translation.detect_direction("这是一段中文报告。") == "zh-en"
    assert translation.detect_direction("This is an English report.") == "en-zh"
    assert translation.detect_direction("12345") == "zh-en"


def test_prepare_markdown_keeps_structure_and_protected_parts():
    text = (
        "---\ntitle: 报告\n---\n"
        "# 标题\n\n"
        "使用 `x=1` 与【姓名1】，见 https://example.com/a?b=1 。\n\n"
        "```python\nprint('hello')\n```\n\n"
        "| 姓名 | 数值 |\n| --- | --- |\n| 张三 | 42 |\n\n"
        "- 列表项 **重点**\n"
    )
    parts = translation.prepare_markdown(text)
    assert "".join(value for _, value in parts) == text

    texts = [value for kind, value in parts if kind == "text"]
    joined = "".join(texts)
    assert "标题" in joined
    assert "列表项" in joined
    assert "重点" in joined
    assert "print('hello')" not in joined
    assert "`x=1`" not in joined
    assert "【姓名1】" not in joined
    assert "https://example.com" not in joined
    assert "---" not in joined
    assert "|" not in joined


def test_split_long_respects_limit():
    text = "第一句。" * 400
    chunks = translation._split_long(text, limit=100)
    assert len(chunks) > 1
    assert all(len(chunk) <= 160 for chunk in chunks)
    assert "".join(chunks) == text


def test_argos_package_layout_is_ready(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    directory = translation.model_dir("zh-en")
    (directory / "model").mkdir(parents=True)
    (directory / "model" / "model.bin").write_bytes(b"x")
    (directory / "sentencepiece.model").write_bytes(b"x")
    assert translation._model_ready("zh-en")
    assert translation.models_status()["zh-en"]["state"] == "ready"
    assert translation._model_ready("en-zh") is False


def test_detokenize_shared_vocabulary():
    assert translation._detokenize(["▁Hello", "▁world", ","]) == "Hello world,"
    assert translation._detokenize(["▁研究", "报告", "。"]) == "研究报告。"


def test_settings_and_missing_model(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from shiyuan.api import app

    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "apphome"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_ORIGIN_POLL_SECONDS", "0")

    conn = _open(tmp_path)
    with pytest.raises(translation.ModelMissing):
        translation.translate(conn, "你好", direction="zh-en")
    conn.close()

    with TestClient(app) as client:
        settings = client.get("/api/settings/translation").json()
        assert settings == {"backend": "mt", "direction": "auto"}
        bad = client.put("/api/settings/translation", json={"direction": "jp-zh"})
        assert bad.status_code == 400
        updated = client.put("/api/settings/translation",
                             json={"backend": "llm", "direction": "zh-en"}).json()
        assert updated["backend"] == "llm"

        models = client.get("/api/translate/models").json()
        assert set(models) == {"zh-en", "en-zh"}
        assert models["zh-en"]["state"] in {"missing", "error"}
        assert models["en-zh"]["bytes"] == 0

        not_ready = client.post("/api/translate", json={"text": "你好", "backend": "mt"})
        assert not_ready.status_code == 409

        deleted = client.delete("/api/translate/models/zh-en")
        assert deleted.status_code == 200
        assert deleted.json()["state"] == "missing"


def test_missing_translation_engine_is_reported(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from shiyuan.api import app

    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_ORIGIN_POLL_SECONDS", "0")
    monkeypatch.setattr(translation, "engine_available", lambda: False)

    status = translation.engine_status()
    assert status["available"] is False
    assert "ctranslate2" in status["message"]

    conn = _open(tmp_path)
    with pytest.raises(translation.ModelMissing, match="ctranslate2"):
        translation.translate(conn, "你好", direction="zh-en")
    with pytest.raises(translation.ModelMissing, match="ctranslate2"):
        translation.start_download("zh-en")
    conn.close()

    with TestClient(app) as client:
        engine = client.get("/api/translate/engine").json()
        assert engine["available"] is False
        assert "ctranslate2" in engine["message"]
        blocked = client.post("/api/translate/models/download", json={"pair": "zh-en"})
        assert blocked.status_code == 409
        assert "ctranslate2" in blocked.json()["detail"]
