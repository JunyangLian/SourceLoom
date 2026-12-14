"""应用内版本检查、校验下载与升级前无损数据保护（v0.8.1）。

内置双官方更新源（默认不自动联网，仅用户点击「检查更新」时请求）：
- 拾源官网：https://yangzz.online/SourceLoom/（优先读取 version.json，兼容直接解析官网首页下载链接与 SHA-256）
- GitHub：https://github.com/JunyangLian/SourceLoom（优先 Releases API，遇 API 限流自动回退 Releases 页面）

默认 `auto` 渠道并发探测双源：优先取版本号更高者；同版本时优先使用官网直连下载以获得更稳定的国内下载速度。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__, config, pg0_runtime, store

DEFAULT_GITHUB_REPO = "JunyangLian/SourceLoom"
GITHUB_REPO_URL = f"https://github.com/{DEFAULT_GITHUB_REPO}"
OFFICIAL_SITE_URL = "https://yangzz.online/SourceLoom/"
VALID_CHANNELS = ("auto", "official", "github")

SETTINGS_KEY = "app_update"
MAX_KEEP_BACKUPS = 3
_HTTP_TIMEOUT = 12
_DOWNLOAD_TIMEOUT = 300
_CHUNK_BYTES = 256 * 1024

_SEMVER_RE = re.compile(
    r"^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
_SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")
_HTML_INSTALLER_RE = re.compile(
    r'href=["\'](?P<href>[^"\']*?(?P<name>SourceLoom_(?P<ver>\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)_x64-setup\.exe))["\']',
    re.IGNORECASE,
)
_HTML_VERIFY_SHA_RE = re.compile(
    r'class=["\']verify["\'][\s\S]{0,400}?<code>\s*([0-9a-fA-F]{64})\s*</code>',
    re.IGNORECASE,
)
_HTML_SIZE_MB_RE = re.compile(r"(\d+(?:\.\d+)?)\s*MB", re.IGNORECASE)
_GITHUB_TAG_RE = re.compile(r"/releases/tag/(v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)", re.IGNORECASE)

_download_lock = threading.Lock()
_download_state: dict[str, Any] = {
    "status": "idle",        # idle | downloading | verified | error
    "version": None,
    "url": None,
    "installer_path": None,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "progress": 0.0,
    "sha256": None,
    "sha256_verified": False,
    "error": None,
}


def parse_version(raw: str) -> tuple[int, int, int, int, str]:
    """解析语义化版本号为可比较元组；正式版大于同号预发布版。"""
    text = (raw or "").strip()
    match = _SEMVER_RE.match(text)
    if not match:
        return (0, 0, 0, 0, text)
    major = int(match.group("major"))
    minor = int(match.group("minor"))
    patch = int(match.group("patch"))
    pre = match.group("pre") or ""
    return (major, minor, patch, 0 if pre else 1, pre)


def is_newer(remote_version: str, current_version: str = __version__) -> bool:
    return parse_version(remote_version) > parse_version(current_version)


def load_settings(conn) -> dict:
    env_url = (os.environ.get("SHIYUAN_UPDATE_MANIFEST_URL") or "").strip()
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (SETTINGS_KEY,)
    ).fetchone()
    stored: dict = {}
    if row is not None:
        try:
            parsed = json.loads(row["value"])
            if isinstance(parsed, dict):
                stored = parsed
        except (TypeError, ValueError):
            stored = {}
    channel = str(stored.get("channel") or "auto").strip().lower()
    if channel not in VALID_CHANNELS:
        channel = "auto"
    return {
        "channel": channel,
        "official_url": OFFICIAL_SITE_URL,
        "github_url": GITHUB_REPO_URL,
        "github_repo": str(stored.get("github_repo") or DEFAULT_GITHUB_REPO).strip(),
        "manifest_url": str(stored.get("manifest_url") or env_url or "").strip(),
        "last_checked_at": stored.get("last_checked_at"),
        "last_remote_version": stored.get("last_remote_version"),
        "last_source": stored.get("last_source"),
    }


def save_settings(conn, *, channel: str | None = None,
                  manifest_url: str | None = None,
                  github_repo: str | None = None,
                  last_checked_at: str | None = None,
                  last_remote_version: str | None = None,
                  last_source: str | None = None) -> dict:
    current = load_settings(conn)
    if channel is not None:
        clean_channel = channel.strip().lower()
        if clean_channel not in VALID_CHANNELS:
            raise ValueError(f"未知的更新渠道：{channel}")
        current["channel"] = clean_channel
    if manifest_url is not None:
        url = manifest_url.strip()
        if url and not url.startswith(("https://", "http://")):
            raise ValueError("更新清单地址必须以 https:// 或 http:// 开头")
        current["manifest_url"] = url
    if github_repo is not None:
        repo = github_repo.strip()
        if repo and "/" not in repo:
            raise ValueError("GitHub 仓库格式应为 owner/repo")
        current["github_repo"] = repo or DEFAULT_GITHUB_REPO
    if last_checked_at is not None:
        current["last_checked_at"] = last_checked_at
    if last_remote_version is not None:
        current["last_remote_version"] = last_remote_version
    if last_source is not None:
        current["last_source"] = last_source
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, json.dumps(current, ensure_ascii=False)),
    )
    conn.commit()
    return current


def updates_dir() -> Path:
    path = config.app_home() / "updates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def backups_dir() -> Path:
    path = config.app_home() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _fetch_json(url: str, timeout: int = _HTTP_TIMEOUT) -> dict:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"SourceLoom/{__version__}",
            "Accept": "application/vnd.github+json, application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("更新元数据格式无效（应为 JSON 对象）")
    return data


def _fetch_text(url: str, timeout: int = _HTTP_TIMEOUT) -> tuple[str, str]:
    """返回 (正文文本, 最终重定向后的 URL)。"""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": f"SourceLoom/{__version__}"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        final_url = response.geturl() or url
        body = response.read().decode("utf-8", errors="replace")
    return body, final_url


def _extract_sha256_for_asset(text: str, filename: str) -> str | None:
    target = filename.lower()
    for line in (text or "").splitlines():
        if target in line.lower():
            match = _SHA256_RE.search(line)
            if match:
                return match.group(1).lower()
    matches = _SHA256_RE.findall(text or "")
    if len(matches) == 1:
        return matches[0].lower()
    return None


def _parse_github_release(payload: dict) -> dict:
    tag = str(payload.get("tag_name") or payload.get("name") or "").strip()
    version = tag.lstrip("vV")
    assets = payload.get("assets") or []
    installer = None
    checksum_asset = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        low = name.lower()
        if low.endswith("-setup.exe") or (low.startswith("sourceloom") and low.endswith(".exe")):
            installer = asset
        elif "sha256" in low or low.endswith(".sha256") or low == "sha256sums.txt":
            checksum_asset = asset

    download_url = str((installer or {}).get("browser_download_url") or "")
    asset_name = str((installer or {}).get("name") or "")
    asset_size = int((installer or {}).get("size") or 0)
    sha256 = None
    body = str(payload.get("body") or "")
    if asset_name:
        sha256 = _extract_sha256_for_asset(body, asset_name)
    if not sha256 and checksum_asset and checksum_asset.get("browser_download_url"):
        try:
            sums_text, _ = _fetch_text(str(checksum_asset["browser_download_url"]), timeout=10)
            sha256 = _extract_sha256_for_asset(sums_text, asset_name)
        except Exception:
            sha256 = None

    return {
        "latest_version": version,
        "tag": tag,
        "notes": body,
        "published_at": payload.get("published_at"),
        "release_url": str(payload.get("html_url") or f"{GITHUB_REPO_URL}/releases"),
        "asset_name": asset_name,
        "download_url": download_url,
        "size_bytes": asset_size,
        "sha256": sha256,
        "source": "github",
        "source_label": "GitHub Releases",
        "endpoint": f"https://api.github.com/repos/{DEFAULT_GITHUB_REPO}/releases/latest",
    }


def _parse_custom_manifest(payload: dict, *, base_url: str = "",
                           source: str = "manifest",
                           source_label: str = "自定义清单") -> dict:
    version = str(payload.get("version") or "").strip().lstrip("vV")
    raw_download = str(payload.get("download_url") or payload.get("url") or "").strip()
    download_url = urllib.parse.urljoin(base_url, raw_download) if (base_url and raw_download) else raw_download
    asset_name = str(payload.get("asset_name") or (Path(urllib.parse.urlparse(download_url).path).name if download_url else ""))
    sha256 = str(payload.get("sha256") or "").strip().lower() or None
    return {
        "latest_version": version,
        "tag": f"v{version}" if version else "",
        "notes": str(payload.get("notes") or ""),
        "published_at": payload.get("published_at"),
        "release_url": str(payload.get("release_url") or base_url or OFFICIAL_SITE_URL),
        "asset_name": asset_name,
        "download_url": download_url,
        "size_bytes": int(payload.get("size_bytes") or payload.get("size") or 0),
        "sha256": sha256,
        "source": source,
        "source_label": source_label,
        "endpoint": base_url or download_url,
    }


def _parse_official_site_html(html: str, base_url: str = OFFICIAL_SITE_URL) -> dict:
    """直接从拾源官网首页（yangzz.online/SourceLoom/）提取最新安装包链接、版本号与 SHA-256。"""
    match = _HTML_INSTALLER_RE.search(html or "")
    if not match:
        raise ValueError("官网页面未找到 Windows 安装包下载链接")
    version = match.group("ver")
    asset_name = match.group("name")
    href = match.group("href")
    download_url = urllib.parse.urljoin(base_url, href)

    sha_match = _HTML_VERIFY_SHA_RE.search(html or "")
    sha256 = sha_match.group(1).lower() if sha_match else None

    size_bytes = 0
    size_match = _HTML_SIZE_MB_RE.search(html or "")
    if size_match:
        try:
            size_bytes = int(float(size_match.group(1)) * 1024 * 1024)
        except ValueError:
            size_bytes = 0

    return {
        "latest_version": version,
        "tag": f"v{version}",
        "notes": "",
        "published_at": None,
        "release_url": base_url,
        "asset_name": asset_name,
        "download_url": download_url,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "source": "official",
        "source_label": "拾源官网 (yangzz.online)",
        "endpoint": base_url,
    }


def _check_official_site(base_url: str = OFFICIAL_SITE_URL) -> dict:
    """探测拾源官网：优先读取 version.json，不存在时自动解析官网首页。"""
    normalized = base_url if base_url.endswith("/") else base_url + "/"
    manifest_endpoint = urllib.parse.urljoin(normalized, "version.json")
    try:
        raw_manifest = _fetch_json(manifest_endpoint, timeout=6)
        if raw_manifest.get("version"):
            parsed = _parse_custom_manifest(
                raw_manifest,
                base_url=normalized,
                source="official",
                source_label="拾源官网 (yangzz.online)",
            )
            parsed["endpoint"] = manifest_endpoint
            return parsed
    except Exception:
        pass
    html, final_url = _fetch_text(normalized, timeout=_HTTP_TIMEOUT)
    return _parse_official_site_html(html, base_url=final_url or normalized)


def _check_github(repo: str = DEFAULT_GITHUB_REPO) -> dict:
    """探测 GitHub：优先 Releases API，遇 403 限流时回退解析 releases/latest 重定向。"""
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        parsed = _parse_github_release(_fetch_json(api_url, timeout=_HTTP_TIMEOUT))
        parsed["endpoint"] = api_url
        return parsed
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 429):
            raise
    # API 限流回退：请求网页 releases/latest 获取重定向后的 tag
    web_latest = f"https://github.com/{repo}/releases/latest"
    html, final_url = _fetch_text(web_latest, timeout=_HTTP_TIMEOUT)
    tag_match = _GITHUB_TAG_RE.search(final_url) or _GITHUB_TAG_RE.search(html)
    if not tag_match:
        raise RuntimeError("GitHub Releases 页面未解析到最新版本号")
    tag = tag_match.group(1)
    version = tag.lstrip("vV")
    asset_name = f"SourceLoom_{version}_x64-setup.exe"
    download_url = f"https://github.com/{repo}/releases/download/{tag}/{asset_name}"
    sha256 = _extract_sha256_for_asset(html, asset_name)
    return {
        "latest_version": version,
        "tag": tag,
        "notes": "",
        "published_at": None,
        "release_url": f"https://github.com/{repo}/releases/tag/{tag}",
        "asset_name": asset_name,
        "download_url": download_url,
        "size_bytes": 0,
        "sha256": sha256,
        "source": "github",
        "source_label": "GitHub Releases",
        "endpoint": web_latest,
    }


def _select_best_candidate(official_res: dict | None,
                           github_res: dict | None) -> dict:
    """双源优选规则：
    1. 任一源失败时采用成功的另一源；
    2. 双源均成功时，取语义版本号更高者；
    3. 双源版本号相同时，优先采用拾源官网（国内直连下载快），并补齐 GitHub 的更新说明（notes）。
    """
    if official_res and not github_res:
        return official_res
    if github_res and not official_res:
        return github_res
    assert official_res is not None and github_res is not None
    v_off = parse_version(official_res["latest_version"])
    v_gh = parse_version(github_res["latest_version"])
    if v_gh > v_off:
        return github_res
    if v_off > v_gh:
        return official_res
    merged = dict(official_res)
    if not merged.get("notes") and github_res.get("notes"):
        merged["notes"] = github_res["notes"]
    if not merged.get("published_at") and github_res.get("published_at"):
        merged["published_at"] = github_res["published_at"]
    if not merged.get("sha256") and github_res.get("sha256"):
        merged["sha256"] = github_res["sha256"]
    return merged


def check_for_update(conn, *, channel: str | None = None,
                     manifest_url: str | None = None) -> dict:
    """按选定渠道检查新版本；仅在用户主动点击时发起网络请求。"""
    settings = load_settings(conn)
    explicit_manifest = (manifest_url if manifest_url is not None else settings["manifest_url"]).strip()
    chosen_channel = (channel or settings["channel"] or "auto").strip().lower()
    if chosen_channel not in VALID_CHANNELS:
        raise ValueError(f"未知的更新渠道：{chosen_channel}")

    errors: list[str] = []
    parsed: dict | None = None

    if explicit_manifest and manifest_url is not None:
        try:
            parsed = _parse_custom_manifest(_fetch_json(explicit_manifest), base_url=explicit_manifest)
        except Exception as exc:
            raise RuntimeError(f"检查更新失败：{exc}") from exc
    elif chosen_channel == "official":
        try:
            parsed = _check_official_site(OFFICIAL_SITE_URL)
        except Exception as exc:
            raise RuntimeError(f"无法从拾源官网（{OFFICIAL_SITE_URL}）获取更新：{exc}") from exc
    elif chosen_channel == "github":
        try:
            parsed = _check_github(settings["github_repo"])
        except Exception as exc:
            raise RuntimeError(f"无法从 GitHub（{GITHUB_REPO_URL}）获取更新：{exc}") from exc
    else:
        # auto：并发探测拾源官网与 GitHub
        official_res: dict | None = None
        github_res: dict | None = None
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="update-check") as pool:
            fut_off = pool.submit(_check_official_site, OFFICIAL_SITE_URL)
            fut_gh = pool.submit(_check_github, settings["github_repo"])
            try:
                official_res = fut_off.result()
            except Exception as exc:
                errors.append(f"官网：{exc}")
            try:
                github_res = fut_gh.result()
            except Exception as exc:
                errors.append(f"GitHub：{exc}")
        if not official_res and not github_res:
            raise RuntimeError("无法连接更新源（" + "；".join(errors) + "）")
        parsed = _select_best_candidate(official_res, github_res)

    latest = parsed["latest_version"]
    if not latest:
        raise RuntimeError("更新源未返回有效版本号")
    now = store.now_iso()
    save_settings(
        conn,
        channel=chosen_channel if channel is not None else None,
        last_checked_at=now,
        last_remote_version=latest,
        last_source=parsed.get("source"),
    )
    return {
        "current_version": __version__,
        "latest_version": latest,
        "has_update": is_newer(latest, __version__),
        "channel": chosen_channel,
        "checked_at": now,
        **parsed,
    }


def _safe_installer_name(version: str, asset_name: str | None = None) -> str:
    candidate = Path(asset_name or "").name
    if candidate and candidate.lower().endswith(".exe") and re.fullmatch(r"[A-Za-z0-9._-]+", candidate):
        return candidate
    clean_ver = re.sub(r"[^0-9A-Za-z._-]", "", version or "latest")
    return f"SourceLoom_{clean_ver}_x64-setup.exe"


def download_status() -> dict:
    with _download_lock:
        return dict(_download_state)


def _download_worker(url: str, version: str, target: Path, expected_sha256: str | None) -> None:
    part = target.with_suffix(target.suffix + ".part")
    hasher = hashlib.sha256()
    downloaded = 0
    total = 0
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": f"SourceLoom/{__version__}"}
        )
        with urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT) as response:
            header_len = response.headers.get("Content-Length")
            total = int(header_len) if header_len and header_len.isdigit() else 0
            with _download_lock:
                _download_state["total_bytes"] = total
            with open(part, "wb") as handle:
                while True:
                    chunk = response.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    handle.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    with _download_lock:
                        _download_state["downloaded_bytes"] = downloaded
                        if total > 0:
                            _download_state["progress"] = round(min(1.0, downloaded / total), 4)
        digest = hasher.hexdigest().lower()
        if expected_sha256 and digest != expected_sha256.lower():
            part.unlink(missing_ok=True)
            raise RuntimeError(
                f"安装包 SHA256 校验不通过（期望 {expected_sha256[:12]}…，实际 {digest[:12]}…），已中止安装"
            )
        os.replace(part, target)
        with _download_lock:
            _download_state.update({
                "status": "verified",
                "version": version,
                "installer_path": str(target),
                "downloaded_bytes": downloaded,
                "total_bytes": total or downloaded,
                "progress": 1.0,
                "sha256": digest,
                "sha256_verified": bool(expected_sha256),
                "error": None,
            })
    except Exception as exc:
        part.unlink(missing_ok=True)
        with _download_lock:
            _download_state.update({
                "status": "error",
                "error": str(exc),
            })


def start_download(*, download_url: str, version: str,
                   asset_name: str | None = None,
                   expected_sha256: str | None = None,
                   sync: bool = False) -> dict:
    """下载安装包到 <app_home>/updates/ 并可选校验 SHA256。"""
    url = (download_url or "").strip()
    if not url.startswith(("https://", "http://")):
        raise ValueError("下载地址必须以 https:// 或 http:// 开头")
    filename = _safe_installer_name(version, asset_name)
    target = updates_dir() / filename

    with _download_lock:
        if _download_state["status"] == "downloading":
            return dict(_download_state)
        _download_state.update({
            "status": "downloading",
            "version": version,
            "url": url,
            "installer_path": str(target),
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "progress": 0.0,
            "sha256": None,
            "sha256_verified": False,
            "error": None,
        })

    if sync:
        _download_worker(url, version, target, expected_sha256)
        return download_status()

    thread = threading.Thread(
        target=_download_worker,
        args=(url, version, target, expected_sha256),
        name="app-update-download",
        daemon=True,
    )
    thread.start()
    return download_status()


def _find_pg_dump() -> Path | None:
    try:
        home = pg0_runtime._ascii_home()
        for candidate in sorted((home / "installation").glob("*/bin/pg_dump.exe")):
            if candidate.is_file():
                return candidate
    except Exception:
        pass
    return None


def _prune_old_backups(directory: Path, keep: int = MAX_KEEP_BACKUPS) -> None:
    files = sorted(
        (p for p in directory.iterdir() if p.is_file() and p.name.startswith("pre-update-")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for obsolete in files[keep:]:
        try:
            obsolete.unlink()
        except OSError:
            pass


def _ensure_data_pointer_locked() -> tuple[str, bool]:
    """若当前未通过环境变量覆盖数据目录，确保 data-location.txt 锁定当前目录。"""
    if os.environ.get("SHIYUAN_HOME"):
        return str(config.app_home()), False
    current = config.app_home().resolve()
    pointer = config.data_pointer_path()
    existing = config.pointer_data_dir()
    if existing is not None and existing.resolve() == current:
        return str(pointer), False
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_text(str(current), encoding="utf-8")
    return str(pointer), True


def prepare_update(conn) -> dict:
    """升级前无损保护：锁定数据目录指针 + PG CHECKPOINT + 自动备份。"""
    from . import migrations

    data_dir = config.app_home().resolve()
    pointer_path, pointer_written = _ensure_data_pointer_locked()

    checkpoint_ok = False
    try:
        conn.execute("CHECKPOINT")
        checkpoint_ok = True
    except Exception:
        checkpoint_ok = False

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    clean_ver = re.sub(r"[^0-9A-Za-z._-]", "", __version__)
    bdir = backups_dir()
    backup_path: Path | None = None
    backup_kind = "none"

    pg_dump = _find_pg_dump()
    if pg_dump is not None:
        dump_target = bdir / f"pre-update-v{clean_ver}-{stamp}.dump"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            proc = subprocess.run(
                [str(pg_dump), "--format=custom", "--file", str(dump_target), config.database_url()],
                check=False,
                capture_output=True,
                timeout=120,
                creationflags=flags,
            )
            if proc.returncode == 0 and dump_target.is_file() and dump_target.stat().st_size > 0:
                backup_path = dump_target
                backup_kind = "pg_dump"
            else:
                dump_target.unlink(missing_ok=True)
        except Exception:
            dump_target.unlink(missing_ok=True)

    if backup_path is None:
        snapshot_target = bdir / f"pre-update-v{clean_ver}-{stamp}.json"
        snapshot = {
            "created_at": store.now_iso(),
            "app_version": __version__,
            "schema_version": migrations.current_version(conn),
            "data_dir": str(data_dir),
            "database_url_redacted": re.sub(r"://[^@]+@", "://***@", config.database_url()),
            "counts": {
                "sources": conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
                "assets": conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0],
                "projects": conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0],
                "chunks": conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
                "knowledge_atoms": conn.execute("SELECT COUNT(*) FROM knowledge_atoms").fetchone()[0],
            },
            "sources": [dict(row) for row in conn.execute("SELECT source_id, label, root_uri, kind FROM sources").fetchall()],
            "projects": [dict(row) for row in conn.execute("SELECT project_id, name, privacy_policy, status FROM projects").fetchall()],
            "migrations": migrations.applied_versions(conn),
        }
        snapshot_target.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        backup_path = snapshot_target
        backup_kind = "metadata_snapshot"

    _prune_old_backups(bdir, keep=MAX_KEEP_BACKUPS)
    store.log_event(
        conn, "pre_update_backup", None,
        detail=f"v{__version__}:{backup_kind}:{backup_path.name}", outcome="ok",
    )
    conn.commit()
    return {
        "ready": True,
        "current_version": __version__,
        "schema_version": migrations.current_version(conn),
        "data_dir": str(data_dir),
        "pointer": pointer_path,
        "pointer_written": pointer_written,
        "checkpoint_ok": checkpoint_ok,
        "backup_kind": backup_kind,
        "backup_path": str(backup_path),
    }


def list_backups() -> dict:
    bdir = backups_dir()
    items = []
    for entry in sorted(bdir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if entry.is_file() and entry.name.startswith("pre-update-"):
            stat = entry.stat()
            items.append({
                "name": entry.name,
                "path": str(entry),
                "size_bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
            })
    return {"directory": str(bdir), "items": items}
