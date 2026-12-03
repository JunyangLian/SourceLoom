"""Kaggle 阶段状态持久化的纯逻辑（不联网）。"""

import json

import pytest

from benchmarks import km_kaggle_state as state


def test_snapshot_verify_and_restore(tmp_path):
    work = tmp_path / "work"
    model = work / "models" / "demo"
    model.mkdir(parents=True)
    (model / "config.json").write_text('{"a": 1}', encoding="utf-8")
    (model / "model.safetensors").write_bytes(b"weights")
    metrics = work / "results" / "metrics.json"
    metrics.parent.mkdir(parents=True)
    metrics.write_text('{"acc": 0.9}', encoding="utf-8")

    state_root = tmp_path / "state"
    snapshot = state.snapshot(
        "demo", {"models/demo": model, "results/metrics.json": metrics},
        state_root, metadata={"seed": 1})
    assert snapshot["stage"] == "demo"
    assert len(snapshot["files"]) == 3

    state_dir = state_root / "demo"
    assert state.verify_state(state_dir)["ok"] is True

    restored = tmp_path / "restored"
    result = state.restore(state_dir, restored)
    assert result["ok"] is True
    assert (restored / "models" / "demo" / "config.json").read_text(
        encoding="utf-8") == '{"a": 1}'
    assert (restored / "results" / "metrics.json").is_file()


def test_verify_detects_tampering(tmp_path):
    work = tmp_path / "work"
    file = work / "result.json"
    work.mkdir()
    file.write_text("ok", encoding="utf-8")
    state_root = tmp_path / "state"
    state.snapshot("demo", {"result.json": file}, state_root)
    target = state_root / "demo" / "result.json"
    target.write_text("changed", encoding="utf-8")
    result = state.verify_state(state_root / "demo")
    assert result["ok"] is False
    assert result["bad"] == ["result.json"]


def test_restore_rejects_missing_file(tmp_path):
    work = tmp_path / "work"
    file = work / "result.json"
    work.mkdir()
    file.write_text("ok", encoding="utf-8")
    state_root = tmp_path / "state"
    state.snapshot("demo", {"result.json": file}, state_root)
    (state_root / "demo" / "result.json").unlink()
    with pytest.raises(RuntimeError):
        state.restore(state_root / "demo", tmp_path / "restored")


class _Result:
    returncode = 0
    stdout = "Upload successful"
    stderr = ""


def test_upload_uses_zip_dir_mode(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return _Result()

    monkeypatch.setattr(state.subprocess, "run", fake_run)
    result = state.upload_dataset(state_dir, "user/demo", "msg")
    assert result["ok"] is True
    assert "--dir-mode" in calls[0]
    assert calls[0][calls[0].index("--dir-mode") + 1] == "zip"


def test_upload_reports_skipped_folders(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    class Skipped(_Result):
        stdout = "Skipping folder: results; use '--dir-mode' to upload folders"

    monkeypatch.setattr(state.subprocess, "run",
                        lambda *args, **kwargs: Skipped())
    result = state.upload_dataset(state_dir, "user/demo", "msg")
    assert result["ok"] is False
    assert result["skipped_folders"] is True


def test_locate_state_picks_matching_stage(tmp_path):
    root = tmp_path / "input"
    for stage in ("a", "b"):
        folder = root / stage
        folder.mkdir(parents=True)
        (folder / "STATE.json").write_text(
            json.dumps({"stage": stage, "files": {}}), encoding="utf-8")
    assert state.locate_state(root, "b") == root / "b"
    assert state.locate_state(root, "missing") is None
