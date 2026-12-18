"""Personal Agent（Beta 5.4A 前置）第 5 节语义误判回归：动作反转、指标范围、适用对象、对照组与撤销重核。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from shiyuan import indexer, scanner
from shiyuan.personal_agent import rule_matcher
from test_personal_agent_maintenance import _parse_sse, _uid, maint_env  # noqa: F401

BASE = "/api/personal-agent"
TRACKED_TEXT = "# 导师组会意见 星桥研究规则：作答时间不足 30 秒的样本排除"


def _chunks(text: str, heading: str = "# 导师组会意见") -> list[dict[str, Any]]:
    return [
        {
            "chunk_id": "chk_s5",
            "ordinal": 0,
            "page": 1,
            "sheet": None,
            "char_start": 0,
            "char_end": 400,
            "text": f"{heading}\n{text}",
        }
    ]


def _match(text: str, heading: str = "# 导师组会意见") -> rule_matcher.RuleMatchResult:
    tracked = rule_matcher.parse_rule_clause(TRACKED_TEXT, doc_name="导师意见.md")
    assert tracked is not None
    cands, ok = rule_matcher.extract_rules_from_chunks(_chunks(text, heading), doc_name="导师意见.md")
    return rule_matcher.match_tracked_rule(tracked, cands, scan_complete=ok)


def test_s5_negation_scope_metric_strictness_and_object_identity():
    """四个语义误判用例的纯函数判定：反转退出当前事实、数值+动作交用户、指标范围暂缓、对照组照常。"""
    tracked = rule_matcher.parse_rule_clause(TRACKED_TEXT, doc_name="导师意见.md")
    assert tracked is not None
    assert (tracked.action_group, tracked.action_negated, tracked.applies_to) == ("exclude", False, "样本")

    # 1. “不再排除”：动作反转，不得把相反的新引用挂在旧结论下
    reversed_same = _match("星桥研究规则：作答时间不足 30 秒的样本不再排除。")
    assert reversed_same.outcome == "insufficient_evidence"
    assert reversed_same.reason == "action_reversed"
    assert reversed_same.matched is None
    cand = reversed_same.candidates[0]
    assert "不再排除" in cand["rule_text"]

    # 2. “不排除”且 30 -> 45：数值与动作同时变化，交由用户复核，并说明数值也变了
    reversed_value = _match("星桥研究规则：作答时间不足 45 秒的样本不排除。")
    assert reversed_value.outcome == "insufficient_evidence"
    assert reversed_value.reason == "action_reversed"
    assert "30" in reversed_value.explanation and "45" in reversed_value.explanation

    # 3. “首题作答时间”：指标范围改变（子串包含不再视为同一指标），保留历史、暂缓自动更新
    scope_changed = _match("星桥研究规则：首题作答时间不足 5 秒的样本排除。")
    assert scope_changed.outcome == "insufficient_evidence"
    assert scope_changed.reason == "metric_scope_changed"
    scope_cands, _ = rule_matcher.extract_rules_from_chunks(_chunks("星桥研究规则：首题作答时间不足 5 秒的样本排除。"))
    assert scope_cands[0].metric_qualifier == "首题作答"
    assert rule_matcher._metric_compatible(tracked, scope_cands[0]) is False  # noqa: SLF001

    # 4. 对照组：只把 30 秒调为 50 秒，限定条件完全一致 -> 按现有维护设置处理（唯一匹配）
    control = _match("星桥研究规则：作答时间不足 50 秒的样本排除。")
    assert control.outcome == "unique_update"
    assert control.matched is not None and control.matched.value_text == "50"

    # 对照组附加：同值同动作只刷新引用（unchanged），但适用对象或组别变化时不得判为 unchanged
    assert _match("星桥研究规则：作答时间不足 30 秒的样本排除。").outcome == "unchanged"
    assert _match("星桥研究规则：作答时间不足 30 秒的样本予以排除。").outcome == "unchanged"
    obj_changed = _match("星桥研究规则：作答时间不足 30 秒的受试者排除。")
    assert obj_changed.outcome == "insufficient_evidence" and obj_changed.reason == "object_changed"
    cohort = _match("星桥研究规则：作答时间不足 30 秒的样本排除。", heading="## 第二轮对照组")
    assert cohort.outcome == "insufficient_evidence" and cohort.reason == "cohort_mismatch"


def test_s5_negation_scope_variants():
    """否定只作用于紧邻的动词：“不排除 X”是保留，“X 不保留”是排除，“X 排除并保留其余”不自动改写。"""
    def _parse(text: str) -> rule_matcher.ParsedRule:
        cands, ok = rule_matcher.extract_rules_from_chunks(_chunks(text), doc_name="导师意见.md")
        assert ok and len(cands) == 1
        return cands[0]

    verb_before = _parse("星桥研究规则：排除作答时间不足 30 秒的样本。")
    assert (verb_before.action_group, verb_before.metric_qualifier, verb_before.applies_to) == ("exclude", "作答", "样本")
    negated_before = _parse("星桥研究规则：不排除作答时间不足 30 秒的样本。")
    assert (negated_before.action_group, negated_before.action_negated, negated_before.metric_qualifier) == ("keep", True, "作答")
    assert _match("星桥研究规则：不排除作答时间不足 30 秒的样本。").reason == "action_reversed"

    negated_keep = _parse("星桥研究规则：作答时间不足 30 秒的样本不保留。")
    assert (negated_keep.action_group, negated_keep.action_negated) == ("exclude", True)
    assert _match("星桥研究规则：作答时间不足 30 秒的样本不保留。").outcome == "unchanged"

    not_valid = _parse("星桥研究规则：作答时间不足 30 秒的不算有效样本。")
    assert (not_valid.action_group, not_valid.applies_to) == ("exclude", "")

    two_verbs = _match("星桥研究规则：保留作答时间不足 30 秒的样本，排除其余样本。")
    assert two_verbs.outcome == "insufficient_evidence" and two_verbs.reason == "action_reversed"

    lexical_exclude = _parse("星桥研究规则：作答时间不足 30 秒的样本不纳入分析。")
    assert (lexical_exclude.action_group, lexical_exclude.action_negated) == ("exclude", False)

    other_project = _match("极光研究规则：作答时间不足 30 秒的样本排除。")
    assert other_project.outcome == "no_match" and other_project.reason == "no_matching_rule"

    # 用户决定常用“采用不足 30 秒排除标准”这类转述：“采用”是元动词，规则动作仍按“排除”识别
    decision = rule_matcher.parse_rule_clause(
        "用户已确认星桥研究采用不足 30 秒排除标准", doc_name="导师意见.md", allow_empty_metric=True
    )
    assert decision is not None and decision.action_group == "exclude" and decision.project_entity == "星桥研究"
    cands, ok = rule_matcher.extract_rules_from_chunks(_chunks("星桥研究规则：作答时间不足 45 秒的样本排除。"), doc_name="导师意见.md")
    res = rule_matcher.match_tracked_rule(decision, cands, scan_complete=ok)
    assert res.outcome == "unique_update" and res.matched is not None and res.matched.value_text == "45"


def _rewrite_and_reindex(env, text: str) -> str:
    conn = env["conn"]
    (env["lib_b"] / "导师意见.md").write_text(text, encoding="utf-8")
    scanner.scan_source(conn, env["src_b"])
    indexer.index_pending(conn, env["src_b"], ignore_budget=True)
    env["client"].post(f"{BASE}/maintenance/run", json={"scan_sources": True}).raise_for_status()
    row = conn.execute(
        "SELECT cv.version_id FROM content_versions cv JOIN asset_locations al ON al.asset_id = cv.asset_id"
        " WHERE al.path LIKE ? AND cv.is_current = 1",
        ("%导师意见.md",),
    ).fetchone()
    return str(row["version_id"])


def _source_versions(conn, memory_id: str) -> list[tuple[str, str, str]]:
    rows = conn.execute(
        "SELECT version_id, state, excerpt FROM pa_memory_sources WHERE memory_id = ? AND source_kind = 'document_ref'"
        " ORDER BY revision, created_at",
        (memory_id,),
    ).fetchall()
    return [(str(r["version_id"]), str(r["state"]), str(r["excerpt"])) for r in rows]


def test_s5_source_update_keeps_old_conclusion_and_history(maint_env):
    """原件改版后：反转/指标范围变化只标待复核且旧引用不迁移；对照组自动演化；撤销后重核走用户裁决。"""
    client: TestClient = maint_env["client"]
    conn = maint_env["conn"]

    conv = client.post(f"{BASE}/conversations", json={"title": "语义误判"}).json()["conversation_id"]
    _, done = _parse_sse(client.post(f"{BASE}/conversations/{conv}/turns", json={"request_id": _uid(), "text": "星桥研究的排除规则是什么？"}))
    assert done["event"] == "done"
    notes = client.get(f"{BASE}/memories?category=source_note").json()["items"]
    note = next(m for m in notes if "不足 30 秒" in m["content"])
    nid = note["memory_id"]
    srcs = _source_versions(conn, nid)
    assert len(srcs) == 1 and srcs[0][1] == "current"
    v1 = srcs[0][0]

    # v2 动作反转：旧结论退出当前事实，修订号与旧版引用保留，新版相反引用不得挂上
    v2 = _rewrite_and_reindex(maint_env, "# 导师组会意见（v2）\n星桥研究规则：作答时间不足 30 秒的样本不再排除。\n")
    detail = client.get(f"{BASE}/memories/{nid}").json()
    assert detail["status"] == "needs_review"
    assert detail["verify_reason"] == "action_reversed"
    assert detail["current_revision"] == 1 and "不足 30 秒" in detail["content"]
    srcs = _source_versions(conn, nid)
    assert [(v, s) for v, s, _ in srcs] == [(v1, "current")]
    assert v2 not in [v for v, _, _ in srcs]
    assert "不足 30 秒" in srcs[0][2]
    assert all(m["memory_id"] != nid for m in client.get(f"{BASE}/memories?status=active").json()["items"])
    actions = client.get(f"{BASE}/maintenance/actions").json()["items"]
    skipped = [a for a in actions if a["memory_id"] == nid and a["action_type"] == "skipped" and a["proposed"].get("reason") == "action_reversed"]
    assert len(skipped) == 1
    assert not [a for a in actions if a["memory_id"] == nid and a["action_type"] == "conflict"]

    # v3 指标范围改变：保留原摘记与历史版本，暂缓自动更新
    _rewrite_and_reindex(maint_env, "# 导师组会意见（v3）\n星桥研究规则：首题作答时间不足 5 秒的样本排除。\n")
    detail = client.get(f"{BASE}/memories/{nid}").json()
    assert detail["status"] == "needs_review" and detail["verify_reason"] == "metric_scope_changed"
    assert detail["current_revision"] == 1 and "不足 30 秒" in detail["content"]
    assert [(v, s) for v, s, _ in _source_versions(conn, nid)] == [(v1, "current")]

    # v4 对照组：限定条件完全一致，仅 30 -> 50，未锁定摘记按现有维护设置自动演化
    v4 = _rewrite_and_reindex(maint_env, "# 导师组会意见（v4）\n星桥研究规则：作答时间不足 50 秒的样本排除。\n")
    detail = client.get(f"{BASE}/memories/{nid}").json()
    assert detail["status"] == "active" and detail["current_revision"] == 2
    assert "不足 50 秒" in detail["content"]
    srcs = _source_versions(conn, nid)
    assert [(v, s) for v, s, _ in srcs] == [(v1, "superseded"), (v4, "current")]
    assert "不足 50 秒" in srcs[1][2]

    # 撤销自动更新 -> 用户编辑态；再改版到 60 秒时不再自动覆盖，生成冲突交用户判断
    upd = next(a for a in client.get(f"{BASE}/maintenance/actions").json()["items"] if a["memory_id"] == nid and a["action_type"] == "updated")
    client.post(f"{BASE}/maintenance/actions/{upd['action_id']}/undo").raise_for_status()
    detail = client.get(f"{BASE}/memories/{nid}").json()
    assert detail["current_revision"] == 3 and "不足 30 秒" in detail["content"]
    _rewrite_and_reindex(maint_env, "# 导师组会意见（v5）\n星桥研究规则：作答时间不足 60 秒的样本排除。\n")
    detail = client.get(f"{BASE}/memories/{nid}").json()
    assert "不足 30 秒" in detail["content"]
    conflicts = [
        a for a in client.get(f"{BASE}/maintenance/actions").json()["items"]
        if a["memory_id"] == nid and a["action_type"] == "conflict" and not a["resolved"]
    ]
    assert len(conflicts) == 1 and "不足 60 秒" in conflicts[0]["after_content"]

    # 锁定摘记：数值变化交用户；动作反转时只标待复核，不生成可“采用新版”的相反提案
    locked = client.post(
        f"{BASE}/memories",
        json={
            "category": "source_note",
            "title": "锁定-星桥规则",
            "content": "星桥研究规则：作答时间不足 30 秒的样本排除",
            "scope_type": "topic",
            "scope_topic": "星桥研究",
            "locked": True,
            "sources": [{"source_kind": "document_ref", "ref": maint_env["tutor_ref"], "doc_name": "导师意见.md", "excerpt": "不足 30 秒"}],
        },
    ).json()
    lid = locked["memory_id"]
    _rewrite_and_reindex(maint_env, "# 导师组会意见（v6）\n星桥研究规则：作答时间不足 30 秒的样本不排除。\n")
    detail = client.get(f"{BASE}/memories/{lid}").json()
    assert detail["status"] == "needs_review" and detail["verify_reason"] == "action_reversed"
    assert detail["current_revision"] == 1 and "不足 30 秒" in detail["content"]
    actions = client.get(f"{BASE}/maintenance/actions").json()["items"]
    assert not [a for a in actions if a["memory_id"] == lid and a["action_type"] == "conflict"]
    assert [a for a in actions if a["memory_id"] == lid and a["action_type"] == "skipped" and a["proposed"].get("reason") == "action_reversed"]
    # v5 的冲突提案因原件继续改版而失效，不能被采用
    stale = client.post(f"{BASE}/maintenance/actions/{conflicts[0]['action_id']}/resolve", json={"choice": "adopt_new"})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "source_version_stale"
    detail = client.get(f"{BASE}/memories/{nid}").json()
    assert "不足 30 秒" in detail["content"]
