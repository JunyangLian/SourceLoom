"""HTTP 接口：桌面端通过 127.0.0.1 与 Knowledge Core 通信。

只监听回环地址；所有接口都只读用户文件，不提供移动/删除原件的操作。
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import os
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import (__version__, agent, app_updater, config, db, duplicates, embeddings, external,
               facsimile, families, indexer, ingest, ingest_records, intelligence, inventory,
               job_queue, knowledge, knowledge_governance, knowledge_pack, libraries,
               maintenance, model_settings, ocr, origins, personal_agent, preview, privacy_gate,
               projects, query, redaction, scanner, search, secrets_store, sprite, storage, store,
               smart_search, task_context, task_memory, translation, updates, upgrade, usage_ledger,
               versioning, watcher)
from .config import db_path
from .personal_agent import followups as pa_followups


def _request_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return request.headers.get("x-shiyuan-token", "").strip()


def _write_api_token(token: str) -> None:
    path = config.api_token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".api-token.{os.getpid()}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    descriptor = os.open(temp, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(token)
    os.replace(temp, path)


def _prepare_api_token(app: FastAPI) -> None:
    if not config.api_auth_enabled():
        app.state.api_token = None
        return
    token = os.environ.get("SHIYUAN_API_TOKEN", "").strip() or secrets.token_urlsafe(32)
    app.state.api_token = token
    _write_api_token(token)


def _remove_api_token(app: FastAPI) -> None:
    token = getattr(app.state, "api_token", None)
    if not token:
        return
    try:
        path = config.api_token_path()
        if path.read_text(encoding="utf-8").strip() == token:
            path.unlink()
    except OSError:
        pass
    app.state.api_token = None


_shutdown_hook = None


def register_shutdown_hook(callback) -> None:
    """由 __main__.py 注册 uvicorn.Server 优雅退出回调。"""
    global _shutdown_hook
    _shutdown_hook = callback


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = db.connect()
    db.init_db(conn)
    try:
        storage.reconcile_internal_records(conn)
    except Exception:
        pass
    if os.name == "nt":
        try:
            secrets_store.migrate_app_settings(conn)
        except Exception:
            pass  # 迁移失败不应阻止核心启动；下次启动会重试
    # 崩溃/重启后自动回收卡死的持久化后台任务
    try:
        job_queue.recover_stale_running(conn, stale_seconds=0)
    except Exception:
        pass
    # 旧库升级后新表是空的：在后台补齐 bigram / 章节 / 实体 / 主题。
    pending_upgrade = upgrade.pending(conn)
    conn.close()
    if any(pending_upgrade[key] for key in ("bigram", "sections", "topics",
                                             "entities", "atoms")):
        maintenance.start("organize", None, db_path())
    _prepare_api_token(app)
    manager = None
    if config.watch_enabled():
        manager = watcher.WatcherManager(db_path())
        manager.start()
    app.state.watcher = manager
    # 来源文件更新检测：启动后立即跑一轮，之后按间隔轮询；不改库内副本。
    origin_monitor = None
    if manager is not None and config.origin_poll_seconds() > 0:
        origin_monitor = origins.OriginMonitor(config.origin_poll_seconds())
        origin_monitor.start()
    app.state.origin_monitor = origin_monitor
    # 首次建库未完成的数据源在重启后自动续跑；已有队列在数据库里，不会重复解析。
    scanner.resume_incomplete_sources()
    # 文档家族在后台重建，不阻塞核心启动。
    families.rebuild_async()
    # 衍生知识（摘要/实体/FAQ）后台消费队列，不阻塞核心启动。
    knowledge.start_worker()
    # 语义向量缓存后台预热，避免第一次检索等建缓存。
    embeddings.warm_cache_async()
    # Personal Agent 主动跟进（Beta 5.4A）：独立后台任务，索引完成信号只用于唤醒；退出后由游标补查。
    followup_service = pa_followups.FollowupService(db_path())
    indexer.set_indexed_hook(followup_service.wake)
    followup_service.start()
    app.state.followups = followup_service
    try:
        yield
    finally:
        followup_service.stop()
        indexer.set_indexed_hook(None)
        knowledge.stop_worker()
        if origin_monitor is not None:
            origin_monitor.stop()
        if manager is not None:
            manager.stop()
        _remove_api_token(app)


app = FastAPI(title="拾源 Knowledge Core", version=__version__, lifespan=lifespan)


_EXTERNAL_GET_PATHS = {
    "/api/health", "/api/sources", "/api/search", "/api/stats",
    "/api/knowledge/pack", "/api/knowledge/page", "/api/intelligence",
}
_EXTERNAL_POST_PATHS: set[str] = set()


@app.middleware("http")
async def require_api_token(request: Request, call_next):
    """本机 API 默认要求访问令牌；外部 Agent 令牌只能读检索、问答与统计。"""
    if request.method == "OPTIONS" or not config.api_auth_enabled():
        return await call_next(request)
    expected = getattr(request.app.state, "api_token", None)
    supplied = _request_token(request)
    if expected and supplied and hmac.compare_digest(supplied, expected):
        return await call_next(request)

    if supplied:
        client = await run_in_threadpool(external.authenticate, supplied)
        if client is not None:
            # 运行时复核项目隐私：令牌创建后改成 local_only 或归档，外部入口立即关闭。
            project_id = client.get("project_id")
            if project_id and await run_in_threadpool(_project_closed_to_external, project_id):
                return JSONResponse(
                    {"detail": "该项目仅允许本地使用，外部接口已关闭"},
                    status_code=403,
                )
            path = request.url.path
            method = request.method.upper()
            allowed = (
                (method == "GET" and path in _EXTERNAL_GET_PATHS)
                or (method == "POST" and path in _EXTERNAL_POST_PATHS)
            )
            if not allowed:
                return JSONResponse(
                    {"detail": "外部 Agent 令牌只允许只读检索、问答与统计"},
                    status_code=403,
                )
            request.state.external_client = client
            return await call_next(request)

    return JSONResponse(
        {"detail": "未授权：缺少或无效的本地访问令牌"},
        status_code=401,
    )


# CORS 必须最后添加，作为最外层中间件，保证 401 响应也带跨域头。
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:1420",
        "http://127.0.0.1:1420",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "tauri://localhost",
    ],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Shiyuan-Token"],
    allow_credentials=False,
)


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


app.include_router(personal_agent.build_router(get_conn))


def _watcher(request: Request):
    return getattr(request.app.state, "watcher", None)


def _bound_project(request: Request) -> str | None:
    """外部令牌绑定的项目；本机令牌返回 None（不限制）。"""
    client = getattr(request.state, "external_client", None)
    return (client or {}).get("project_id")


def _project_closed_to_external(project_id: str) -> bool:
    """项目是否已不允许外部访问（不存在 / 已归档 / local_only）。"""
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT status, privacy_policy FROM projects WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return True
    return row["status"] != "active" or row["privacy_policy"] != "external_allowed"


def _scope_request(request: Request, conn: sqlite3.Connection,
                   project_id: str | None,
                   scope: str | None) -> tuple[str | None, str | None]:
    """外部令牌只能读取绑定项目；不能通过参数切到别的项目或全局。"""
    bound = _bound_project(request)
    if not bound:
        return project_id, scope
    if project_id and project_id != bound:
        raise HTTPException(status_code=403, detail="该令牌只能访问绑定的项目")
    if projects.is_global(conn, bound):
        return bound, "global"
    return bound, scope if scope in {"project", "expanded"} else "expanded"


def _require_project_access(request: Request, project_id: str) -> None:
    bound = _bound_project(request)
    if bound and project_id != bound:
        raise HTTPException(status_code=403, detail="该令牌只能访问绑定的项目")


class SourceCreate(BaseModel):
    root: str = Field(min_length=1)
    label: str | None = None
    excludes: list[str] = Field(default_factory=list)


class ProjectCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    folders: list[str] = Field(default_factory=list)
    retrieval_policy: str = "project_first"
    privacy_policy: str = "external_allowed"


class ProjectUpdatePayload(BaseModel):
    name: str | None = None
    description: str | None = None
    status: str | None = None
    retrieval_policy: str | None = None
    privacy_policy: str | None = None


class ProjectSourcePayload(BaseModel):
    source_id: str | None = None
    root: str | None = None
    relation_type: str = "primary"
    path_prefix: str = ""


class ProjectAssetsPayload(BaseModel):
    asset_ids: list[str] = Field(default_factory=list)
    paths: list[str] = Field(default_factory=list)
    membership_type: str = "linked"
    priority: int = 0


class AnswerSettingsPayload(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    clear_key: bool = False
    allow_cloud: bool | None = None
    top_k: int | None = Field(default=None, ge=1, le=12)
    fast_enabled: bool | None = None
    fast_provider: str | None = None
    fast_base_url: str | None = None
    fast_model: str | None = None
    fast_api_key: str | None = None
    clear_fast_key: bool = False
    local_fallback_enabled: bool | None = None
    local_fallback_base_url: str | None = None
    local_fallback_model: str | None = None
    allow_lan_local: bool | None = None


class QuerySettingsPayload(BaseModel):
    custom: list[list[str]] | None = None


class OcrSettingsPayload(BaseModel):
    policy: str | None = None


class IngestSettingsPayload(BaseModel):
    profile: str | None = None
    paused: bool | None = None
    auto_parse: bool | None = None


class InventoryPoliciesPayload(BaseModel):
    source_id: str | None = None
    policies: dict[str, str]


class InventorySelectPayload(BaseModel):
    source_id: str = Field(min_length=1)
    location_ids: list[str] = Field(min_length=1)
    selected: bool = True


class VersionActionPayload(BaseModel):
    action: str = Field(pattern="^(current|independent|later)$")


class DuplicateDecisionPayload(BaseModel):
    signature: str = Field(min_length=1)
    decision: str = Field(pattern="^(keep_all|keep_one)$")
    keep_asset_id: str | None = None
    source_id: str | None = None


class OriginActionPayload(BaseModel):
    fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    action: str = Field(pattern="^(adopt|keep_both|dismiss)$")


class SpriteCollectPayload(BaseModel):
    paths: list[str] = Field(min_length=1)


class StorageLocationPayload(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class LibraryNamePayload(BaseModel):
    name: str = Field(min_length=1, max_length=30)


class LibraryFilesPayload(BaseModel):
    paths: list[str] = Field(min_length=1)


class LibraryImportPayload(BaseModel):
    location_ids: list[str] = Field(min_length=1)


class SpriteWindowPayload(BaseModel):
    x: int | None = None
    y: int | None = None
    visible: bool | None = None
    # 小精灵形象：hamster（默认）/ cat / dog；非法值由后端忽略。
    appearance: str | None = Field(default=None, max_length=16)


class ExternalClientPayload(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    preset: str
    transport: str = "mcp"
    project_id: str | None = None


class RedactionSettingsPayload(BaseModel):
    placeholder_style: str | None = None
    name_mode: str | None = None
    detectors: dict[str, bool] | None = None


class RedactionTermPayload(BaseModel):
    term: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=8)
    case_sensitive: bool = False


class RedactionTermsPayload(BaseModel):
    items: list[RedactionTermPayload] = Field(min_length=1, max_length=500)


class RedactionTermUpdatePayload(BaseModel):
    term: str | None = Field(default=None, min_length=1, max_length=100)
    label: str | None = Field(default=None, min_length=1, max_length=8)
    case_sensitive: bool | None = None
    enabled: bool | None = None


class RedactPayload(BaseModel):
    text: str | None = Field(default=None, max_length=2_000_000)
    location_id: str | None = None
    title: str | None = Field(default=None, max_length=120)


class RedactionRestorePayload(BaseModel):
    session_id: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=2_000_000)


class TranslationSettingsPayload(BaseModel):
    backend: str | None = None
    direction: str | None = None


class TranslatePayload(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    direction: str | None = None
    backend: str | None = None


class FacsimilePayload(BaseModel):
    location_id: str = Field(min_length=1)


class TranslateModelPayload(BaseModel):
    pair: str = Field(pattern="^(zh-en|en-zh)$")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": __version__, "db": "postgresql"}


@app.get("/api/sources")
def list_sources(request: Request,
                 conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    bound = _bound_project(request)
    allowed_sources = None
    if bound and not projects.is_global(conn, bound):
        allowed_sources = set(projects.source_ids(conn, bound))
    items = []
    for row in store.list_sources(conn):
        if allowed_sources is not None and row["source_id"] not in allowed_sources:
            continue
        items.append({
            "source_id": row["source_id"],
            # 外部令牌不暴露本机绝对路径，只给标签与统计。
            "root_uri": None if bound else row["root_uri"],
            "label": row["label"],
            "state": row["state"],
            "health": row["health"],
            "last_scan_at": row["last_scan_at"],
            "l0_completed_at": row["l0_completed_at"],
            "l1_completed_at": row["l1_completed_at"],
            "l2_completed_at": row["l2_completed_at"],
            "full_coverage_at": row["full_coverage_at"],
            "excludes": row["excludes"],
            "selection_mode": bool(row["selection_mode"]),
            "kind": row["kind"],
            "stats": store.source_stats(conn, row["source_id"]),
            "parse": indexer.parse_progress(conn, row["source_id"]),
            "scanning": scanner.is_running(row["source_id"]),
        })
    return {"items": items}


@app.post("/api/sources", status_code=201)
def create_source(payload: SourceCreate, request: Request,
                  selection_mode: bool = Query(False),
                  conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        plan = store.plan_source_add(conn, payload.root)
        busy = [item for item in plan["merged"] if scanner.is_running(item["source_id"])]
        if busy:
            raise HTTPException(status_code=409,
                                detail="目录内的数据源正在扫描，请稍后再添加上级目录")
        result = store.add_source_merged(conn, payload.root, payload.label,
                                         payload.excludes,
                                         selection_mode=selection_mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    row = result["source"]
    manager = _watcher(request)
    if manager is not None:
        for item in result["merged"]:
            manager.unschedule(item["source_id"])
        manager.schedule(row["source_id"], row["root_uri"])
    return {
        "source_id": row["source_id"],
        "root_uri": row["root_uri"],
        "label": row["label"],
        "created": result["created"],
        "covered_by": result["covered_by"],
        "merged": result["merged"],
    }


@app.post("/api/sources/{source_id}/state")
def change_state(source_id: str, request: Request, state: str = Query(pattern="^(active|paused)$"),
                 conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    row = store.set_source_state(conn, source_id, state)
    if row is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    manager = _watcher(request)
    if manager is not None:
        if state == "active":
            manager.schedule(source_id, row["root_uri"])
        else:
            manager.unschedule(source_id)
    return {"source_id": source_id, "state": row["state"]}


@app.delete("/api/sources/{source_id}")
def delete_source(source_id: str, request: Request,
                  conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if scanner.is_running(source_id):
        raise HTTPException(status_code=409, detail="该数据源正在扫描，请稍后再撤销")
    manager = _watcher(request)
    if manager is not None:
        manager.unschedule(source_id)
    try:
        cleared = store.remove_source(conn, source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="数据源不存在") from exc
    return {"source_id": source_id, **cleared}


@app.post("/api/sources/{source_id}/scan", status_code=202)
def start_scan(source_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    if not scanner.scan_in_background(source_id, force_parse=True):
        raise HTTPException(status_code=409, detail="该数据源正在扫描")
    return {"source_id": source_id, "state": "running"}


def _run_ocr(source_id: str) -> None:
    try:
        indexer.index_ocr_in_new_connection(source_id)
    finally:
        scanner.release_scan(source_id)


@app.post("/api/sources/{source_id}/ocr", status_code=202)
def start_ocr(source_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """按固定策略做深度解析：使用随包的 PP-OCRv6（RapidOCR）。"""
    if store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    plan = ocr.plan_engines(conn)
    if not plan["rapidocr"]:
        raise HTTPException(status_code=400, detail="没有可用的 OCR 引擎")
    if not scanner.request_scan(source_id):
        raise HTTPException(status_code=409, detail="该数据源正在同步，请稍后再试")
    threading.Thread(target=_run_ocr, args=(source_id,), name=f"ocr-{source_id}",
                     daemon=True).start()
    info = ocr.engine_info(plan["policy"])
    return {"source_id": source_id, "state": "running",
            "pending": indexer.ocr_pending_count(conn, source_id),
            "engine": plan["policy"], "languages": info["languages"]}


@app.get("/api/search")
def run_search(request: Request, q: str = Query(default="", max_length=2000),
               limit: int = 50, offset: int = 0,
               source_id: str | None = None, ext: str | None = None,
               project_id: str | None = None, scope: str | None = None,
               mtime_days: int | None = None,
               conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    project_id, scope = _scope_request(request, conn, project_id, scope)
    requested = projects.scope_for(conn, project_id, scope)
    allowed, excluded = projects.asset_filter(conn, project_id, requested)
    priority = (projects.asset_filter(conn, project_id, "project")[0]
                if project_id else None)
    mtime_after_ns = (
        time.time_ns() - max(1, min(mtime_days, 3650)) * 86_400_000_000_000
        if mtime_days else None
    )
    result = search.search(
        conn, q, limit=limit, offset=offset, source_id=source_id, ext=ext,
        allowed_assets=allowed, excluded_assets=excluded,
        priority_assets=priority, mtime_after_ns=mtime_after_ns)
    result["scope"] = {"requested": requested, "used": requested,
                       "expanded": False, "project_id": project_id}
    return result


@app.post("/api/cognitive/context")
def get_task_context(payload: task_context.TaskRequest, conn=Depends(get_conn)) -> dict:
    # Desktop token only. External clients use the scoped read-only MCP tool.
    try:
        return task_context.build(conn, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/smart-search")
def list_search_sessions(conn=Depends(get_conn)):
    return smart_search.sessions(conn)


@app.post("/api/smart-search")
def smart_search_turn(payload: smart_search.Turn, conn=Depends(get_conn)):
    return _task_call(smart_search.run, conn, payload)


@app.get("/api/smart-search/{session_id}")
def resume_search(session_id: str, conn=Depends(get_conn)):
    return _task_call(smart_search.resume, conn, session_id)


@app.delete("/api/smart-search/{session_id}")
def remove_search(session_id: str, revision: int = Query(ge=1), conn=Depends(get_conn)):
    return _task_call(smart_search.delete, conn, session_id, revision)


def _task_call(operation, *args):
    try:
        return operation(*args)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="记录不存在或已删除") from exc
    except (task_memory.Changed, smart_search.Conflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/cognitive/tasks")
def saved_tasks(source_id: str | None = Query(None, min_length=1), conn=Depends(get_conn)):
    return task_memory.list_saved(conn, source_id)


@app.post("/api/cognitive/tasks", status_code=201)
def save_task(payload: task_memory.SaveRequest, conn=Depends(get_conn)):
    return _task_call(task_memory.save, conn, payload)


@app.get("/api/cognitive/tasks/{task_id}")
def resume_task(task_id: str, conn=Depends(get_conn)):
    return _task_call(task_memory.resume, conn, task_id)


@app.put("/api/cognitive/tasks/{task_id}")
def update_task(task_id: str, payload: task_memory.UpdateRequest, conn=Depends(get_conn)):
    return _task_call(task_memory.save, conn, payload, task_id)


@app.delete("/api/cognitive/tasks/{task_id}")
def delete_task(task_id: str, revision: int = Query(ge=1), conn=Depends(get_conn)):
    return _task_call(task_memory.delete, conn, task_id, revision)


@app.post("/api/cognitive/tasks/{task_id}/decisions", status_code=201)
def record_task_decision(task_id: str, payload: task_memory.DecisionRequest, conn=Depends(get_conn)):
    return _task_call(task_memory.append_decision, conn, task_id, payload)


class AgentTurn(BaseModel):
    question: str = ""
    answer: str = ""


class AgentQueryPayload(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    source_id: str | None = None
    ext: str | None = None
    mtime_days: int | None = None
    project_id: str | None = None
    scope: str | None = None
    redact_cloud: bool | None = None
    history: list[AgentTurn] = Field(default_factory=list, max_length=3)


@app.post("/api/agent/query")
def agent_query(payload: AgentQueryPayload) -> StreamingResponse:
    """代理式检索：SSE 推送执行步骤与最终回答；只允许本机令牌调用。"""
    history = [{"question": turn.question, "answer": turn.answer}
               for turn in payload.history]

    def events():
        connection = db.connect()
        try:
            for event in agent.run(
                connection, payload.question,
                source_id=payload.source_id, ext=payload.ext,
                mtime_days=payload.mtime_days,
                project_id=payload.project_id,
                scope=payload.scope,
                redact_cloud=payload.redact_cloud,
                history=history,
            ):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        finally:
            connection.close()

    return StreamingResponse(
        events(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/intelligence")
def intelligence_view(request: Request,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """三模式与任务级 Provider 能力；不发起网络请求。"""
    return intelligence.status(conn)


@app.get("/api/knowledge/page")
def knowledge_page_view(request: Request, project_id: str | None = None,
                        max_facts: int = 40,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """模板化知识页：确定性派生视图，每个条目可回到原子知识与原文证据。"""
    project_id, _ = _scope_request(request, conn, project_id, None)
    return knowledge_pack.compile_page(conn, project_id=project_id,
                                       max_facts=max_facts)


@app.get("/api/knowledge/pack")
def knowledge_pack_view(request: Request, q: str = "", limit: int = 8,
                        max_chars: int = 6000, level: int = 1,
                        project_id: str | None = None,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """统一知识包：结构化事实 + 原文陈述 + 证据，Standalone 模式可用。"""
    project_id, _ = _scope_request(request, conn, project_id, None)
    return knowledge_pack.build(conn, q, project_id=project_id, limit=limit,
                                max_chars=max_chars, level=level)


class CandidateReviewPayload(BaseModel):
    candidate_ids: list[str] = Field(default_factory=list, max_length=500)
    action: str = Field(pattern="^(approve|reject|expire)$")
    reason: str | None = None
    limit: int = 200


@app.get("/api/knowledge/candidates")
def list_candidates(status: str = "needs_review", knowledge_type: str | None = None,
                    source: str | None = None, tier: str | None = None,
                    limit: int = 50, offset: int = 0,
                    conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """候选审核队列：按状态/类型/来源/等级筛选，按优先级排序。"""
    return knowledge_governance.queue(
        conn, status=status, knowledge_type=knowledge_type, source=source,
        tier=tier, limit=limit, offset=offset)


@app.get("/api/knowledge/candidates/backlog")
def candidate_backlog(overdue_days: int = 14, stale_days: int = 30,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """候选积压统计；过期只标记，不删除未处理候选。"""
    return knowledge_governance.backlog(
        conn, overdue_days=max(0, overdue_days), stale_days=max(0, stale_days))


@app.post("/api/knowledge/candidates/review")
def review_candidates(payload: CandidateReviewPayload,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """批量审核：approve 只作用于 A/B 级，C 级必须逐条处理。"""
    result = knowledge_governance.bulk_review(
        conn, payload.candidate_ids, payload.action, actor="user",
        reason=payload.reason, limit=payload.limit)
    conn.commit()
    return result


@app.get("/api/freshness")
def run_freshness(request: Request, project_id: str | None = None,
                  conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """source 级索引新鲜度：文件改动、任务积压与失败。"""
    project_id, _ = _scope_request(request, conn, project_id, None)
    return search.index_freshness(conn, project_id=project_id)


@app.get("/api/stats")
def run_stats(request: Request,
              conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return projects.stats_view(conn, _bound_project(request))


@app.get("/api/inventory/dry-run")
def inventory_dry_run(source_id: str | None = None, sample_limit: int = 5,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """盘点分类 dry-run：只读现有资产，不写分类或策略。"""
    if source_id and store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    return inventory.dry_run(conn, source_id=source_id,
                             sample_limit=max(1, min(sample_limit, 20)))


@app.get("/api/inventory/file-types")
def inventory_file_types(source_id: str | None = None, sample_limit: int = 2,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """按扩展名聚合，供 File types 选择界面使用。"""
    if source_id and store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    return inventory.file_types(conn, source_id=source_id,
                               sample_limit=max(1, min(sample_limit, 10)))


@app.get("/api/inventory/policies")
def get_inventory_policies(source_id: str | None = None,
                           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if source_id and store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    return {
        "source_id": source_id,
        "policies": inventory.load_policies(conn, source_id),
        "confirmed": inventory.is_confirmed(conn, source_id) if source_id else False,
    }


@app.put("/api/inventory/policies")
def put_inventory_policies(payload: InventoryPoliciesPayload,
                           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if payload.source_id and store.get_source(conn, payload.source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    try:
        normalized = inventory.save_policies(
            conn, payload.policies, source_id=payload.source_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    started = False
    if payload.source_id:
        started = scanner.scan_in_background(payload.source_id, force_parse=True)
    return {
        "source_id": payload.source_id,
        "policies": normalized,
        "confirmed": True,
        "started": started,
    }


# ---------------------------------------------------------------- 项目知识空间

@app.get("/api/projects")
def list_projects(include_archived: bool = False, external_only: bool = False,
                  conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    items = projects.list_projects(
        conn, include_archived=include_archived, external_only=external_only)
    return {"items": items, "total": len(items)}


@app.post("/api/projects", status_code=201)
def create_project(payload: ProjectCreatePayload, request: Request,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        project = projects.create_project(
            conn, payload.name, description=payload.description,
            retrieval_policy=payload.retrieval_policy,
            privacy_policy=payload.privacy_policy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    project_id = project["project_id"]
    linked: list[dict] = []
    for folder in payload.folders:
        try:
            result = projects.add_source_path(conn, project_id, folder)
        except ValueError as exc:
            linked.append({"root": folder, "error": str(exc)})
            continue
        linked.append(result)
        # 复用已授权数据源时不需要重新扫描：现有索引与项目关系直接可用。
        if result.get("created"):
            scanner.scan_in_background(result["source_id"])
        manager = _watcher(request)
        if manager is not None:
            manager.schedule(result["source_id"], result["source"]["root_uri"])
    return {"project": projects.get_project(conn, project_id), "sources": linked}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str,
                conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    project = projects.get_project(conn, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


@app.patch("/api/projects/{project_id}")
def update_project(project_id: str, payload: ProjectUpdatePayload,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        project = projects.update_project(
            conn, project_id, name=payload.name, description=payload.description,
            status=payload.status, retrieval_policy=payload.retrieval_policy,
            privacy_policy=payload.privacy_policy)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"project": project}


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: str,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return projects.delete_project(conn, project_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/projects/{project_id}/sources", status_code=201)
def add_project_source(project_id: str, payload: ProjectSourcePayload,
                       request: Request,
                       conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        if payload.root:
            result = projects.add_source_path(
                conn, project_id, payload.root, payload.relation_type)
        elif payload.source_id:
            result = projects.add_source(
                conn, project_id, payload.source_id, payload.relation_type,
                payload.path_prefix)
        else:
            raise HTTPException(status_code=400, detail="需要提供 root 或 source_id")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result.get("created"):
        scanner.scan_in_background(result["source_id"])
    manager = _watcher(request)
    if manager is not None:
        source = store.get_source(conn, result["source_id"])
        if source is not None:
            manager.schedule(source["source_id"], source["root_uri"])
    return result


@app.delete("/api/projects/{project_id}/sources/{source_id}")
def remove_project_source(project_id: str, source_id: str,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return projects.remove_source(conn, project_id, source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc


@app.get("/api/projects/{project_id}/assets")
def list_project_assets(project_id: str, membership: str | None = None,
                        q: str | None = None, limit: int = 100, offset: int = 0,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if projects.get_project(conn, project_id) is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return projects.list_assets(
        conn, project_id, membership=membership, query=q,
        limit=limit, offset=offset)


@app.post("/api/projects/{project_id}/assets")
def add_project_assets(project_id: str, payload: ProjectAssetsPayload,
                       conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        if payload.paths and not payload.asset_ids:
            return projects.add_assets_by_paths(
                conn, project_id, payload.paths, payload.membership_type,
                payload.priority)
        return projects.set_membership(
            conn, project_id, payload.asset_ids, payload.membership_type,
            payload.priority)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/projects/{project_id}/assets/{asset_id}")
def remove_project_asset(project_id: str, asset_id: str,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return projects.remove_asset(conn, project_id, asset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc


@app.get("/api/projects/{project_id}/knowledge")
def project_knowledge(project_id: str, limit: int = 20,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return projects.project_knowledge(
            conn, project_id, limit=max(1, min(limit, 100)))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc


@app.get("/api/assets")
def list_assets(project_id: str | None = None, unassigned: bool = False,
                q: str | None = None, limit: int = 100, offset: int = 0,
                conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if project_id:
        if projects.get_project(conn, project_id) is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        return projects.list_assets(conn, project_id, query=q,
                                    limit=limit, offset=offset)
    return projects.list_global_assets(
        conn, unassigned=unassigned, query=q, limit=limit, offset=offset)


@app.get("/api/external/clients")
def list_external_clients(project_id: str | None = None,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return {"items": external.list_clients(conn, project_id=project_id)}


@app.post("/api/external/clients", status_code=201)
def create_external_client(payload: ExternalClientPayload,
                           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        client = external.create_client(
            conn, preset=payload.preset, transport=payload.transport,
            name=payload.name, project_id=payload.project_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"client": client}


@app.delete("/api/external/clients/{client_id}")
def delete_external_client(client_id: str,
                           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return external.delete_client(conn, client_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="外部连接不存在") from exc


@app.get("/api/external/clients/{client_id}/config")
def get_external_client_config(client_id: str,
                               conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return external.client_config(conn, client_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="外部连接不存在") from exc


@app.post("/api/external/clients/{client_id}/test")
def test_external_client(client_id: str,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return external.test_client(conn, client_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="外部连接不存在") from exc


@app.get("/api/settings/answer")
def get_answer_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return model_settings.public_settings(conn)


@app.put("/api/settings/answer")
def put_answer_settings(payload: AnswerSettingsPayload,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return model_settings.update_settings(conn, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/settings/embedding")
def get_embedding_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return embeddings.public_settings(conn)


@app.put("/api/settings/embedding")
def put_embedding_settings(payload: AnswerSettingsPayload,
                           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return embeddings.update_settings(conn, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/settings/query")
def get_query_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return query.public_settings(conn)


@app.put("/api/settings/query")
def put_query_settings(payload: QuerySettingsPayload,
                       conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return query.update_settings(conn, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/settings/ocr")
def get_ocr_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return ocr.public_settings(conn)


@app.put("/api/settings/ocr")
def put_ocr_settings(payload: OcrSettingsPayload,
                     conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return ocr.update_settings(conn, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/settings/ingest")
def get_ingest_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return ingest.public_settings(conn)


@app.put("/api/settings/ingest")
def put_ingest_settings(payload: IngestSettingsPayload,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        result = ingest.update(
            conn, profile=payload.profile, paused=payload.paused,
            auto_parse=payload.auto_parse,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result.get("paused") is False:
        scanner.resume_incomplete_sources()
    return ingest.public_settings(conn)


@app.get("/api/settings/storage")
def get_storage_settings() -> dict:
    """数据目录：数据库、收件箱、知识库副本与令牌都存放在这里。"""
    return storage.info()


@app.put("/api/settings/storage")
def put_storage_settings(payload: StorageLocationPayload) -> dict:
    try:
        return storage.migrate(payload.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/settings/redaction")
def get_redaction_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return redaction.public_settings(conn)


@app.put("/api/settings/redaction")
def put_redaction_settings(payload: RedactionSettingsPayload,
                           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return redaction.update_settings(conn, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/redaction/terms")
def list_redaction_terms(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return redaction.list_terms(conn)


@app.post("/api/redaction/terms", status_code=201)
def add_redaction_terms(payload: RedactionTermsPayload,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return redaction.add_terms(conn, [item.model_dump() for item in payload.items])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/redaction/terms/{term_id}")
def update_redaction_term(term_id: str, payload: RedactionTermUpdatePayload,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return redaction.update_term(conn, term_id, payload.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/redaction/terms/{term_id}")
def delete_redaction_term(term_id: str,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return redaction.delete_term(conn, term_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc


@app.post("/api/redaction/redact")
def redact_document(payload: RedactPayload,
                    conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return redaction.redact(conn, text=payload.text, location_id=payload.location_id,
                                title=payload.title)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/redaction/restore")
def restore_redaction(payload: RedactionRestorePayload,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return redaction.restore(conn, payload.session_id, payload.text)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/redaction/sessions")
def list_redaction_sessions(limit: int = 50,
                            conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return redaction.list_sessions(conn, limit=limit)


@app.delete("/api/redaction/sessions/{session_id}")
def delete_redaction_session(session_id: str,
                             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return redaction.delete_session(conn, session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc


@app.get("/api/settings/translation")
def get_translation_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return translation.public_settings(conn)


@app.put("/api/settings/translation")
def put_translation_settings(payload: TranslationSettingsPayload,
                             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return translation.update_settings(conn, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/translate/engine")
def translate_engine() -> dict:
    return translation.engine_status()


@app.get("/api/translate/models")
def translate_models() -> dict:
    return translation.models_status()


@app.post("/api/translate/models/download")
def download_translate_model(payload: TranslateModelPayload) -> dict:
    try:
        return translation.start_download(payload.pair)
    except translation.ModelMissing as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/translate/models/{pair}")
def delete_translate_model(pair: str) -> dict:
    try:
        return translation.delete_model(pair)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/translate")
def translate_text(payload: TranslatePayload,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return translation.translate(conn, payload.text, direction=payload.direction,
                                     backend=payload.backend)
    except translation.ModelMissing as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except knowledge.KnowledgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/updates/overview")
def updates_overview(request: Request,
                     conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    manager = getattr(request.app.state, "watcher", None)
    return updates.overview(
        conn, watcher_running=manager is not None,
        watch_enabled=config.watch_enabled(),
    )


@app.post("/api/updates/check")
def updates_check(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """手动触发一次全量检查；即使关闭自动解析，也立即执行一轮。"""
    started = [
        row["source_id"] for row in store.list_sources(conn)
        if row["state"] == "active"
        and scanner.scan_in_background(row["source_id"], force_parse=True)
    ]
    return {"started": started}


@app.post("/api/families/rebuild")
def rebuild_document_families() -> dict:
    started = families.rebuild_async()
    return {"state": "running" if started else "already_running"}


@app.get("/api/families")
def list_document_families(limit: int = 50,
                           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    limit = max(1, min(limit, 200))
    rows = conn.execute(
        "SELECT f.family_id, f.title, f.confidence,"
        " COUNT(m.asset_id) AS size"
        " FROM document_families f"
        " JOIN document_family_members m ON m.family_id = f.family_id"
        " GROUP BY f.family_id ORDER BY size DESC, f.title LIMIT ?",
        (limit,),
    ).fetchall()
    items = []
    for row in rows:
        members = conn.execute(
            "SELECT m.asset_id, m.version_label, m.similarity, l.path"
            " FROM document_family_members m"
            " LEFT JOIN asset_locations l ON l.asset_id = m.asset_id AND l.location_id = ("
            "  SELECT l2.location_id FROM asset_locations l2"
            "  WHERE l2.asset_id = m.asset_id AND l2.availability = 'AVAILABLE'"
            "  ORDER BY l2.path LIMIT 1)"
            " WHERE m.family_id = ? ORDER BY l.path",
            (row["family_id"],),
        ).fetchall()
        items.append({
            "family_id": row["family_id"],
            "title": row["title"],
            "confidence": row["confidence"],
            "size": row["size"],
            "members": [dict(member) for member in members],
        })
    return {"items": items}


@app.get("/api/families/{family_id}")
def get_document_family(family_id: str, limit: int = 200,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    row = conn.execute(
        "SELECT family_id, title, confidence, rules_version, created_at, updated_at"
        " FROM document_families WHERE family_id = ?",
        (family_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="文档家族不存在")
    return {
        "family": dict(row),
        "members": families.family_members(conn, family_id),
        "content_groups": families.content_groups(
            conn, family_id, max(1, min(limit, 1000))
        ),
    }


@app.get("/api/families/{family_id}/members")
def get_document_family_versions(family_id: str,
                                 conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """只返回家族成员，供引用里的“N 个关联版本”展开查看。"""
    row = conn.execute(
        "SELECT family_id, title, confidence FROM document_families WHERE family_id = ?",
        (family_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="文档家族不存在")
    return {
        "family_id": row["family_id"],
        "title": row["title"],
        "confidence": row["confidence"],
        "members": families.family_members(conn, family_id),
    }


@app.get("/api/families/by-asset/{asset_id}/members")
def get_document_family_versions_by_asset(asset_id: str,
                                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """按文件解析当前家族，兼容家族重建后旧引用里的 family_id 失效。"""
    row = conn.execute(
        "SELECT f.family_id, f.title, f.confidence"
        " FROM document_family_members m"
        " JOIN document_families f ON f.family_id = m.family_id"
        " WHERE m.asset_id = ?",
        (asset_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="该文件目前不属于任何文档家族")
    return {
        "family_id": row["family_id"],
        "title": row["title"],
        "confidence": row["confidence"],
        "members": families.family_members(conn, row["family_id"]),
    }


@app.get("/api/families/{family_id}/diff")
def diff_document_family(family_id: str,
                         left_asset_id: str = Query(min_length=1),
                         right_asset_id: str = Query(min_length=1),
                         limit: int = 200,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """对比家族内两个版本：共享、新增、删除、近似修改；不判断版本优劣。"""
    try:
        return families.diff_versions(
            conn, family_id, left_asset_id, right_asset_id, limit,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/inventory/files")
def inventory_files(source_id: str, q: str | None = None, ext: str | None = None,
                    subdir: str | None = None, selected: str | None = None,
                    limit: int = 200, offset: int = 0,
                    conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """逐文件盘点：已发现 / 已选 / 已入库，供勾选界面使用。"""
    if store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    flag = None if selected in (None, "", "all") else selected in {"1", "true", "yes"}
    return inventory.files(
        conn, source_id, query=q, ext=ext, subdir=subdir, selected=flag,
        limit=max(1, min(limit, 1000)), offset=max(0, offset),
    )


@app.get("/api/inventory/files/facets")
def inventory_file_facets(source_id: str,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    return inventory.file_facets(conn, source_id)


@app.post("/api/inventory/select")
def inventory_select(payload: InventorySelectPayload,
                     conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """批量勾选入库；选择写入数据库，重启、重扫和监听后仍然有效。"""
    if store.get_source(conn, payload.source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    valid = {
        row["location_id"] for row in conn.execute(
            "SELECT location_id FROM asset_locations WHERE source_id = ?",
            (payload.source_id,))
    }
    location_ids = [item for item in payload.location_ids if item in valid]
    if not location_ids:
        raise HTTPException(status_code=400, detail="没有可更新的文件")
    source = store.get_source(conn, payload.source_id)
    result = store.set_locations_selected(conn, location_ids, payload.selected)
    # 收件箱加入默认知识库：留下入库记录，成功/失败按解析结果判定。
    if payload.selected and source is not None and source["kind"] == "inbox":
        for location_id in location_ids:
            ingest_records.record(conn, location_id, payload.source_id,
                                  libraries.DEFAULT_NAME)
    conn.commit()
    started = False
    if payload.selected and result["changed"]:
        started = scanner.scan_in_background(payload.source_id, force_parse=True)
    return {**result, "source_id": payload.source_id,
            "selected": payload.selected, "started": started}


@app.get("/api/versions/candidates")
def list_version_candidates(state: str | None = None, limit: int = 100,
                            source_id: str | None = None,
                            conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    states = None
    if state and state != "active":
        states = tuple(part for part in state.split(",") if part)
    return versioning.list_candidates(conn, states=states,
                                      limit=max(1, min(limit, 500)),
                                      source_id=source_id,
                                      kinds=("overwrite", "similar"))


@app.get("/api/versions/candidates/{candidate_id}")
def get_version_candidate(candidate_id: str,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return versioning.candidate_detail(conn, candidate_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc


@app.post("/api/versions/candidates/{candidate_id}/action")
def version_candidate_action(candidate_id: str, payload: VersionActionPayload,
                             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        result = versioning.act(conn, candidate_id, payload.action)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@app.get("/api/assets/{asset_id}/versions")
def asset_version_history(asset_id: str,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return versioning.history(conn, asset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc


@app.get("/api/duplicates")
def list_duplicate_files(limit: int = Query(50, ge=1, le=200),
                         offset: int = Query(0, ge=0),
                         source_id: str | None = None,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """用户放入的资料里，内容高度相似的文件分组（可按知识库过滤）。"""
    return duplicates.list_groups(conn, limit, offset, source_id)


@app.post("/api/duplicates/decide")
def decide_duplicate_files(payload: DuplicateDecisionPayload,
                           conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return duplicates.decide(conn, payload.signature, payload.decision,
                                 payload.keep_asset_id, payload.source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/document/version-text")
def document_version_text(version_id: str = Query(min_length=1),
                          max_chars: int = 200_000,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return {"version_id": version_id,
            "text": versioning.version_text(
                conn, version_id, max(1000, min(max_chars, 1_000_000)))}


@app.post("/api/sprite/collect")
def sprite_collect(payload: SpriteCollectPayload,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return sprite.collect(conn, payload.paths)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/sprite/paste")
def sprite_paste(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """把剪贴板里的文本、图片或文件收进收件箱。"""
    try:
        return sprite.paste(conn)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/activity")
def activity(recent: list[str] = Query(default=[]),
             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return libraries.activity(conn, recent)


@app.post("/api/inbox/discard")
def discard_pending(payload: LibraryImportPayload,
                    conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        inbox = sprite.ensure_inbox(conn)
        return libraries.remove_files(conn, inbox["source_id"], payload.location_ids,
                                      pending_only=True)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/inbox/thumbnail")
def thumbnail(location_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    import io
    from PIL import Image, ImageOps

    row = conn.execute(
        "SELECT l.path FROM asset_locations l JOIN sources s USING (source_id)"
        " WHERE l.location_id = ? AND s.kind = 'inbox' AND l.selected = 0"
        " AND l.availability = 'AVAILABLE'", (location_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="待处理图片不存在")
    try:
        with Image.open(row["path"]) as image:
            image.thumbnail((320, 220))
            buffer = io.BytesIO()
            ImageOps.exif_transpose(image).convert("RGBA").save(buffer, "PNG")
        return Response(buffer.getvalue(), media_type="image/png",
                        headers={"Cache-Control": "no-store"})
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=422, detail="无法生成缩略图") from exc


@app.get("/api/inbox/ingest-records")
def inbox_ingest_records(limit: int = 50,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """收件箱「入库记录」：成功/失败以解析结果为准。"""
    return ingest_records.list_recent(conn, limit=limit)


@app.get("/api/sprite/window")
def sprite_window(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """小精灵窗口位置与可见性；主窗口与悬浮窗共享同一份设置。"""
    return sprite.window_state(conn)


@app.put("/api/sprite/window")
def save_sprite_window(payload: SpriteWindowPayload,
                       conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return sprite.save_window_state(
        conn, x=payload.x, y=payload.y, visible=payload.visible,
        appearance=payload.appearance)


@app.get("/api/sprite/recent")
def sprite_recent(limit: int = 20,
                  conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return sprite.recent(conn, limit=limit)


@app.get("/api/libraries")
def list_libraries(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """知识库列表：默认知识库、用户新建的知识库与历史资料（只读）。"""
    return libraries.list_libraries(conn)


@app.post("/api/libraries", status_code=201)
def create_library(payload: LibraryNamePayload,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return libraries.create_library(conn, payload.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/libraries/{library_id}")
def rename_library(library_id: str, payload: LibraryNamePayload,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return libraries.rename_library(conn, library_id, payload.name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/libraries/{library_id}")
def delete_library(library_id: str, request: Request,
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        result = libraries.delete_library(conn, library_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    manager = _watcher(request)
    if manager is not None:
        manager.unschedule(library_id)
    return result


@app.post("/api/libraries/{library_id}/files")
def add_library_files(library_id: str, payload: LibraryFilesPayload,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """把选中文件复制保存到该知识库，并立即开始深度解析。"""
    try:
        return libraries.add_files(conn, library_id, payload.paths)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/libraries/{library_id}/import")
def import_library_locations(library_id: str, payload: LibraryImportPayload,
                             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """把收件箱里已收集的文件移入指定知识库（默认知识库则原地勾选）。"""
    try:
        return libraries.import_locations(conn, library_id, payload.location_ids)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/libraries/{library_id}/files/remove")
def remove_library_files(library_id: str, payload: LibraryImportPayload,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """把文件从知识库彻底移除：删除索引记录与拾源保存的副本，不退回收件箱。"""
    try:
        return libraries.remove_files(conn, library_id, payload.location_ids)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/libraries/{library_id}/updates")
def list_library_updates(library_id: str, limit: int = 100,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """该知识库里来源文件已变化的待处理更新。"""
    try:
        libraries.get_library(conn, library_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    return origins.list_updates(conn, library_id, limit=max(1, min(limit, 300)))


@app.get("/api/libraries/{library_id}/updates/{candidate_id}")
def library_update_detail(library_id: str, candidate_id: str, diff: int = 0,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        libraries.get_library(conn, library_id)
        return origins.update_detail(conn, library_id, candidate_id, diff=bool(diff))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc


@app.post("/api/libraries/{library_id}/updates/check")
def check_library_updates(library_id: str,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """立即检查该库的来源文件（与后台轮询共用同一套逻辑）。"""
    try:
        libraries.get_library(conn, library_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    return origins.check_library(conn, library_id)


@app.post("/api/libraries/{library_id}/updates/{candidate_id}/action")
def library_update_action(library_id: str, candidate_id: str,
                          payload: OriginActionPayload,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """处理来源更新：adopt 使用新版本 / keep_both 两份都保留 / dismiss 保持旧版。"""
    try:
        libraries.get_library(conn, library_id)
        if payload.action != "dismiss" and not payload.fingerprint:
            raise HTTPException(status_code=409, detail="请先重新查看文件差异再确认。")
        if payload.action == "adopt":
            return origins.adopt(conn, library_id, candidate_id, fingerprint=payload.fingerprint)
        if payload.action == "keep_both":
            return origins.keep_both(conn, library_id, candidate_id, fingerprint=payload.fingerprint)
        return origins.dismiss(conn, library_id, candidate_id, fingerprint=payload.fingerprint)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except (origins.BusyError, origins.SourceChanged) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/events")
def list_events(limit: int = 20, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    rows = conn.execute(
        "SELECT event_id, type, source_id, detail, outcome, timestamp FROM maintenance_events"
        " ORDER BY event_id DESC LIMIT ?",
        (max(1, min(limit, 200)),),
    ).fetchall()
    return {"items": [dict(row) for row in rows]}


@app.get("/api/jobs")
def list_index_jobs(status: str | None = None, stage: str | None = None, limit: int = 50,
                    conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return {"items": indexer.list_jobs(conn, status=status, stage=stage, limit=limit)}


@app.get("/api/sources/{source_id}/parse-results")
def source_parse_results(source_id: str, status: str | None = None,
                         limit: int = 100, offset: int = 0,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """按数据源查看逐文件解析结果：成功、失败、无文本、待解析、仅登记、不支持。"""
    if store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    allowed = {"all", "ok", "failed", "empty", "pending", "locked",
               "unsupported", "metadata_only"}
    if status and status not in allowed:
        raise HTTPException(status_code=400, detail="未知的解析状态")
    return indexer.parse_results(
        conn, source_id, status=status,
        limit=max(1, min(limit, 500)), offset=max(0, offset),
    )


@app.get("/api/document/text")
def document_text(location_id: str = Query(min_length=1),
                  max_chars: int = indexer.PREVIEW_MAX_CHARS,
                  conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """解析结果预览：返回该文件已解析的正文（按页 / 工作表拼接，去掉分块重叠）。"""
    try:
        return indexer.location_text(
            conn, location_id, max(1000, min(max_chars, 1_000_000)),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/document/preview")
def document_preview(location_id: str = Query(min_length=1),
                     conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """办公文档的源文件预览：docx / xlsx / pptx 转成安全的静态 HTML。"""
    try:
        return preview.location_preview(conn, location_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/document/source")
def document_source(location_id: str = Query(min_length=1),
                    conn: sqlite3.Connection = Depends(get_conn)):
    """原始文件预览：图片、PDF 与文本由前端按类型展示。"""
    row = conn.execute(
        "SELECT path, ext FROM asset_locations WHERE location_id = ?",
        (location_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="文件不存在")
    path = Path(row["path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="文件不在磁盘上")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, filename=path.name)


@app.get("/api/document/facsimile")
def document_facsimile_status(location_id: str = Query(min_length=1),
                              conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """版式还原译文的进度与结果。"""
    try:
        return facsimile.status(conn, location_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/document/facsimile", status_code=202)
def document_facsimile_start(payload: FacsimilePayload,
                             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """后台开始整篇翻译；同一文件重复点击返回当前进度。"""
    try:
        return facsimile.start(conn, payload.location_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except facsimile.Busy as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.get("/api/document/facsimile/page")
def document_facsimile_page(location_id: str = Query(min_length=1),
                            page: int = Query(ge=1),
                            kind: str = Query(default="bg", pattern="^(bg|orig)$"),
                            conn: sqlite3.Connection = Depends(get_conn)):
    """版式还原译文的页面图：bg 为去字底图，orig 为原页。"""
    try:
        image = facsimile.page_image(conn, location_id, page, kind)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return Response(content=image, media_type="image/png")


@app.post("/api/jobs/{job_id}/retry")
def retry_index_job(job_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """单文件重试：只重跑这一条任务，不影响同数据源的其他文件。"""
    job = indexer.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job["stage"] == "l2":
        plan = ocr.plan_engines(conn)
        if not plan["rapidocr"]:
            raise HTTPException(status_code=400, detail="没有可用的 OCR 引擎")
    if not scanner.request_scan(job["source_id"]):
        raise HTTPException(status_code=409, detail="该数据源正在同步，请稍后再试")
    try:
        return indexer.retry_job(conn, job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ocr.OcrUnavailable as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        scanner.release_scan(job["source_id"])


def _start_maintenance(kind: str, source_id: str | None, conn: sqlite3.Connection) -> dict:
    if source_id and store.get_source(conn, source_id) is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    if not maintenance.start(kind, source_id, db_path()):
        raise HTTPException(status_code=409, detail="已有维护任务在运行")
    return {"kind": kind, "source_id": source_id, "state": "running"}


@app.post("/api/maintenance/reindex", status_code=202)
def maintenance_reindex(source_id: str | None = None,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """清空正文产物后按当前文件重建（OCR 产物保留）。"""
    return _start_maintenance("reindex", source_id, conn)


@app.post("/api/maintenance/retry", status_code=202)
def maintenance_retry(source_id: str | None = None,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """把失败任务的尝试次数清零并重新解析（正文与 OCR）。"""
    return _start_maintenance("retry", source_id, conn)


@app.post("/api/maintenance/ocr", status_code=202)
def maintenance_ocr(source_id: str | None = None,
                    conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """清空 OCR 产物后对图片与无文本层 PDF 重跑。"""
    plan = ocr.plan_engines(conn)
    if not plan["rapidocr"]:
        raise HTTPException(status_code=400, detail="没有可用的 OCR 引擎")
    return _start_maintenance("ocr", source_id, conn)


@app.post("/api/maintenance/cleanup", status_code=202)
def maintenance_cleanup(source_id: str | None = None,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """清理非当前版本的缓存与孤立块，不动原文件。"""
    return _start_maintenance("cleanup", source_id, conn)


@app.post("/api/maintenance/embed", status_code=202)
def maintenance_embed(source_id: str | None = None,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """为尚未生成向量的块补建向量索引。"""
    settings = embeddings.load_settings(conn)
    if not embeddings.enabled(settings):
        raise HTTPException(status_code=400, detail="语义检索未启用或缺少配置")
    return _start_maintenance("embed", source_id, conn)


@app.post("/api/maintenance/knowledge", status_code=202)
def maintenance_knowledge(source_id: str | None = None,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """立即跑一轮衍生知识（摘要/实体/FAQ）生成队列。"""
    return _start_maintenance("knowledge", source_id, conn)


@app.post("/api/maintenance/organize", status_code=202)
def maintenance_organize(source_id: str | None = None,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """重建实体与主题索引，清除正文变化留下的脏标记。"""
    return _start_maintenance("organize", source_id, conn)


# ---------------------------------------------------------------- 隐私门禁、任务队列与用量账本（v0.8.1）

class PrivacySettingsPayload(BaseModel):
    cloud_redaction_enabled: bool
    cloud_redaction_preset: str | None = None


@app.get("/api/settings/privacy")
def get_privacy_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    policy = privacy_gate.load_cloud_redaction_policy(conn)
    return {
        "cloud_redaction_enabled": policy["enabled"],
        "cloud_redaction_preset": policy.get("preset") or "strict_pii",
    }


@app.put("/api/settings/privacy")
def put_privacy_settings(payload: PrivacySettingsPayload,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        saved = privacy_gate.update_cloud_redaction_policy(
            conn,
            payload.cloud_redaction_enabled,
            preset=payload.cloud_redaction_preset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "cloud_redaction_enabled": saved["enabled"],
        "cloud_redaction_preset": saved.get("preset") or "strict_pii",
    }


@app.get("/api/jobs")
def get_cognitive_jobs(project_id: str | None = None,
                       status: str | None = None,
                       kind: str | None = None,
                       limit: int = 50,
                       conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return job_queue.list_jobs(conn, project_id=project_id, status=status,
                                   kind=kind, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/jobs/{job_id}")
def get_cognitive_job(job_id: str,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    job = job_queue.get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


@app.post("/api/jobs/{job_id}/cancel")
def cancel_cognitive_job(job_id: str,
                         conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    job = job_queue.cancel(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在或已结束")
    return job


@app.get("/api/usage/summary")
def get_usage_summary(project_id: str | None = None,
                      conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return usage_ledger.daily_summary(conn, project_id=project_id)


# ---------------------------------------------------------------- 应用内版本检测与无损升级（v0.8.1）

class AppUpdateSettingsPayload(BaseModel):
    channel: str | None = Field(default=None, max_length=32)
    manifest_url: str | None = Field(default=None, max_length=2048)
    github_repo: str | None = Field(default=None, max_length=200)


class AppUpdateCheckPayload(BaseModel):
    channel: str | None = Field(default=None, max_length=32)
    manifest_url: str | None = Field(default=None, max_length=2048)


class AppUpdateDownloadPayload(BaseModel):
    download_url: str = Field(min_length=1, max_length=2048)
    version: str = Field(min_length=1, max_length=64)
    asset_name: str | None = Field(default=None, max_length=255)
    sha256: str | None = Field(default=None, max_length=64)


@app.get("/api/app-update/settings")
def get_app_update_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    data = app_updater.load_settings(conn)
    data["current_version"] = __version__
    return data


@app.put("/api/app-update/settings")
def put_app_update_settings(payload: AppUpdateSettingsPayload,
                            conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        saved = app_updater.save_settings(
            conn,
            channel=payload.channel,
            manifest_url=payload.manifest_url,
            github_repo=payload.github_repo,
        )
        saved["current_version"] = __version__
        return saved
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/app-update/check")
def check_app_update(payload: AppUpdateCheckPayload | None = None,
                     conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """用户手动检查新版本；默认不联网，只在显式调用本接口时发起网络请求。"""
    try:
        return app_updater.check_for_update(
            conn,
            channel=(payload.channel if payload else None),
            manifest_url=(payload.manifest_url if payload else None),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/app-update/download", status_code=202)
def start_app_update_download(payload: AppUpdateDownloadPayload) -> dict:
    try:
        return app_updater.start_download(
            download_url=payload.download_url,
            version=payload.version,
            asset_name=payload.asset_name,
            expected_sha256=payload.sha256,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/app-update/download")
def get_app_update_download() -> dict:
    return app_updater.download_status()


@app.get("/api/app-update/backups")
def get_app_update_backups() -> dict:
    return app_updater.list_backups()


@app.post("/api/system/prepare-update")
def prepare_system_update(request: Request,
                          conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """升级前停写并备份：停止后台监听、锁定数据指针、PG CHECKPOINT + 导出备份。"""
    knowledge.stop_worker()
    origin_monitor = getattr(request.app.state, "origin_monitor", None)
    if origin_monitor is not None:
        origin_monitor.stop()
        request.app.state.origin_monitor = None
    manager = getattr(request.app.state, "watcher", None)
    if manager is not None:
        manager.stop()
        request.app.state.watcher = None
    return app_updater.prepare_update(conn)


@app.post("/api/system/shutdown")
def request_system_shutdown() -> dict:
    """优雅退出核心服务（仅本机令牌可调用），让 lifespan 与 pg0_runtime.stop() 完整执行。"""
    hook = _shutdown_hook
    if hook is not None:
        def _delayed() -> None:
            time.sleep(0.15)
            hook()
        threading.Thread(target=_delayed, name="graceful-shutdown", daemon=True).start()
        return {"status": "shutting_down", "graceful": True}
    return {"status": "no_hook", "graceful": False}
