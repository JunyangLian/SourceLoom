"""M3：四层透明记忆、冲突裁剪、懒加载 Skills 与 Markdown 视图离线验收。"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, store
from shiyuan.personal_agent import agent_loop, conversation_delivery, memories, skills
from shiyuan.personal_agent.models import PaError


@pytest.mark.unit
def test_progressive_disclosure_index_reduces_tokens_over_half():
    long_body = "远帆采购第一批付款与验收规则：" + ("先验收再付款并核对批次范围，验收周期为十五个工作日。" * 12)
    recalled = [
        {
            "id": f"M{i}", "memory_id": f"pamem_{i}", "category": "task_decision",
            "memory_layer": "project_memory", "title": f"第一批付款决定 {i}", "content": long_body,
            "scope_label": "限定主题：远帆采购第一批", "source_summary": "用户已确认决定",
            "source_warning": "", "user_confirmed": True, "locked": False,
            "verify_state": "current", "local_only": False, "sources": [],
        }
        for i in range(1, 6)
    ]
    old_lines = conversation_delivery._format_recalled_memory_lines(recalled)
    new_lines = memories.compact_memory_index(recalled)
    old_len = sum(len(x) for x in old_lines)
    new_len = sum(len(x) for x in new_lines)
    assert new_len <= old_len * 0.5, (old_len, new_len)
    assert new_lines[0].startswith("[M1]")
    assert "第一批付款决定 1" in new_lines[0]


@pytest.fixture()
def mem_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_API_AUTH", "off")
    conn = db.connect(tmp_path / "m3.db")
    db.init_db(conn)
    yield conn
    api.app.dependency_overrides.pop(api.get_conn, None)
    conn.close()


@pytest.mark.pg
def test_memory_layers_conflict_supersede_and_locked_protection(mem_env):
    conn = mem_env
    old = memories.create_memory(conn, {
        "category": "task_decision", "memory_layer": "project_memory",
        "title": "远帆采购第一批付款顺序", "content": "远帆采购第一批付款顺序：先付款再验收（讨论稿）",
        "scope_type": "topic", "scope_topic": "远帆采购第一批",
    })
    assert old["memory_layer"] == "project_memory"
    new = memories.create_memory(conn, {
        "category": "task_decision", "memory_layer": "project_memory",
        "title": "远帆采购第一批付款顺序", "content": "远帆采购第一批付款顺序：先验收再付款（正式通知）",
        "scope_type": "topic", "scope_topic": "远帆采购第一批",
    })
    old_after = memories.get_memory(conn, old["memory_id"])
    assert old_after["superseded_by"] == new["memory_id"]
    events = [e["event_type"] for e in old_after["events"]]
    assert "superseded" in events
    recalled = memories.recall_memories(conn, query="远帆采购第一批付款顺序", max_items=5)
    recalled_ids = [m["memory_id"] for m in recalled["items"]]
    assert new["memory_id"] in recalled_ids
    assert old["memory_id"] not in recalled_ids

    # locked=1 的旧决定绝不被自动覆盖，只产生待用户确认冲突事件
    locked_old = memories.create_memory(conn, {
        "category": "task_decision", "title": "远帆采购第二批付款顺序",
        "content": "远帆采购第二批付款顺序：先付款再验收（已锁定）",
        "scope_type": "topic", "scope_topic": "远帆采购第二批", "locked": True,
    })
    locked_new = memories.create_memory(conn, {
        "category": "task_decision", "title": "远帆采购第二批付款顺序",
        "content": "远帆采购第二批付款顺序：先验收再付款（新版）",
        "scope_type": "topic", "scope_topic": "远帆采购第二批",
    })
    locked_after = memories.get_memory(conn, locked_old["memory_id"])
    assert locked_after["superseded_by"] is None
    assert locked_after["locked"] is True
    new_events = [e["event_type"] for e in memories.get_memory(conn, locked_new["memory_id"])["events"]]
    assert "conflict_pending" in new_events

    user_mem = memories.create_memory(conn, {
        "category": "preference", "memory_layer": "user",
        "title": "汇报口径", "content": "金额统一用万元并保留两位小数",
        "scope_type": "global",
    })
    assert user_mem["memory_layer"] == "user"
    md = memories.render_memories_markdown(conn)
    text = md["markdown"]
    assert "USER.md" in text and "MEMORY.md" in text
    assert user_mem["memory_id"] in text and new["memory_id"] in text
    assert "已替代历史" in text


@pytest.mark.pg
def test_skills_builtin_idempotent_activation_validation_and_markdown_api(mem_env):
    conn = mem_env
    assert skills.ensure_builtin_skills(conn) == 3
    assert skills.ensure_builtin_skills(conn) == 0
    listed = skills.list_skills(conn)
    assert listed["total"] >= 3
    builtin_slugs = {s["slug"] for s in listed["items"] if s["is_builtin"]}
    assert builtin_slugs == {"version-diff-audit", "batch-scope-check", "evidence-inventory"}

    explicit = skills.activate_skills(conn, "/version-diff-audit 对比两份通知")
    assert len(explicit) == 1 and explicit[0]["slug"] == "version-diff-audit"
    assert explicit[0]["activation_reason"] == "explicit"

    multi = skills.activate_skills(conn, "请做版本差异核查并输出证据清单，还要跨批次适用范围审计")
    assert 1 <= len(multi) <= 2

    with pytest.raises(PaError) as exc:
        skills.create_skill(conn, {
            "name": "越权技能", "prompt_template": "写文件", "allowed_tools": ["write_file"],
        })
    assert exc.value.status_code == 400

    custom = skills.create_skill(conn, {
        "name": "自定义付款核查", "prompt_template": "先核对付款顺序再给结论",
        "trigger_keywords": ["付款核查"], "allowed_tools": ["search_kb", "verify_draft_claims"],
    })
    assert custom["slug"]
    disabled = skills.delete_skill(conn, custom["skill_id"])
    assert disabled["deleted"] is True
    builtin = next(s for s in listed["items"] if s["slug"] == "version-diff-audit")
    res = skills.delete_skill(conn, builtin["skill_id"])
    assert res["deleted"] is False and res["disabled"] is True

    # save-as-skill：从一条助手回答一键提炼
    cid = "paconv_" + uuid.uuid4().hex[:10]
    mid = "pamsg_" + uuid.uuid4().hex[:10]
    now = store.now_iso_us()
    with conn:
        conn.execute(
            "INSERT INTO pa_conversations (conversation_id, title, created_at, updated_at)"
            " VALUES (?, '技能会话', ?, ?)",
            (cid, now, now),
        )
        conn.execute(
            "INSERT INTO pa_messages (message_id, conversation_id, seq, role, status, mode,"
            " content, created_at, updated_at) VALUES (?, ?, 1, 'assistant', 'completed', 'local', ?, ?, ?)",
            (mid, cid, "远帆采购第一批应先验收再付款，验收周期 15 个工作日。", now, now),
        )
    saved = skills.save_as_skill(conn, cid, mid, {"name": "采购付款顺序核查"})
    assert saved["name"] == "采购付款顺序核查" and saved["is_builtin"] is False

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    md_resp = client.get("/api/personal-agent/memories/markdown-view")
    assert md_resp.status_code == 200
    assert "# 拾源个人记忆总览" in md_resp.json()["markdown"]
    skills_resp = client.get("/api/personal-agent/skills")
    assert skills_resp.status_code == 200 and skills_resp.json()["total"] >= 3
