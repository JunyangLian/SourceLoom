"""Saved task inputs and user decisions. Rebuild evidence on read, never persist source text."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, StrictBool
from psycopg.types.json import Jsonb

from . import privacy_gate, projects, store, task_context
from .task_context import TaskRequest


class Changed(ValueError):
    """Another session updated the task or a referenced excerpt."""


class SaveRequest(TaskRequest):
    mcp_enabled: StrictBool = False


class UpdateRequest(SaveRequest):
    revision: int = Field(ge=1, strict=True)


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location_id: str = Field(min_length=1, max_length=128)
    version_id: str = Field(min_length=1, max_length=128)
    chunk_id: str = Field(min_length=1, max_length=128)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=1, strict=True)
    decision: str = Field(min_length=1, max_length=500)
    rationale: str = Field(min_length=1, max_length=2000)
    next_step: str = Field(default="", max_length=500)
    references: list[Reference] = Field(default_factory=list, max_length=8)


class SavedLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=128)


def _load(conn, task_id, *, lock=False):
    row = conn.execute("SELECT * FROM task_contexts WHERE task_id=?" +
                       (" FOR UPDATE" if lock else ""), (task_id,)).fetchone()
    if not row:
        raise KeyError(task_id)
    return dict(row)


def _request(row):
    return TaskRequest(**{key: row[key] for key in TaskRequest.model_fields})


def _scope(conn, task, *, external=False):
    if task.source_id and store.get_source(conn, task.source_id) is None:
        raise ValueError("原知识库已移除，无法在原范围内恢复任务")
    if external and task.source_id and privacy_gate.source_has_local_only_project(conn, task.source_id):
        raise ValueError("该知识库关联仅限本地的项目，不能共享任务")
    if task.project_id:
        row = conn.execute("SELECT privacy_policy FROM projects WHERE project_id=? AND status='active'",
                           (task.project_id,)).fetchone()
        if not row:
            raise ValueError("项目不存在或已归档")
        if external and row["privacy_policy"] != "external_allowed":
            raise ValueError("仅限本地的项目不能共享任务")


def list_saved(conn, source_id=None):
    # A missing source must never become a global query after a library is removed.
    where = ("t.source_id=? " if source_id else
             "(t.source_id IS NULL OR NOT EXISTS(SELECT 1 FROM sources s WHERE s.source_id=t.source_id)) ")
    rows = conn.execute(
        "SELECT t.*, (SELECT COUNT(*) FROM task_decisions d WHERE d.task_id=t.task_id) AS decision_count"
        f" FROM task_contexts t WHERE {where}"
        "ORDER BY t.updated_at DESC, t.task_id", (source_id,) if source_id else ()).fetchall()
    return {"items": [dict(r) for r in rows]}


def save(conn, data: SaveRequest, task_id=None):
    _scope(conn, data, external=data.mcp_enabled)
    now = store.now_iso_us()
    with conn:
        if task_id is None:
            task_id = store.new_id("task")
            conn.execute(
                "INSERT INTO task_contexts(task_id,project_id,source_id,goal,hard_constraints,"
                "max_chars,mcp_enabled,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (task_id, data.project_id, data.source_id, data.goal, Jsonb(data.hard_constraints),
                 data.max_chars, data.mcp_enabled, now, now))
        else:
            old = _load(conn, task_id, lock=True)
            if (not isinstance(data, UpdateRequest) or old["revision"] != data.revision):
                raise Changed("任务已更新，请重新打开后再保存")
            if (old["project_id"], old["source_id"]) != (data.project_id, data.source_id):
                raise ValueError("任务范围不能修改，请另存为新任务")
            conn.execute(
                "UPDATE task_contexts SET goal=?,hard_constraints=?,max_chars=?,mcp_enabled=?,"
                "updated_at=?,revision=revision+1 WHERE task_id=?",
                (data.goal, Jsonb(data.hard_constraints), data.max_chars, data.mcp_enabled, now, task_id))
        return _load(conn, task_id)


def delete(conn, task_id, revision):
    with conn:
        if _load(conn, task_id, lock=True)["revision"] != revision:
            raise Changed("任务已更新，请重新打开后再删除")
        conn.execute("DELETE FROM task_contexts WHERE task_id=?", (task_id,))
    return {"deleted": True}


def _ref_key(ref):
    return ref["location_id"], ref["version_id"], ref["chunk_id"]


def append_decision(conn, task_id, data: DecisionRequest):
    with conn:
        row = _load(conn, task_id, lock=True)
        if data.revision != row["revision"]:
            raise Changed("任务已更新，请重新打开后再记录")
        task = _request(row)
        _scope(conn, task)
        refs = []
        if data.references:
            packet = task_context.build(conn, task)
            valid = {_ref_key(e): e for e in packet["evidence"]}
            for key in dict.fromkeys(_ref_key(r.model_dump()) for r in data.references):
                if key not in valid:
                    raise Changed("依据已变化，请重新收集证据并核对")
                item = valid[key]
                refs.append({k: item[k] for k in
                             ("name", "location_id", "asset_id", "version_id", "chunk_id", "page", "sheet")})
        now = store.now_iso_us()
        conn.execute(
            "INSERT INTO task_decisions(decision_id,task_id,task_revision,goal,decision,rationale,"
            "next_step,evidence_refs,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (store.new_id("decision"), task_id, data.revision, row["goal"], data.decision,
             data.rationale, data.next_step, Jsonb(refs), now))
        conn.execute("UPDATE task_contexts SET updated_at=?, revision=revision+1 WHERE task_id=?",
                     (now, task_id))
        return _load(conn, task_id)


def _history(conn, task, task_id, *, unavailable=False):
    rows = conn.execute(
        "SELECT * FROM task_decisions WHERE task_id=? ORDER BY created_at DESC,decision_id",
        (task_id,)).fetchall()
    history = [dict(row) for row in rows]
    if unavailable:
        for decision in history:
            for ref in decision["evidence_refs"]:
                ref["state"] = "unavailable"
        return history
    locations = list({ref["location_id"] for d in history for ref in d["evidence_refs"]})
    if not locations:
        return history
    allowed, excluded = projects.asset_filter(conn, task.project_id, "project")
    current = {}
    for r in conn.execute(
        "SELECT l.location_id,l.asset_id,l.source_id,v.version_id,l.mtime_ns>v.mtime_ns AS stale,"
        " EXISTS(SELECT 1 FROM version_candidates u WHERE u.asset_id=l.asset_id AND u.source_id=l.source_id"
        " AND u.state IN ('pending','confirming','failed')) AS pending"
        " FROM asset_locations l JOIN content_versions v ON v.asset_id=l.asset_id AND v.is_current=1"
        " WHERE l.location_id=ANY(?) AND l.selected=1 AND l.availability='AVAILABLE'", (locations,)):
        if task.source_id and r["source_id"] != task.source_id:
            continue
        if r["asset_id"] in excluded or (allowed is not None and r["asset_id"] not in allowed):
            continue
        current[r["location_id"]] = r
    for decision in history:
        for ref in decision["evidence_refs"]:
            live = current.get(ref["location_id"])
            if live is None or live["asset_id"] != ref["asset_id"]:
                ref["state"] = "unavailable"
            elif live["version_id"] != ref["version_id"] or live["stale"]:
                ref["state"] = "changed"
            else:
                ref["state"] = "pending" if live["pending"] else "current"
    return history


def resume(conn, task_id, *, external=False, bound_project=None):
    row = _load(conn, task_id)
    task = _request(row)
    if external:
        # Project tokens must match exactly. A global task cannot be narrowed after
        # saving: its goal and phrases may themselves contain private information.
        expected = task.project_id or projects.GLOBAL_PROJECT_ID
        if not row["mcp_enabled"] or (bound_project and bound_project != expected):
            raise KeyError(task_id)
    try:
        _scope(conn, task, external=external)
    except ValueError as exc:
        if external:
            raise
        # Keep personal notes after deletion/archival without ever querying globally.
        decisions = _history(conn, task, task_id, unavailable=True)
        return {"task": row, "context": None, "scope_issue": str(exc), "decisions": decisions}
    packet = task_context.build(conn, task, external=external)
    if external:
        # Free-form private decisions are deliberately excluded from this read tool.
        return packet
    return {"task": row, "context": packet, "decisions": _history(conn, task, task_id)}
