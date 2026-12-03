"""Kaggle 阶段状态持久化：snapshot、校验、恢复与私有 Dataset 上传。

Kaggle 的 /kaggle/working 只在单次会话内可靠；本模块把每个阶段的产物做成
带 SHA256 清单的 state 目录，可用 `kaggle datasets create/version` 持久化到
私有 Dataset，下个会话再从 /kaggle/input 恢复。

不使用 /kaggle/working 作为持久化承诺；STATE.json + SHA256 校验通过才算恢复成功。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _link_or_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def _copy_tree(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for item in source.rglob("*"):
        if item.is_file():
            _link_or_copy(item, target / item.relative_to(source))


def snapshot(stage: str, artifacts: dict[str, Path], state_root: Path,
             *, metadata: dict | None = None) -> dict:
    """把 artifacts（work 内相对路径 → 实际路径）快照到 state_root/stage。"""
    target = state_root / stage
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    files: dict[str, str] = {}
    for relative, source in artifacts.items():
        source = Path(source)
        if not source.exists():
            raise FileNotFoundError(str(source))
        destination = target / relative
        if source.is_dir():
            _copy_tree(source, destination)
            for item in destination.rglob("*"):
                if item.is_file():
                    files[str(item.relative_to(target))] = sha256(item)
        else:
            _link_or_copy(source, destination)
            files[str(destination.relative_to(target))] = sha256(destination)
    state = {
        "stage": stage,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "metadata": metadata or {},
        "files": files,
    }
    (target / "STATE.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def verify_state(state_dir: Path) -> dict:
    state_path = state_dir / "STATE.json"
    if not state_path.is_file():
        return {"ok": False, "error": "STATE.json missing"}
    state = json.loads(state_path.read_text(encoding="utf-8"))
    missing, bad = [], []
    for relative, digest in state.get("files", {}).items():
        path = state_dir / relative
        if not path.is_file():
            missing.append(relative)
        elif sha256(path) != digest:
            bad.append(relative)
    return {"ok": not missing and not bad, "stage": state.get("stage"),
            "missing": missing, "bad": bad, "files": len(state.get("files", {}))}


def restore(state_dir: Path, work_dir: Path) -> dict:
    """校验后把 state 目录内容恢复到 work_dir，返回校验结果。"""
    result = verify_state(state_dir)
    if not result["ok"]:
        raise RuntimeError(f"state 校验失败: {result}")
    state = json.loads((state_dir / "STATE.json").read_text(encoding="utf-8"))
    for relative in state["files"]:
        _link_or_copy(state_dir / relative, work_dir / relative)
    return result


def locate_state(root: Path, stage: str) -> Path | None:
    """在 /kaggle/input 下找匹配 stage 的 STATE.json。"""
    matches = []
    for path in root.rglob("STATE.json"):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if state.get("stage") == stage:
            matches.append(path.parent)
    return sorted(matches)[-1] if matches else None


def upload_dataset(state_dir: Path, dataset_id: str, message: str,
                   title: str | None = None) -> dict:
    """用 kaggle CLI 创建/更新私有 Dataset；失败时返回状态，不静默吞掉。"""
    metadata = state_dir / "dataset-metadata.json"
    metadata.write_text(json.dumps({
        "title": title or dataset_id.split("/")[-1],
        "id": dataset_id,
        "licenses": [{"name": "CC0-1.0"}],
        "isPrivate": True,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    env = dict(os.environ)
    # 默认 --dir-mode=skip 会跳过 models/results/onnx 目录，必须显式 zip
    command = ["kaggle", "datasets", "version", "-p", str(state_dir),
               "-m", message, "--dir-mode", "zip"]
    result = subprocess.run(command, capture_output=True, text=True, env=env)
    action = "version"
    if result.returncode != 0:
        command = ["kaggle", "datasets", "create", "-p", str(state_dir),
                   "--dir-mode", "zip"]
        result = subprocess.run(command, capture_output=True, text=True, env=env)
        action = "create"
    combined = (result.stdout or "") + (result.stderr or "")
    skipped = "Skipping folder" in combined
    return {
        "ok": result.returncode == 0 and not skipped,
        "action": action,
        "dataset": dataset_id,
        "skipped_folders": skipped,
        "stdout": (result.stdout or "")[-2000:],
        "stderr": (result.stderr or "")[-2000:],
    }
