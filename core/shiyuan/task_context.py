"""Read-only, local task packets. A hit is a lead, never a verified assertion."""
from __future__ import annotations

import re
from collections import Counter

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import privacy_gate, projects, query as query_tools, search


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    goal: str = Field(min_length=1, max_length=500)
    hard_constraints: list[str] = Field(default_factory=list, max_length=6)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    source_id: str | None = Field(default=None, min_length=1, max_length=128)
    max_chars: int = Field(default=4000, ge=200, le=12000, strict=True)

    @field_validator("hard_constraints")
    @classmethod
    def validate_terms(cls, terms: list[str]) -> list[str]:
        if any(not term or len(term) > 100 for term in terms):
            raise ValueError("每条待核对内容限 1 至 100 个字符")
        return list(dict.fromkeys(terms))


def _candidates(conn, query, scope, *, external, literal):
    result = search.search(conn, query, limit=24, use_vector=False,
                           use_family=False, drop_stale=True, **scope)
    hits = [hit for hit in result["items"]
            if not hit.get("weak") and not hit.get("stale") and hit.get("passages")]
    if not hits:
        return []
    blocked = privacy_gate.local_only_asset_ids(
        conn, [h["asset_id"] for h in hits]) if external else set()
    # Recheck membership and version against the selected location. Never serialize
    # sibling paths, family alternatives, or other search metadata into the packet.
    locations = [h["location_id"] for h in hits]
    marks = ",".join("?" for _ in locations)
    chunks = list({p["chunk_id"] for h in hits for p in h["passages"] if p.get("chunk_id")})
    if not chunks:
        return []
    chunk_marks = ",".join("?" for _ in chunks)
    rows = conn.execute(
        "SELECT l.location_id, l.asset_id, v.version_id, l.source_id, c.chunk_id, c.text AS chunk_text,"
        " EXISTS (SELECT 1 FROM version_candidates u WHERE u.asset_id=l.asset_id"
        " AND u.source_id=l.source_id AND u.state IN ('pending','confirming','failed')) AS pending"
        " FROM asset_locations l JOIN content_versions v ON v.asset_id=l.asset_id"
        " JOIN chunks c ON c.version_id=v.version_id AND c.asset_id=l.asset_id"
        f" WHERE c.chunk_id IN ({chunk_marks}) AND l.location_id IN ({marks}) AND l.selected=1 AND v.is_current=1"
        " AND l.availability='AVAILABLE'", [*chunks, *locations]).fetchall()
    current = {(r["location_id"], r["chunk_id"]): r for r in rows}
    first, extra = [], []
    for h in hits:
        if h["asset_id"] in blocked:
            continue
        for i, passage in enumerate(h["passages"]):
            row = current.get((h["location_id"], passage.get("chunk_id")))
            if not row or row["asset_id"] != h["asset_id"]:
                continue
            if scope["source_id"] and row["source_id"] != scope["source_id"]:
                continue
            snippet = passage.get("snippet") or ""
            if not snippet or not passage.get("chunk_id"):
                continue
            phrase = " ".join(query.split())
            if literal and phrase.casefold() not in snippet.casefold():
                # The search preview may center on an earlier word in the same chunk.
                # Anchor literal checks to the original text, never to a different file.
                text = " ".join(row["chunk_text"].split())
                match = re.search(re.escape(phrase), text, re.IGNORECASE)
                if not match:
                    continue
                start = max(0, match.start() - 55)
                end = match.end() + 55
                snippet = ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")
            unit = {key: h[key] for key in ("location_id", "asset_id", "name", "ext")}
            unit.update({key: passage.get(key) for key in ("chunk_id", "page", "sheet", "range", "snippet")})
            unit.update(version_id=row["version_id"], pending_update=bool(row["pending"]))
            if not external:
                unit["path"] = h["path"]
            (extra if i else first).append(unit)
    return first + extra


def build(conn, task: TaskRequest, *, external=False) -> dict:
    pid = task.project_id
    if pid:
        project = conn.execute(
            "SELECT privacy_policy FROM projects WHERE project_id=? AND status='active'",
            (pid,)).fetchone()
        if not project or (external and project["privacy_policy"] != "external_allowed"):
            raise ValueError("项目不可用")
    allowed, excluded = projects.asset_filter(conn, pid, "project")
    scope = dict(source_id=task.source_id, allowed_assets=allowed, excluded_assets=excluded)
    queries = list(dict.fromkeys([task.goal, *task.hard_constraints]))
    groups = [_candidates(conn, q, scope, external=external,
                          literal=q in task.hard_constraints) for q in queries]
    # One bounded retry for conversational goals only. Never relax a literal requirement.
    retry = None
    if not groups[0] and task.goal not in task.hard_constraints:
        short = query_tools.strip_question(task.goal)
        short = re.sub(r"^(?:我们|我|是否|应该|需要|可以|继续|请|帮我|复盘|整理|关于|之前|想要|想)+",
                       "", short)
        short = re.sub(r"(?:我们)?自己的", " ", short).strip()
        if len(short) >= 2 and short != task.goal:
            retry = short
            groups[0] = _candidates(conn, retry, scope, external=external, literal=False)
    # Prefer documents that independently match multiple topics, then preserve search rank.
    support = Counter(aid for group in groups for aid in {e["asset_id"] for e in group})
    for group in groups:
        group.sort(key=lambda e: -support[e["asset_id"]])
    # One turn per topic before spending the remaining budget. Different topics
    # can cite the same chunk without repeating its text.
    evidence, seen, counts = [], {}, {}
    used = 0
    for depth in range(max(map(len, groups), default=0)):
        for q, group in zip(queries, groups):
            if depth >= len(group):
                continue
            unit = group[depth]
            key = (unit["chunk_id"], unit["snippet"])
            # Two queries may center the same chunk differently. Reuse the displayed
            # snippet only when it contains the literal term being attributed to it.
            if q in task.hard_constraints:
                shared = next((e for e in evidence if e["chunk_id"] == unit["chunk_id"]
                               and " ".join(q.split()).casefold() in e["snippet"].casefold()), None)
                if shared:
                    if q not in shared["topics"]:
                        shared["topics"].append(q)
                    continue
            if key in seen:
                if q not in seen[key]["topics"]:
                    seen[key]["topics"].append(q)
                continue
            aid = unit["asset_id"]
            cost = len(unit["snippet"])
            if len(evidence) >= 8 or used + cost > task.max_chars or counts.get(aid, 0) >= 2:
                continue
            unit.update(n=len(evidence) + 1, topics=[q])
            evidence.append(unit)
            seen[key] = unit
            counts[aid] = counts.get(aid, 0) + 1
            used += cost
    coverage = []
    for q in queries:
        matched = [item for item in evidence if q in item["topics"]]
        coverage.append({"topic": q, "references": [item["n"] for item in matched],
                         "documents": len({item["asset_id"] for item in matched})})
    missing = [{"topic": q, "reason": "budget" if group else "no_match"}
               for q, group in zip(queries, groups)
               if not any(q in item["topics"] for item in evidence)]
    return {
        "goal": task.goal, "hard_constraints": task.hard_constraints,
        "scope": {"source_id": task.source_id, "project_id": pid},
        "evidence": evidence, "missing_evidence": missing, "coverage": coverage,
        "stale_warnings": list(dict.fromkeys(
            e["name"] for e in evidence if e["pending_update"])),
        "budget": {"max_chars": task.max_chars, "used_chars": used},
        "meta": {"mode": "deterministic_only", "model_calls": 0, "retry_query": retry,
                 "notice": "片段仅供核对，关键词命中不代表条件成立。缺口仅限本次检索范围。"},
    }
