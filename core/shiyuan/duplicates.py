"""近似重复文件审核：在用户主动放入的资料之间找高度相似的文件。

用户自行选择文件入库后，文件数量有限，近似重复主要来自同一份资料的
改名副本或小改动版本。这里按“内容哈希相同”或“正文 8 字片段高度重合”
归组，交给用户决定全部保留还是只保留一份。
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from . import config, sprite, store

SIMILAR_THRESHOLD = 0.85
MIN_TEXT_CHARS = 120
TEXT_LIMIT = 40_000
SHINGLE_SIZE = 8
# 候选生成：只把 1/32 的片段放进倒排索引，候选对再用完整片段做 containment 校验。
# 这样避免 N² 全量比较，同时保留“短文档被长文档包含”也算重复的原有语义。
ANCHOR_MOD = 32
# 某个片段出现在过多文档里（模板页/通用段落）时不再用它生成候选，防止退化成全比较。
MAX_ANCHOR_BUCKET = 128
# 极端语料（大量模板化文档）下的硬上限：宁可少报，也不能让知识库页卡死。
MAX_COMPARED_PAIRS = 300_000


def _normalize(text: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (text or "").lower())[:TEXT_LIMIT]


def _shingles(text: str) -> set[int]:
    compact = _normalize(text)
    if len(compact) <= SHINGLE_SIZE:
        return set()
    return {
        hash(compact[index:index + SHINGLE_SIZE])
        for index in range(len(compact) - SHINGLE_SIZE + 1)
    }


def _containment(left: set[int], right: set[int]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def _text_for_version(conn: sqlite3.Connection, version_id: str) -> str:
    parts: list[str] = []
    total = 0
    for row in conn.execute(
        "SELECT text FROM chunks WHERE version_id = ? ORDER BY ordinal",
        (version_id,),
    ):
        piece = row["text"] or ""
        parts.append(piece)
        total += len(piece)
        if total >= TEXT_LIMIT:
            break
    return "\n".join(parts)


def _signature(asset_ids: list[str], source_id: str | None = None) -> str:
    raw = "|".join(sorted(asset_ids)).encode("utf-8")
    if source_id:
        raw = f"{source_id}|".encode("utf-8") + raw
    return "dup_" + hashlib.sha1(raw).hexdigest()[:24]


def _load_items(conn: sqlite3.Connection, source_id: str | None = None) -> list[dict]:
    clauses = [
        "l.selected = 1",
        "l.availability = 'AVAILABLE'",
        "a.superseded_by IS NULL",
    ]
    params: list = []
    if source_id:
        clauses.append("l.source_id = ?")
        params.append(source_id)
    rows = conn.execute(
        "SELECT l.location_id, l.asset_id, l.path, l.ext, l.size, l.first_seen_at,"
        " v.version_id, v.hash, s.kind AS source_kind, s.label AS source_label"
        " FROM asset_locations l"
        " JOIN assets a ON a.asset_id = l.asset_id"
        " JOIN content_versions v ON v.asset_id = l.asset_id AND v.is_current = 1"
        " JOIN sources s ON s.source_id = l.source_id"
        " WHERE " + " AND ".join(clauses)
        + " ORDER BY l.first_seen_at DESC",
        params,
    ).fetchall()
    items: list[dict] = []
    seen_assets: set[str] = set()
    for row in rows:
        if row["asset_id"] in seen_assets:
            continue
        seen_assets.add(row["asset_id"])
        text = _text_for_version(conn, row["version_id"])
        items.append({
            "location_id": row["location_id"],
            "asset_id": row["asset_id"],
            "path": row["path"],
            "name": Path(row["path"]).name,
            "ext": row["ext"],
            "size": int(row["size"] or 0),
            "date": row["first_seen_at"],
            "version_id": row["version_id"],
            "hash": row["hash"],
            "source_kind": row["source_kind"],
            "source_label": row["source_label"],
            # 收件箱与知识库目录都是拾源保存的副本，可以安全删除。
            "managed": row["source_kind"] in {"inbox", "library"},
            "chars": len(_normalize(text)),
            "text": text,
        })
    return items


def _decisions(conn: sqlite3.Connection) -> dict[str, str]:
    return {
        row["signature"]: row["decision"]
        for row in conn.execute("SELECT signature, decision FROM duplicate_reviews")
    }


def _find_groups(items: list[dict]) -> list[dict]:
    count = len(items)
    parent = list(range(count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    # 1) 内容哈希完全相同：直接合并，不必再算片段相似度。
    by_hash: dict[str, list[int]] = {}
    for index, item in enumerate(items):
        digest = str(item["hash"] or "")
        if digest.startswith("sha256:"):
            by_hash.setdefault(digest, []).append(index)
    for members in by_hash.values():
        for index in members[1:]:
            union(members[0], index)

    # 2) 候选生成：只把 1/32 的片段放进倒排索引，且不保留整篇文档的 shingle 集合，
    #    否则大库（上万文件）仅片段缓存就要数百 MB。
    anchor_index: dict[int, int | list[int]] = {}
    for index, item in enumerate(items):
        if item["chars"] < MIN_TEXT_CHARS:
            continue
        for value in _shingles(item["text"]):
            if value % ANCHOR_MOD:
                continue
            existing = anchor_index.get(value)
            if existing is None:
                anchor_index[value] = index
            elif isinstance(existing, int):
                if existing != index:
                    anchor_index[value] = [existing, index]
            elif existing[-1] != index:
                existing.append(index)

    candidate_pairs: set[tuple[int, int]] = set()
    # 先处理小桶：稀有片段更可能是真正的重复线索，预算耗尽前先找确定的分组。
    for bucket in sorted(
            (value for value in anchor_index.values() if not isinstance(value, int)),
            key=len):
        if len(bucket) > MAX_ANCHOR_BUCKET:
            continue
        stop = False
        for position, left in enumerate(bucket):
            for right in bucket[position + 1:]:
                if len(candidate_pairs) >= MAX_COMPARED_PAIRS:
                    stop = True
                    break
                candidate_pairs.add((left, right) if left < right else (right, left))
            if stop:
                break
        if stop:
            break
    del anchor_index

    # 3) 只为候选文档重算片段集合，再做 containment 校验。
    shingle_cache: dict[int, set[int]] = {}

    def shingles_of(index: int) -> set[int]:
        values = shingle_cache.get(index)
        if values is None:
            values = _shingles(items[index]["text"])
            shingle_cache[index] = values
        return values

    for left, right in candidate_pairs:
        if find(left) == find(right):
            continue
        if _containment(shingles_of(left), shingles_of(right)) >= SIMILAR_THRESHOLD:
            union(left, right)
    del candidate_pairs

    buckets: dict[int, list[int]] = {}
    for index in range(count):
        buckets.setdefault(find(index), []).append(index)

    groups = []
    for members in buckets.values():
        if len(members) < 2:
            continue
        similarity = 0.0
        identical = True
        for position, left in enumerate(members):
            for right in members[position + 1:]:
                if (items[left]["hash"] == items[right]["hash"]
                        and str(items[left]["hash"]).startswith("sha256:")):
                    similarity = 1.0
                    continue
                identical = False
                similarity = max(
                    similarity,
                    _containment(shingles_of(left), shingles_of(right)),
                )
        groups.append({
            "asset_ids": [items[index]["asset_id"] for index in members],
            "similarity": round(similarity, 3),
            "reason": "identical" if identical else "similar",
            "items": [items[index] for index in members],
        })
    groups.sort(key=lambda group: (-group["similarity"], -len(group["items"])))
    return groups


def list_groups(conn: sqlite3.Connection, limit: int = 50,
                offset: int = 0, source_id: str | None = None) -> dict:
    items = _load_items(conn, source_id)
    decisions = _decisions(conn)
    result = []
    for group in _find_groups(items):
        signature = _signature(group["asset_ids"], source_id)
        if decisions.get(signature) == "keep_all":
            continue
        result.append({
            "signature": signature,
            "similarity": group["similarity"],
            "reason": group["reason"],
            "items": [
                {
                    "location_id": item["location_id"],
                    "asset_id": item["asset_id"],
                    "name": item["name"],
                    "path": item["path"],
                    "ext": item["ext"],
                    "size": item["size"],
                    "date": item["date"],
                    "chars": item["chars"],
                    "source_label": item["source_label"],
                    "managed": item["managed"],
                }
                for item in group["items"]
            ],
        })
    start = max(0, offset)
    page_size = max(1, min(limit, 200))
    return {
        "items": result[start:start + page_size],
        "count": len(result),
        "threshold": SIMILAR_THRESHOLD,
    }


def _managed_roots() -> list[Path]:
    roots: list[Path] = []
    try:
        roots.append(sprite.inbox_root().resolve())
    except OSError:
        pass
    try:
        roots.append((config.app_home() / "libraries").resolve())
    except OSError:
        pass
    return roots


def _remove_managed_copy(path: str) -> bool:
    """只删除拾源自己保存的副本；用户原文件绝不删除。"""
    target = Path(path)
    try:
        resolved = target.resolve()
        for root in _managed_roots():
            if root in resolved.parents:
                target.unlink()
                return True
        return False
    except (OSError, ValueError):
        return False


def decide(conn: sqlite3.Connection, signature: str, decision: str,
           keep_asset_id: str | None = None, source_id: str | None = None) -> dict:
    if decision not in {"keep_all", "keep_one"}:
        raise ValueError("未知的处理方式")
    groups = {}
    for group in _find_groups(_load_items(conn, source_id)):
        group["signature"] = _signature(group["asset_ids"], source_id)
        groups[group["signature"]] = group
    group = groups.get(signature)
    if group is None:
        raise KeyError("这组文件已经处理或已变化")
    asset_ids = [item["asset_id"] for item in group["items"]]
    removed = 0
    deleted_files = 0
    keep = keep_asset_id or group["items"][0]["asset_id"]
    if keep not in asset_ids:
        raise ValueError("要保留的文件不在这组里")
    stamp = store.now_iso()
    if decision == "keep_one":
        for item in group["items"]:
            if item["asset_id"] == keep:
                continue
            store.mark_superseded(conn, item["asset_id"], keep)
            locations = [
                row["location_id"] for row in conn.execute(
                    "SELECT location_id FROM asset_locations WHERE asset_id = ?",
                    (item["asset_id"],))
            ]
            store.set_locations_selected(conn, locations, False)
            if locations:
                marks = ",".join("?" for _ in locations)
                conn.execute(
                    f"DELETE FROM source_origins WHERE location_id IN ({marks})",
                    locations)
            if item["managed"] and _remove_managed_copy(item["path"]):
                deleted_files += 1
                store.mark_missing(conn, locations)
            removed += 1
    conn.execute(
        "INSERT INTO duplicate_reviews (signature, asset_ids, decision, keep_asset_id,"
        " created_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(signature) DO UPDATE SET decision = excluded.decision,"
        " keep_asset_id = excluded.keep_asset_id, created_at = excluded.created_at",
        (signature, "|".join(sorted(asset_ids)), decision, keep if decision == "keep_one" else None,
         stamp),
    )
    conn.commit()
    return {
        "signature": signature,
        "decision": decision,
        "keep_asset_id": keep,
        "removed": removed,
        "deleted_files": deleted_files,
    }
