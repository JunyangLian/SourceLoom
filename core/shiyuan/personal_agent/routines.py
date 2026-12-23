"""M4.1 本地只读主动守护（Routines）：只读扫描 + 候选提醒卡片 + fast 槽位增强 + 失效撤回。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import store, usage_ledger
from . import evidence, memories, resume_model
from .conversation_models import clean_ref_dict

ROUTINE_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "routine_kind": "new_file_conflict",
        "name": "新文件入库冲突巡检",
        "description": "检测新增/更新文档与已确认项目决定冲突的条款，生成带真实引用的候选提醒卡。",
        "schedule_cron": "0 */6 * * *",
        "read_only": True,
    },
    {
        "routine_kind": "deadline_due",
        "name": "期限/待办条件到期巡检",
        "description": "复用现有跟进条件评估，提示已满足核查条件的事项。",
        "schedule_cron": "0 9 * * *",
        "read_only": True,
    },
    {
        "routine_kind": "weekly_digest",
        "name": "每周项目资料变更简报",
        "description": "汇总本周新增/更新/撤出文件与未决缺口，输出结构化卡片。",
        "schedule_cron": "0 8 * * 1",
        "read_only": True,
    },
)


def _card_id(prefix: str) -> str:
    return "paroutine_" + store.new_id("x")[2:10]


def list_routines(conn) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT followup_id, gap_text, status, routine_kind, schedule_cron, last_digest_at, updated_at"
        " FROM pa_followups WHERE routine_kind IS NOT NULL ORDER BY updated_at DESC LIMIT 50"
    ).fetchall()
    items = [
        {
            "routine_id": r["followup_id"],
            "title": r["gap_text"],
            "status": r["status"],
            "routine_kind": r["routine_kind"],
            "schedule_cron": r["schedule_cron"],
            "last_digest_at": str(r["last_digest_at"]) if r["last_digest_at"] else None,
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]
    return {
        "templates": [dict(t) for t in ROUTINE_TEMPLATES],
        "items": items,
        "read_only": True,
    }


def _active_decisions(conn, limit: int = 20) -> list[Any]:
    return conn.execute(
        "SELECT * FROM pa_memories WHERE status = 'active' AND category = 'task_decision'"
        " AND COALESCE(superseded_by, '') = '' ORDER BY updated_at DESC LIMIT ?",
        (limit,),
    ).fetchall()


def run_new_file_conflict_routine(
    conn,
    *,
    source_id: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """只读扫描当前有效片段与已确认项目决定的重叠条款，返回候选提醒卡（绝不写文件/覆盖记忆）。"""
    decisions = _active_decisions(conn)
    if not decisions:
        return []
    params: list[Any] = []
    source_clause = ""
    if source_id:
        source_clause = " AND al.source_id = ?"
        params.append(source_id)
    chunks = conn.execute(
        "SELECT c.chunk_id, c.asset_id, c.version_id, c.text, c.page, c.sheet,"
        " al.path, al.rel_path, al.ext, al.source_id, al.location_id"
        " FROM chunks c"
        " JOIN content_versions v ON v.version_id = c.version_id AND v.is_current = 1"
        " JOIN asset_locations al ON al.asset_id = c.asset_id AND al.selected = 1"
        " WHERE al.availability = 'AVAILABLE'" + source_clause +
        " ORDER BY al.last_seen_at DESC, c.ordinal ASC LIMIT 200",
        tuple(params),
    ).fetchall()
    cards: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for mem in decisions:
        mem_en, mem_zh = memories._extract_match_terms(  # noqa: SLF001
            f"{mem['title']} {mem['content']}"
        )
        if not mem_en and not mem_zh:
            continue
        for ch in chunks:
            key = (str(mem["memory_id"]), str(ch["chunk_id"]))
            if key in seen:
                continue
            ch_en, ch_zh = memories._extract_match_terms(str(ch["text"] or ""))  # noqa: SLF001
            overlap = len(mem_en & ch_en) + len(mem_zh & ch_zh)
            if overlap < 2:
                continue
            seen.add(key)
            name = str(ch["path"] or "").replace("\\", "/").rsplit("/", 1)[-1]
            snippet = str(ch["text"] or "")[:120]
            ref = clean_ref_dict({
                "source_id": ch["source_id"],
                "location_id": ch["location_id"],
                "asset_id": ch["asset_id"],
                "version_id": ch["version_id"],
                "chunk_id": ch["chunk_id"],
                "start": 0,
                "end": len(snippet),
                "normalization": "ws-v1",
                "quote_hash": hashlib.sha256(snippet.encode("utf-8")).hexdigest(),
            })
            cards.append({
                "card_id": _card_id("conflict"),
                "routine_kind": "new_file_conflict",
                "title": f"新资料《{name}》可能与已确认决定冲突",
                "summary": f"《{name}》条款与已确认决定「{mem['title']}」存在重叠表述，请人工核对是否冲突。",
                "status": "candidate",
                "read_only": True,
                "memory_id": str(mem["memory_id"]),
                "citations": [{
                    "n": 1,
                    "name": name,
                    "page": ch["page"],
                    "sheet": ch["sheet"],
                    "snippet": str(ch["text"] or "")[:180],
                    "ref": ref,
                }],
                "created_at": store.now_iso(),
            })
            break
        if len(cards) >= limit:
            break
    return cards[:limit]


def run_deadline_routine(conn, *, limit: int = 10) -> list[dict[str, Any]]:
    now = store.now_iso()
    rows = conn.execute(
        "SELECT followup_id, gap_text, due_at, status FROM pa_followups"
        " WHERE status = 'active' AND due_at IS NOT NULL AND due_at <= ?"
        " ORDER BY due_at ASC LIMIT ?",
        (now, limit),
    ).fetchall()
    return [
        {
            "card_id": _card_id("due"),
            "routine_kind": "deadline_due",
            "title": f"跟进事项到期：{r['gap_text']}",
            "summary": f"事项「{r['gap_text']}」已到达核查时间（{r['due_at']}），请复核。",
            "status": "candidate",
            "read_only": True,
            "followup_id": r["followup_id"],
            "citations": [],
            "created_at": store.now_iso(),
        }
        for r in rows
    ]


def run_weekly_digest_routine(conn) -> list[dict[str, Any]]:
    since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    assets = conn.execute(
        "SELECT COUNT(DISTINCT asset_id) AS c FROM content_versions WHERE observed_at >= ?",
        (since,),
    ).fetchone()
    versions = conn.execute(
        "SELECT COUNT(*) AS c FROM content_versions WHERE observed_at >= ?",
        (since,),
    ).fetchone()
    asset_n = int(assets["c"] or 0) if assets else 0
    version_n = int(versions["c"] or 0) if versions else 0
    return [{
        "card_id": _card_id("digest"),
        "routine_kind": "weekly_digest",
        "title": "本周项目资料变更简报",
        "summary": f"本周新增/更新 {asset_n} 份资料（共 {version_n} 个版本），请关注未决缺口与冲突提醒。",
        "status": "candidate",
        "read_only": True,
        "stats": {"assets": asset_n, "versions": version_n},
        "citations": [],
        "created_at": store.now_iso(),
    }]


def verify_routine_cards(conn, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """沿用实时复核护城河：依赖来源撤出/换版后立即撤回候选提醒卡。"""
    out: list[dict[str, Any]] = []
    for card in cards:
        cites = card.get("citations") or []
        if not cites:
            out.append(card)
            continue
        refs = [clean_ref_dict(c["ref"]) for c in cites if isinstance(c.get("ref"), dict)]
        if not refs:
            out.append(card)
            continue
        source_ids = {r.get("source_id") for r in refs if r.get("source_id")}
        scope_source = next(iter(source_ids)) if len(source_ids) == 1 else None
        with evidence.readonly_snapshot(conn):
            verified = evidence.verify_references(conn, refs, scope_source)
        items = verified.get("items") or []
        all_current = (
            verified.get("scope_issue") is None
            and len(items) == len(refs)
            and all(it.get("state") == "current" for it in items)
        )
        if all_current:
            out.append(card)
        else:
            out.append({
                **card,
                "status": "invalidated",
                "notice": "来源已变化，已撤回提醒",
                "invalidated_at": store.now_iso(),
            })
    return out


def enhance_with_fast_model(
    conn,
    cards: list[dict[str, Any]],
    *,
    prompt: str = "请用一句话概括这些只读巡检提醒的优先级",
) -> dict[str, Any]:
    """可选的 fast 槽位增强：先校验日预算与 privacy_gate，命中 local_only 且无本地槽位时自动退回纯规则。"""
    if not cards:
        return {"model_enhanced": False, "reason": "no_cards", "cards": cards}
    budget_state = usage_ledger.check_budget(conn, "llm_call")
    if not budget_state.get("allowed"):
        return {
            "model_enhanced": False,
            "reason": budget_state.get("reason") or "budget_exhausted",
            "cards": cards,
        }
    refs = [
        c["ref"] for card in cards for c in (card.get("citations") or [])
        if isinstance(c.get("ref"), dict)
    ]
    source_ids = {r.get("source_id") for r in refs if r.get("source_id")}
    asset_ids = [str(r.get("asset_id")) for r in refs if r.get("asset_id")]
    auth = resume_model.authorize_resume_model(
        conn,
        source_id=next(iter(source_ids)) if len(source_ids) == 1 else None,
        asset_ids=asset_ids,
        tier="fast",
    )
    if not auth.get("allowed"):
        return {
            "model_enhanced": False,
            "reason": auth.get("reason") or auth.get("code") or "privacy_blocked",
            "cards": cards,
        }
    budget = resume_model.ResumeBudget()
    data, err_code, _err = resume_model._invoke_json_model(  # noqa: SLF001
        conn,
        auth=auth,
        budget=budget,
        system_prompt="你是只读巡检助手，只输出 JSON：{\"summary\":\"不超过 60 字的优先级摘要\"}",
        untrusted_blocks=[
            ("routine_cards", prompt + "\n" + str(cards)[:2000]),
        ],
        tier="fast",
    )
    if data is None:
        return {
            "model_enhanced": False,
            "reason": err_code or "model_error",
            "cards": cards,
        }
    return {
        "model_enhanced": True,
        "reason": None,
        "cards": cards,
        "summary": str(data.get("summary") or "")[:160],
        "usage_summary": budget.usage_summary(),
    }
