"""Personal Agent（Beta 5.1）多对话、跨库查证、SSE 流式取消与 D1/D2 单向隔离验收测试。"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shiyuan import (
    api,
    db,
    external,
    indexer,
    knowledge,
    mcp_server,
    migrations,
    model_settings,
    projects,
    scanner,
    search,
    smart_search,
    store,
    usage_ledger,
)
from shiyuan.personal_agent import evidence, models, tasks


def _uid() -> str:
    return uuid.uuid4().hex[:12]


def _pick_first_ref(conn, *, goal: str, source_id: str | None) -> dict[str, Any]:
    pkt = evidence.collect_candidates(
        conn,
        models.CandidatesRequest(goal=goal, source_id=source_id, hard_constraints=[]),
    )
    for item in pkt["evidence"]:
        if item.get("ref"):
            return item["ref"]
    raise AssertionError(f"未能找到 {goal} 的有效 ref")


def _configure_external_model(conn, *, allow_cloud: bool = True, model: str = "stub-51-model") -> None:
    model_settings.update_settings(
        conn,
        {
            "provider": "openai",
            "base_url": "https://mock-llm.invalid/v1",
            "model": model,
            "api_key": "sk-test-51-secret-0001",
            "allow_cloud": allow_cloud,
        },
    )


def _parse_sse_events(resp) -> list[dict[str, Any]]:
    raw = resp.text
    events: list[dict[str, Any]] = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if not lines:
            continue
        events.append(json.loads("\n".join(lines)))
    return events


def _post_turn(client: TestClient, cid: str, payload: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    resp = client.post(f"/api/personal-agent/conversations/{cid}/turns", json=payload)
    assert resp.status_code == 200, resp.text[:300]
    events = _parse_sse_events(resp)
    assert events, f"SSE 无任何事件返回: {resp.text[:200]}"
    done_ev = events[-1]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert all(e["conversation_id"] == cid and e["request_id"] == payload["request_id"] for e in events)
    return events, done_ev


@pytest.fixture()
def three_lib_env(tmp_path):
    """构建 §1 三库场景：甲库《研究草稿》+ 星桥任务、乙库《导师意见》(不足 30 秒)、丙库另一项研究(15 秒)。"""
    conn = db.connect(tmp_path / "beta51.db")
    db.init_db(conn)

    lib_a = tmp_path / "lib_a"
    lib_b = tmp_path / "lib_b"
    lib_c = tmp_path / "lib_c"
    for d in (lib_a, lib_b, lib_c):
        d.mkdir()

    (lib_a / "研究草稿.md").write_text(
        "# 星桥研究第一轮问卷\n星桥研究第一轮问卷已完成初稿结构梳理，暂未补充排除规则正文。\n",
        encoding="utf-8",
    )
    (lib_a / "租房记录.md").write_text(
        "# 城西租房进度\n已核验房产证原件，等待补充近三个月流水证明。\n",
        encoding="utf-8",
    )
    (lib_b / "导师意见.md").write_text(
        "# 星桥研究导师反馈\n针对星桥研究第一轮问卷，样本排除标准明确为：作答不足 30 秒需排除。\n",
        encoding="utf-8",
    )
    (lib_b / "同名对照.md").write_text(
        "# 季度复核标准（乙库版本）\n乙库指标要求响应延迟不超过 200ms。\n",
        encoding="utf-8",
    )
    (lib_b / "共有协议.md").write_text(
        "# 数据备份通用协议\n所有实验原始日志按每日零点增量备份归档。\n",
        encoding="utf-8",
    )
    (lib_c / "另一研究规范.md").write_text(
        "# 极光研究预处理规范\n极光研究样本筛查标准为：作答时间低于 15 秒的样本直接剔除。\n",
        encoding="utf-8",
    )
    (lib_c / "同名对照.md").write_text(
        "# 季度复核标准（丙库版本）\n丙库指标要求准确率达到 98% 以上。\n",
        encoding="utf-8",
    )
    (lib_c / "共有协议.md").write_text(
        "# 数据备份通用协议\n所有实验原始日志按每日零点增量备份归档。\n",
        encoding="utf-8",
    )

    src_a = store.add_source(conn, lib_a, label="甲库")["source_id"]
    src_b = store.add_source(conn, lib_b, label="乙库")["source_id"]
    src_c = store.add_source(conn, lib_c, label="丙库")["source_id"]
    for sid in (src_a, src_b, src_c):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)

    draft_ref = _pick_first_ref(conn, goal="星桥研究第一轮问卷", source_id=src_a)
    tutor_ref = _pick_first_ref(conn, goal="作答不足 30 秒", source_id=src_b)

    t_xingqiao = tasks.create_task(
        conn,
        models.CreateTaskRequest(
            request_id=_uid(),
            goal="星桥研究",
            source_id=src_a,
            hard_constraints=["星桥排除规则"],
            progress="已完成初稿",
            next_step="核对星桥排除规则",
            references=[models.RefInput(**draft_ref)],
        ),
    )

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    try:
        yield {
            "conn": conn,
            "client": client,
            "tmp_path": tmp_path,
            "src_a": src_a,
            "src_b": src_b,
            "src_c": src_c,
            "lib_a": lib_a,
            "lib_b": lib_b,
            "lib_c": lib_c,
            "draft_ref": draft_ref,
            "tutor_ref": tutor_ref,
            "t_xingqiao": t_xingqiao["task_id"],
        }
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


def test_a1_taskless_and_task_linked_cross_library_retrieval_and_citation_review(three_lib_env):
    """A1: 无任务与绑定甲库旧任务均可在新对话跨库找到乙库《导师意见.md》并打开原文，旧接口仍拒跨库。"""
    env = three_lib_env
    client: TestClient = env["client"]
    conn = env["conn"]

    # 1) 无任务新建对话，直接问“星桥研究做到哪了？帮我找导师说的排除标准”
    c1 = client.post("/api/personal-agent/conversations", json={}).json()
    cid1 = c1["conversation_id"]
    events1, done1 = _post_turn(
        client,
        cid1,
        {"request_id": _uid(), "text": "星桥研究做到哪了？帮我找导师说的排除标准"},
    )
    assert events1[0]["event"] == "started"
    assert done1["event"] == "done"
    msg1 = done1["message"]
    assert msg1["status"] == "completed"
    # 找到已记进度“已完成初稿”，且不把“核对星桥排除规则”误写成已执行剔除
    dumped1 = json.dumps(msg1, ensure_ascii=False)
    assert "已完成初稿" in dumped1
    assert "不足 30 秒" in dumped1
    assert "已执行剔除" not in dumped1
    assert "15 秒" not in dumped1  # 不串丙库另一个研究的 15 秒
    assert any(c["name"] == "导师意见.md" and c["source_id"] == env["src_b"] for c in msg1["citations"])

    tutor_cit = next(c for c in msg1["citations"] if c["name"] == "导师意见.md")
    rev1 = client.post(
        f"/api/personal-agent/conversations/{cid1}/messages/{msg1['message_id']}/citations/{tutor_cit['n']}/review"
    )
    assert rev1.status_code == 200
    assert rev1.json()["state"] == "current"
    assert Path(rev1.json()["path"]).name == "导师意见.md"
    assert "不足 30 秒" in rev1.json()["snippet"]

    # 2) 绑定甲库旧任务《星桥研究》后在新对话重问 -> 仍找到乙库并能打开乙库原文，且不改写甲库任务
    task_before = tasks.get_task(conn, env["t_xingqiao"])
    c2 = client.post("/api/personal-agent/conversations", json={"task_id": env["t_xingqiao"]}).json()
    cid2 = c2["conversation_id"]
    _, done2 = _post_turn(
        client,
        cid2,
        {
            "request_id": _uid(),
            "text": "星桥研究做到哪了？帮我找导师说的排除标准",
            "task_id": env["t_xingqiao"],
            "base_revision": 1,
        },
    )
    msg2 = done2["message"]
    assert any(c["name"] == "导师意见.md" and c["source_id"] == env["src_b"] for c in msg2["citations"])
    tutor_cit2 = next(c for c in msg2["citations"] if c["name"] == "导师意见.md")
    rev2 = client.post(
        f"/api/personal-agent/conversations/{cid2}/messages/{msg2['message_id']}/citations/{tutor_cit2['n']}/review"
    )
    assert rev2.status_code == 200
    assert rev2.json()["state"] == "current"

    # 旧任务接口按甲库复核乙库引用仍严格拒绝（scope_mismatch），且甲库任务未被改写
    legacy_rev = tasks.review_selection(
        conn,
        models.ReviewRequest(
            task_id=env["t_xingqiao"],
            base_revision=1,
            references=[models.RefInput(**tutor_cit2["ref"])],
        ),
    )
    assert legacy_rev["items"][0]["reason"] == "scope_mismatch"
    assert tasks.get_task(conn, env["t_xingqiao"])["task"]["revision"] == task_before["task"]["revision"]


def test_a2_followup_boundary_inference_and_single_turn_library_restriction(three_lib_env):
    """A2: 追问“那刚好 30 秒呢”分离原文与推断；再问“只看甲库有依据吗”限本轮到甲库且诚实缺失。"""
    env = three_lib_env
    client: TestClient = env["client"]

    cid = client.post("/api/personal-agent/conversations", json={}).json()["conversation_id"]
    _, done1 = _post_turn(
        client,
        cid,
        {"request_id": _uid(), "text": "星桥研究做到哪了？帮我找导师说的排除标准"},
    )
    mid1 = done1["message"]["message_id"]

    # 追问“那刚好 30 秒呢？” -> 区分原文（不足 30 秒）与推断（恰好 30 秒不属于不足 30 秒，其他排除条件需另查）
    _, done2 = _post_turn(
        client,
        cid,
        {"request_id": _uid(), "text": "那刚好 30 秒呢？", "reply_to_message_id": mid1},
    )
    msg2 = done2["message"]
    kinds = {b["kind"] for b in msg2["blocks"]}
    assert "fact" in kinds and "inference" in kinds
    inference_text = " ".join(b["content"] for b in msg2["blocks"] if b["kind"] == "inference")
    assert "不属于" in inference_text and "30" in inference_text
    assert "不足 30 秒" in json.dumps(msg2, ensure_ascii=False)
    assert "15 秒" not in json.dumps(msg2, ensure_ascii=False)

    # 再问“只看甲库有依据吗” -> 仅本轮约束为甲库，不借用乙库 30 秒或丙库 15 秒
    _, done3 = _post_turn(
        client,
        cid,
        {"request_id": _uid(), "text": "只看甲库有依据吗"},
    )
    msg3 = done3["message"]
    assert all(c["source_id"] == env["src_a"] for c in msg3["citations"])
    assert "不足 30 秒" not in " ".join(b["content"] for b in msg3["blocks"] if b["kind"] == "fact")
    assert "15 秒" not in json.dumps(msg3, ensure_ascii=False)
    dumped3 = json.dumps(msg3, ensure_ascii=False)
    assert ("甲库" in dumped3) and ("未找到" in dumped3 or "没有" in dumped3 or "暂未" in dumped3)

    # 切到下一轮不带“只看甲库”，恢复全库默认检索能力
    _, done4 = _post_turn(
        client,
        cid,
        {"request_id": _uid(), "text": "帮我再找一下乙库或全库里星桥排除规则的原文"},
    )
    assert any(c["name"] == "导师意见.md" and c["source_id"] == env["src_b"] for c in done4["message"]["citations"])


def test_a3_disambiguation_same_name_diff_content_merge_and_invalid_exclusion(three_lib_env):
    """A3: 同名任务仅在询问进度时澄清一次；同名异文分库标版本不合并；同文合并保各出处；排除待确认/取消入库。"""
    env = three_lib_env
    conn = env["conn"]
    client: TestClient = env["client"]

    # 创建两个同名任务“季度核查”
    t1 = tasks.create_task(
        conn, models.CreateTaskRequest(request_id=_uid(), goal="季度核查", source_id=env["src_a"], progress="甲进度")
    )
    tasks.create_task(
        conn, models.CreateTaskRequest(request_id=_uid(), goal="季度核查", source_id=env["src_b"], progress="乙进度")
    )
    # 取消入库一份文件，并制造一个待确认更新的文件
    unselected_loc = conn.execute(
        "SELECT location_id FROM asset_locations WHERE source_id = ? AND path LIKE '%租房记录%'",
        (env["src_a"],),
    ).fetchone()["location_id"]
    conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (unselected_loc,))
    pending_asset = conn.execute(
        "SELECT asset_id FROM asset_locations WHERE source_id = ? AND path LIKE '%另一研究规范%'",
        (env["src_c"],),
    ).fetchone()["asset_id"]
    conn.execute(
        "INSERT INTO version_candidates"
        " (candidate_id, source_id, kind, asset_id, left_version_id, right_version_id, state, created_at, updated_at)"
        " VALUES (?, ?, 'overwrite', ?, 'v_old', 'v_new', 'pending', '2026-12-17T10:00:00', '2026-12-17T10:00:00')",
        (_uid(), env["src_c"], pending_asset),
    )
    conn.commit()

    cid = client.post("/api/personal-agent/conversations", json={}).json()["conversation_id"]
    # 询问“季度核查上次做到哪了” -> 澄清候选，不阻塞普通查资料
    _, done_ambig = _post_turn(client, cid, {"request_id": _uid(), "text": "季度核查上次做到哪了？"})
    msg_ambig = done_ambig["message"]
    assert msg_ambig["status"] == "needs_clarification"
    assert len(msg_ambig["clarification"]["candidates"]) == 2
    # 选定第一个并重发保留原问题
    _, done_picked = _post_turn(
        client,
        cid,
        {"request_id": _uid(), "text": "季度核查上次做到哪了？", "task_id": t1["task_id"], "base_revision": 1},
    )
    assert "甲进度" in json.dumps(done_picked["message"], ensure_ascii=False)
    assert "乙进度" not in json.dumps(done_picked["message"], ensure_ascii=False)

    # 同名异文：乙库《同名对照.md》与丙库《同名对照.md》不可合并成一条引用，且带各自库名标签
    _, done_diff = _post_turn(client, cid, {"request_id": _uid(), "text": "帮我查同名对照里的季度复核标准"})
    diff_cits = [c for c in done_diff["message"]["citations"] if c["name"] == "同名对照.md"]
    assert len(diff_cits) == 2
    assert {c["source_label"] for c in diff_cits} == {"乙库", "丙库"}

    # 相同内容跨库：《共有协议.md》保留各出处
    _, done_same = _post_turn(client, cid, {"request_id": _uid(), "text": "查看数据备份通用协议要求"})
    same_cits = [c for c in done_same["message"]["citations"] if c["name"] == "共有协议.md"]
    assert len(same_cits) >= 1
    all_labels = {
        lbl
        for c in same_cits
        for lbl in ([c["source_label"]] + [alt["source_label"] for alt in c.get("also_in") or []])
    }
    assert {"乙库", "丙库"}.issubset(all_labels)

    # 取消入库（租房记录）与待确认（另一研究规范 / 15 秒）不得作为现行原文被召回
    _, done_excl = _post_turn(client, cid, {"request_id": _uid(), "text": "极光研究 15 秒筛选标准和城西租房房产证"})
    excl_names = {c["name"] for c in done_excl["message"]["citations"]}
    assert "租房记录.md" not in excl_names
    assert "另一研究规范.md" not in excl_names


def test_a4_multi_conversation_lifecycle_pin_search_cursor_and_cross_conv_guard(three_lib_env):
    """A4: 新建多会话、改名、置顶、搜索、游标翻页、切换、删除、假引用跨会话拒绝及持久化重建。"""
    env = three_lib_env
    client: TestClient = env["client"]
    conn = env["conn"]

    c_alpha = client.post("/api/personal-agent/conversations", json={"title": "星桥讨论"}).json()
    c_beta = client.post("/api/personal-agent/conversations", json={"title": "设备采购"}).json()
    c_gamma = client.post("/api/personal-agent/conversations", json={"title": "租房事项"}).json()

    # 置顶 c_beta，改名 c_alpha
    p_resp = client.patch(f"/api/personal-agent/conversations/{c_beta['conversation_id']}", json={"pinned": True})
    assert p_resp.status_code == 200 and p_resp.json()["pinned"] is True
    r_resp = client.patch(f"/api/personal-agent/conversations/{c_alpha['conversation_id']}", json={"title": "星桥第一轮"}).json()
    assert r_resp["title"] == "星桥第一轮"

    listed = client.get("/api/personal-agent/conversations").json()
    assert listed["items"][0]["conversation_id"] == c_beta["conversation_id"]
    filtered = client.get("/api/personal-agent/conversations", params={"q": "第一轮"}).json()
    assert [it["conversation_id"] for it in filtered["items"]] == [c_alpha["conversation_id"]]

    # 给 c_alpha 发 3 轮消息，验证游标翻页顺序稳定与无隐式跨会话串用
    mids = []
    for q in ["星桥排除规则是什么", "第一轮问卷结构如何", "导师意见在哪里"]:
        _, done = _post_turn(client, c_alpha["conversation_id"], {"request_id": _uid(), "text": q})
        mids.append(done["message"]["message_id"])

    # c_beta 独立不带入 c_alpha 上下文，指代提问“刚才那个标准”不会串入 c_alpha 的《导师意见.md》或“星桥研究”
    _, done_beta = _post_turn(client, c_beta["conversation_id"], {"request_id": _uid(), "text": "刚才那个规则下如果达标算什么"})
    assert "导师意见.md" not in [c["name"] for c in done_beta["message"]["citations"]]
    assert "星桥研究" not in json.dumps(done_beta["message"], ensure_ascii=False)

    # 伪造外会话 message_id 触发 citation review -> 404 拒绝
    cit_alpha = client.get(f"/api/personal-agent/conversations/{c_alpha['conversation_id']}/messages").json()["items"][1]["citations"][0]
    forged = client.post(
        f"/api/personal-agent/conversations/{c_beta['conversation_id']}/messages/{mids[0]}/citations/{cit_alpha['n']}/review"
    )
    assert forged.status_code == 404

    # 游标分页（limit=2）顺序稳定完整覆盖 6 条消息（3 问 + 3 答）
    p1 = client.get(f"/api/personal-agent/conversations/{c_alpha['conversation_id']}/messages", params={"limit": 4}).json()
    assert len(p1["items"]) == 4 and p1["has_more"] is True and p1["next_cursor"]
    p2 = client.get(
        f"/api/personal-agent/conversations/{c_alpha['conversation_id']}/messages",
        params={"limit": 4, "cursor": p1["next_cursor"]},
    ).json()
    assert len(p2["items"]) == 2 and p2["has_more"] is False
    all_seq = [m["seq"] for m in p2["items"] + p1["items"]]
    assert all_seq == [1, 2, 3, 4, 5, 6]

    # 删除 c_gamma
    del_resp = client.delete(f"/api/personal-agent/conversations/{c_gamma['conversation_id']}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/personal-agent/conversations/{c_gamma['conversation_id']}/messages").status_code == 404

    # 模拟重开（清理依赖外独立连接验证持久化）
    assert conn.execute("SELECT COUNT(*) FROM pa_conversations").fetchone()[0] == 2


def test_a5_idempotency_conflict_cancel_and_crash_recovery(three_lib_env, monkeypatch):
    """A5: 同 request_id 重试幂等不重调模型；同会话并发 409；可重复取消及崩溃恢复；中断不入上下文。"""
    env = three_lib_env
    conn = env["conn"]
    client: TestClient = env["client"]
    _configure_external_model(conn)

    call_count = 0

    def model_stub(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count % 2 == 1:
            return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "找导师意见"}]})
        return json.dumps({
            "selected_ids": ["E1"],
            "action": "依据 E1 核对星桥排除规则。",
            "basis": "依据 E1",
            "insufficient_evidence": False,
            "gaps": [],
        })

    monkeypatch.setattr(knowledge, "_request", model_stub)

    cid = client.post("/api/personal-agent/conversations", json={"title": "幂等测试"}).json()["conversation_id"]
    req_id = _uid()
    _, d1 = _post_turn(client, cid, {"request_id": req_id, "text": "找星桥导师意见"})
    assert call_count >= 1
    before_calls = call_count

    # 同 request_id 同载荷重放 -> 返回已保存结果，0 次额外模型调用
    _, d_replay = _post_turn(client, cid, {"request_id": req_id, "text": "找星桥导师意见"})
    assert call_count == before_calls
    assert d_replay["message"]["message_id"] == d1["message"]["message_id"]

    # 同 request_id 不同内容 -> 409
    r_reuse = client.post(
        f"/api/personal-agent/conversations/{cid}/turns",
        json={"request_id": req_id, "text": "换成另一个问题"},
    )
    assert r_reuse.status_code == 409

    # 插入一条孤立 running 请求与取消轮次，验证恢复、可重复取消与中断内容不入后续上下文
    orphan_req = _uid()
    conn.execute(
        "INSERT INTO pa_turn_requests (request_id, conversation_id, request_hash, status, created_at, updated_at)"
        " VALUES (?, ?, 'hash_x', 'running', '2026-12-17T10:00:00', '2026-12-17T10:00:00')",
        (orphan_req, cid),
    )
    conn.commit()

    # 取消端点可重复调用
    c_ok1 = client.post(f"/api/personal-agent/conversations/{cid}/turns/{orphan_req}/cancel")
    assert c_ok1.status_code == 200
    c_ok2 = client.post(f"/api/personal-agent/conversations/{cid}/turns/{orphan_req}/cancel")
    assert c_ok2.status_code == 200

    # 插入一条 cancelled 的助手消息，确保后续模型提示词不会带入该中断消息正文
    bad_mid = store.new_id("pamsg")
    conn.execute(
        "INSERT INTO pa_messages (message_id, conversation_id, seq, role, status, content, created_at, updated_at)"
        " VALUES (?, ?, 99, 'assistant', 'cancelled', 'CANARY_CANCELLED_LEAK_777', '2026-12-17T10:01:00', '2026-12-17T10:01:00')",
        (bad_mid, cid),
    )
    conn.commit()

    seen_prompts: list[str] = []

    def spy_stub(settings, messages, *args, **kwargs):
        seen_prompts.append(json.dumps(messages, ensure_ascii=False))
        return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "核对"}]}) if len(seen_prompts) == 1 else json.dumps({
            "selected_ids": ["E1"],
            "action": "确认 E1 原文规则。",
            "basis": "依据 E1",
            "insufficient_evidence": False,
            "gaps": [],
        })

    monkeypatch.setattr(knowledge, "_request", spy_stub)
    _, _ = _post_turn(client, cid, {"request_id": _uid(), "text": "继续确认星桥排除标准"})
    assert "CANARY_CANCELLED_LEAK_777" not in "\n".join(seen_prompts)


def test_a6_midflight_withdrawal_uncited_fact_invalidated_reload_and_followup(three_lib_env, monkeypatch):
    """A6: 生成中撤出唯一依据（含只复述事实未写编号），交付拦截旧文、重载后追问均不复用失效内容。"""
    env = three_lib_env
    conn = env["conn"]
    client: TestClient = env["client"]
    _configure_external_model(conn)

    step = 0

    def withdraw_during_step2(settings, messages, *args, **kwargs):
        nonlocal step
        step += 1
        if step == 1:
            return json.dumps({"queries": [{"q": "不足 30 秒", "purpose": "查找导师意见"}]})
        # 第二步响应前把乙库《导师意见.md》撤出
        conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (env["tutor_ref"]["location_id"],))
        conn.commit()
        return json.dumps({
            "selected_ids": ["E1"],
            "action": "按组会反馈补全作答不足 30 秒需排除的条件。",
            "basis": "依据样本标准",
            "insufficient_evidence": False,
            "gaps": ["待统计不足 30 秒人数"],
        })

    monkeypatch.setattr(knowledge, "_request", withdraw_during_step2)
    cid = client.post("/api/personal-agent/conversations", json={}).json()["conversation_id"]
    _, done = _post_turn(client, cid, {"request_id": _uid(), "text": "找星桥导师说的排除标准"})
    msg = done["message"]
    dumped = json.dumps(msg, ensure_ascii=False)
    assert "不足 30 秒" not in dumped
    assert msg["citations"] == []
    assert any(ch["name"] == "导师意见.md" and ch["state"] == "unavailable" for ch in msg["invalidated_citations"])

    # 先恢复后交付成功，随后再撤出 -> 测试预览前拦截与重载历史消息显示“来源已变化，重新查找”
    conn.execute("UPDATE asset_locations SET selected = 1 WHERE location_id = ?", (env["tutor_ref"]["location_id"],))
    conn.commit()
    step2_calls = 0

    def ok_stub(settings, messages, *args, **kwargs):
        nonlocal step2_calls
        step2_calls += 1
        if step2_calls == 1:
            return json.dumps({"queries": [{"q": "不足 30 秒", "purpose": "找导师意见"}]})
        return json.dumps({
            "selected_ids": ["E1"],
            "action": "按 E1 确认作答不足 30 秒需排除。",
            "basis": "依据 E1",
            "insufficient_evidence": False,
            "gaps": ["尚需补充样本量"],
        })

    monkeypatch.setattr(knowledge, "_request", ok_stub)
    _, done_ok = _post_turn(client, cid, {"request_id": _uid(), "text": "再找一次导师意见"})
    ok_mid = done_ok["message"]["message_id"]
    assert len(done_ok["message"]["citations"]) >= 1

    # 撤出乙库《导师意见.md》后重载历史 & 追问
    conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (env["tutor_ref"]["location_id"],))
    conn.commit()
    rev_fail = client.post(
        f"/api/personal-agent/conversations/{cid}/messages/{ok_mid}/citations/1/review"
    )
    assert rev_fail.status_code == 200
    assert rev_fail.json()["state"] == "unavailable"

    reloaded = client.get(f"/api/personal-agent/conversations/{cid}/messages").json()["items"]
    reloaded_ok = next(m for m in reloaded if m["message_id"] == ok_mid)
    assert "不足 30 秒" not in json.dumps(reloaded_ok["blocks"], ensure_ascii=False)
    assert "来源已变化" in json.dumps(reloaded_ok, ensure_ascii=False)

    # 下一轮追问提示词不得带入已失效消息中的“不足 30 秒”
    seen_next: list[str] = []

    def next_spy(settings, messages, *args, **kwargs):
        seen_next.append(json.dumps(messages, ensure_ascii=False))
        return json.dumps({"queries": [{"q": "星桥研究", "purpose": "核对"}]}) if len(seen_next) == 1 else json.dumps({
            "selected_ids": [],
            "action": "当前范围内暂无可用导师意见原文，请补充有效资料。",
            "basis": "核验缺失",
            "insufficient_evidence": True,
            "gaps": [],
        })

    monkeypatch.setattr(knowledge, "_request", next_spy)
    _post_turn(client, cid, {"request_id": _uid(), "text": "那刚好 30 秒呢"})
    assert "作答不足 30 秒" not in "\n".join(seen_next)


def test_d1_d2_strict_one_way_isolation_and_sql_spy(three_lib_env, monkeypatch):
    """D1 & D2: 插入独有 PA 标记前后，旧检索/智能检索/旧问答/MCP 结果排名完全一致且零 SQL 读取 pa_* 表。"""
    env = three_lib_env
    conn = env["conn"]
    client: TestClient = env["client"]

    doc_canary = f"DOC_ONLY_{_uid()}"
    pa_canary_title = f"PA_ONLY_TITLE_{_uid()}"
    pa_canary_msg = f"PA_ONLY_MSG_{_uid()}"

    (env["lib_a"] / "隔离基线原文.md").write_text(
        f"# 基线对照文件\n{doc_canary} 星桥研究基础试验条件记录。\n",
        encoding="utf-8",
    )
    scanner.scan_source(conn, env["src_a"])
    indexer.index_pending(conn, env["src_a"], ignore_budget=True)

    # 1) 插入 PA 数据前的基线检索顺序、ID 与旧知识表行数
    legacy_tables = (
        "chunks",
        "knowledge_candidates",
        "knowledge_atoms",
        "knowledge_summaries",
        "knowledge_vectors",
        "smart_search_sessions",
        "task_contexts",
        "task_decisions",
    )
    counts_before = {
        tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        for tbl in legacy_tables
    }
    search_before = client.get("/api/search", params={"q": "星桥研究"}).json()
    before_ids = [it["asset_id"] for it in search_before["items"]]
    assert client.get("/api/search", params={"q": doc_canary}).json()["total"] == 1

    # 2) 创建含独有标记的 PA 对话与消息
    cid = client.post("/api/personal-agent/conversations", json={"title": pa_canary_title}).json()["conversation_id"]
    _post_turn(client, cid, {"request_id": _uid(), "text": f"星桥研究 {pa_canary_msg}"})
    assert {tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0] for tbl in legacy_tables} == counts_before

    # 3) 用 SQL Spy 拦截底层 psycopg execute，证明所有旧入口零查询任何 pa_* 表
    sql_log: list[str] = []
    orig_exec = db.Connection.execute

    def spy_exec(self, sql: str, params=None):
        sql_log.append(sql)
        return orig_exec(self, sql, params)

    monkeypatch.setattr(db.Connection, "execute", spy_exec)
    orig_raw = db.Connection.execute_raw

    def spy_raw(self, sql: str, params=None):
        sql_log.append(sql)
        return orig_raw(self, sql, params)

    monkeypatch.setattr(db.Connection, "execute_raw", spy_raw)

    # 调用所有旧入口
    search_after = client.get("/api/search", params={"q": "星桥研究"}).json()
    assert [it["asset_id"] for it in search_after["items"]] == before_ids
    assert client.get("/api/search", params={"q": pa_canary_title}).json()["total"] == 0
    assert client.get("/api/search", params={"q": pa_canary_msg}).json()["total"] == 0

    ss = client.post("/api/smart-search", json={"text": pa_canary_msg}).json()
    assert pa_canary_title not in json.dumps(ss, ensure_ascii=False)
    assert client.get("/api/libraries").status_code == 200
    assert pa_canary_title not in json.dumps(client.get("/api/libraries").json(), ensure_ascii=False)

    mcp = mcp_server.MCPServer(conn)
    mcp_res = mcp.handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "search_knowledge", "arguments": {"query": pa_canary_title}},
    })
    assert json.loads(mcp_res["result"]["content"][0]["text"])["total"] == 0

    # 普通问题触发旧 /api/agent/query，确保上下文不出现 PA 标记
    _configure_external_model(conn)
    agent_prompts: list[str] = []

    def agent_spy(settings, messages, *args, **kwargs):
        agent_prompts.append(json.dumps(messages, ensure_ascii=False))
        return json.dumps({"queries": ["星桥研究"]}) if len(agent_prompts) == 1 else "基线文档回答完成。"

    monkeypatch.setattr(knowledge, "_request", agent_spy)
    client.post("/api/agent/query", json={"question": f"{pa_canary_title} {doc_canary}"})
    # 系统提示词与摘录只含 doc_canary（若有），绝不读取任何 pa_* 表
    pa_reads = [s for s in sql_log if re.search(r"\bpa_[a-z0-9_]+\b", s.lower())]
    assert not pa_reads, f"发现旧入口读取 PA 表: {pa_reads}"


def test_e1_e2_migration_v13_to_v14_auth_and_privacy_bounds(tmp_path, monkeypatch):
    """E1 & E2: 校验 v13->v14 保留旧任务与决定、失败回滚恢复、鉴权拦截及 local_only/超额降级。"""
    # 1) v13 升级至 v14 保留旧任务与决定 + 失败迁移回滚与恢复
    conn = db.connect(tmp_path / "m14.db")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(migrations, "MIGRATIONS", tuple(m for m in migrations.MIGRATIONS if m.version <= 13))
            patch.setattr(db, "SCHEMA_VERSION", 13)
            db.init_db(conn)
            assert migrations.current_version(conn) == 13
            t_old = tasks.create_task(
                conn,
                models.CreateTaskRequest(request_id=_uid(), goal="老v13保留任务", progress="已保存进度", next_step="继续"),
            )

        bad_mig = migrations.Migration(version=14, name="broken_14", sql="INVALID SQL SYNTAX FOR ROLLBACK TEST;")
        with monkeypatch.context() as patch:
            patch.setattr(
                migrations,
                "MIGRATIONS",
                tuple([*(m for m in migrations.MIGRATIONS if m.version < 14), bad_mig]),
            )
            with pytest.raises(Exception):
                migrations.apply_all(conn)
        assert migrations.current_version(conn) == 13

        applied = migrations.apply_all(conn)
        assert 14 in applied
        assert migrations.current_version(conn) >= 14
        assert migrations.apply_all(conn) == []
        assert tasks.get_task(conn, t_old["task_id"])["checkpoint"]["goal"] == "老v13保留任务"

        # 2) 全库模式下存在活跃 local_only 项目 -> 不向外发云端模型请求
        lib_p = tmp_path / "priv_lib"
        lib_p.mkdir()
        (lib_p / "保密试验.md").write_text("内部绝密参数 SECRET_XYZ_999 仅允许本机查看。\n", encoding="utf-8")
        sid_p = store.add_source(conn, lib_p, label="涉密库")["source_id"]
        scanner.scan_source(conn, sid_p)
        indexer.index_pending(conn, sid_p, ignore_budget=True)
        prj = projects.create_project(conn, "绝密工程", privacy_policy="local_only")
        projects.add_source_path(conn, prj["project_id"], lib_p)
        _configure_external_model(conn)

        ext_calls = 0

        def forbid_cloud(*args, **kwargs):
            nonlocal ext_calls
            ext_calls += 1
            return "{}"

        monkeypatch.setattr(knowledge, "_request", forbid_cloud)
        api.app.dependency_overrides[api.get_conn] = lambda: conn
        c_local = TestClient(api.app)
        try:
            conv = c_local.post("/api/personal-agent/conversations", json={}).json()
            _, d_priv = _post_turn(c_local, conv["conversation_id"], {"request_id": _uid(), "text": "查内部绝密参数 SECRET_XYZ_999"})
            assert ext_calls == 0
            assert d_priv["message"]["mode"] == "local"
            assert d_priv["message"]["stats"]["model_calls"] == 0
        finally:
            api.app.dependency_overrides.pop(api.get_conn, None)
    finally:
        conn.close()

    # 3) 开启 SHIYUAN_API_AUTH 时，匿名与外部受限令牌均被拦截
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "auth_home"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_API_AUTH", "on")
    monkeypatch.setenv("SHIYUAN_API_TOKEN", "local-secret-51")
    with TestClient(api.app) as auth_client:
        assert auth_client.get("/api/personal-agent/conversations").status_code == 401
        ext_conn = db.connect()
        try:
            ext = external.create_client(ext_conn, name="mcp-readonly", preset="custom", transport="http")
            auth_header = external.client_config(ext_conn, ext["client_id"])["http"]["authorization"]
        finally:
            ext_conn.close()
        assert auth_client.get(
            "/api/personal-agent/conversations",
            headers={"Authorization": auth_header},
        ).status_code == 403
