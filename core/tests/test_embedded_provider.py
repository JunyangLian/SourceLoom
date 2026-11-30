"""内嵌 Provider 的质量门禁与状态。"""

import hashlib
import json

from shiyuan import db, embedded, intelligence


def _package(tmp_path, *, quality="experimental", precision=0.82,
             human_gold=False, license_text="MIT", checksums=True):
    directory = tmp_path / "embedded"
    directory.mkdir()
    files = {"model.onnx": b"fake-onnx", "tokenizer.json": b"{}",
             "tokenizer_config.json": b"{}", "config.json": b"{}"}
    if license_text:
        files["LICENSE"] = license_text.encode("utf-8")
    for name, payload in files.items():
        (directory / name).write_bytes(payload)
    manifest = {
        "name": "mdeberta-xnli", "version": "test", "format": "onnx",
        "quality_status": quality, "human_gold": human_gold,
        "license": "MIT", "metrics": {"precision": precision, "recall": 0.9},
    }
    if checksums:
        manifest["sha256"] = {
            name: hashlib.sha256(payload).hexdigest()
            for name, payload in files.items()}
    (directory / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return directory


def test_not_configured(monkeypatch):
    monkeypatch.delenv(embedded.MODEL_DIR_ENV, raising=False)
    state = embedded.status()
    assert state["installed"] is False
    assert state["production_ready"] is False
    assert state["reason"] == "not_configured"
    assert embedded.verify("原文", "陈述")["status"] == "not_ready"


def test_missing_directory(tmp_path, monkeypatch):
    monkeypatch.setenv(embedded.MODEL_DIR_ENV, str(tmp_path / "missing"))
    assert embedded.status()["reason"] == "model_dir_missing"


def test_experimental_model_is_blocked(tmp_path, monkeypatch):
    directory = _package(tmp_path)
    monkeypatch.setenv(embedded.MODEL_DIR_ENV, str(directory))
    state = embedded.status()
    assert state["installed"] is True
    assert state["production_ready"] is False
    assert "quality_status:experimental" in state["reason"]
    assert "no_human_gold" in state["reason"]
    assert "precision_below_0.95" in state["reason"]
    assert state["integrity_ok"] is True
    assert embedded.load_verifier() is None


def test_production_requires_license_and_human_gold(tmp_path, monkeypatch):
    directory = _package(tmp_path, quality="production", precision=0.96,
                         human_gold=True, license_text="")
    monkeypatch.setenv(embedded.MODEL_DIR_ENV, str(directory))
    state = embedded.status()
    assert state["production_ready"] is False
    assert "missing_files:LICENSE" in state["reason"]


def test_production_ready_when_all_gates_pass(tmp_path, monkeypatch):
    directory = _package(tmp_path, quality="production", precision=0.96,
                         human_gold=True)
    monkeypatch.setenv(embedded.MODEL_DIR_ENV, str(directory))
    state = embedded.status()
    assert state["production_ready"] is True
    assert state["reason"] == "ok"
    assert state["integrity_ok"] is True


def test_checksum_mismatch_blocks(tmp_path, monkeypatch):
    directory = _package(tmp_path, quality="production", precision=0.96,
                         human_gold=True)
    (directory / "model.onnx").write_bytes(b"tampered")
    monkeypatch.setenv(embedded.MODEL_DIR_ENV, str(directory))
    state = embedded.status()
    assert state["production_ready"] is False
    assert "checksum_mismatch:model.onnx" in state["reason"]


def test_intelligence_status_reports_embedded(tmp_path, monkeypatch):
    directory = _package(tmp_path)
    monkeypatch.setenv(embedded.MODEL_DIR_ENV, str(directory))
    connection = db.connect(tmp_path / "embedded.db")
    db.init_db(connection)
    try:
        status = intelligence.status(connection)
        assert status["embedded"]["provider"] == "embedded"
        assert status["embedded"]["production_ready"] is False
    finally:
        connection.close()
