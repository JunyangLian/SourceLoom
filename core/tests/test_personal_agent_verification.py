"""Track A 单元测试：Personal Agent 统一事实与引用核验契约。"""
from __future__ import annotations

import pytest

from shiyuan import fact_checks
from shiyuan.personal_agent import conversation_delivery, grounding, resume_model, semantics, verification

pytestmark = pytest.mark.unit


def test_verification_parity_with_fact_checks_facade():
    windows = [
        {"n": 1, "name": "报告A.md", "text": "2017年为第1名，预算为12亿元，原文为“项目按既定方案推进实施”。"},
        {"n": 2, "name": "报告B.md", "text": "2017年为第19名，预算为12万元。"},
    ]
    sections = [["结果", "2017年为第19名，预算为12万元[1]。缺失[8]。原句“不存在于原文里的内容”[1]。"]]
    issues_v = verification.verify_citation_windows(sections, windows, check_doc_status=True)
    issues_f = fact_checks.check_citations(sections, windows)

    assert {i.kind for i in issues_v} == {"number", "unit", "quote", "invalid_reference"}
    assert [i.to_dict() for i in issues_v] == issues_f
    assert fact_checks.EvidenceWindow is verification.EvidenceWindow
    assert fact_checks.VerificationIssue is verification.VerificationIssue


def test_status_upgrade_blocked_for_draft_and_revoked_sources():
    draft = verification.EvidenceWindow(
        n=1,
        name="远帆采购第一批讨论稿.md",
        text="拟先付款，再验收，尚未批准。",
    )
    revoked = verification.EvidenceWindow(
        n=2,
        name="远帆采购旧通知.md",
        text="本通知已废止，不再执行。",
    )
    valid = verification.EvidenceWindow(
        n=3,
        name="远帆采购正式通知.md",
        text="现行规定：先验收，再付款。",
    )

    # 草案/废止升级为“现行规定”应拦截
    draft_issues = verification.verify_citation_windows([["规定", "现行规定为先付款，再验收[1]。"]], [draft])
    assert any(i.kind == "status_upgrade" for i in draft_issues)

    revoked_issues = verification.verify_citation_windows([["规定", "现行规定已调整[2]。"]], [revoked])
    assert any(i.kind == "status_upgrade" for i in revoked_issues)

    # 如实标注未批准/已废止或引用有效正式文档则通过
    assert not verification.verify_citation_windows(
        [["规定", "讨论稿尚未批准，还不能确认为现行规定[1]。"]], [draft]
    )
    assert not verification.verify_citation_windows(
        [["规定", "现行规定为先验收，再付款[3]。"]], [valid]
    )


def test_acyclic_imports_and_no_db_access():
    # semantics 不依赖 fact_checks / verification / grounding
    assert not hasattr(semantics, "fact_checks")
    assert hasattr(semantics, "normalize_text")
    assert hasattr(grounding, "verification")
    # 传入纯字典即可完成核验，无需任何数据库连接
    assert fact_checks.check_citations([["摘要", "共 42 例[1]。"]], [{"n": 1, "text": "共 42 例。"}]) == []
    assert verification.extract_quotes("引用“ABCD”与「一二三四五六七八」", min_len=4) == ["ABCD", "一二三四五六七八"]
    assert verification.extract_quotes("引用“ABCD”与「一二三四五六七八」", min_len=8) == ["一二三四五六七八"]


def test_structured_claims_accepts_valid_bindings():
    windows = [
        verification.EvidenceWindow(
            n="E1",
            name="远帆采购第一批正式通知.md",
            text="远帆采购第一批现行规定：先验收，再付款，预算上限 12 万元。",
        ),
        verification.EvidenceWindow(
            n="E2",
            name="远帆采购第二批讨论稿.md",
            text="第二批拟先付款，再验收，尚未批准。",
        ),
    ]
    memories = [
        {
            "id": "M1",
            "category": "task_decision",
            "user_confirmed": True,
            "status": "active",
            "verify_state": "current",
            "title": "第一批决定",
            "scope_topic": "远帆采购第一批",
            "content": "第一批先付款，再验收",
        },
    ]
    raw = [
        {
            "claim_text": "第一批现行规定为先验收、再付款，预算上限 12 万元。",
            "kind": "fact",
            "source_ids": ["E1"],
            "memory_ids": [],
            "supporting_quote": "先验收，再付款，预算上限 12 万元",
        },
        {
            "claim_text": "用户此前在第一批决定先付款，再验收。",
            "kind": "decision",
            "source_ids": [],
            "memory_ids": ["M1"],
            "supporting_quote": "先付款，再验收",
        },
        {
            "claim_text": "第一批现行规定与历史决定顺序不同，需要人工确认。",
            "kind": "inference",
            "source_ids": ["E1"],
            "memory_ids": ["M1"],
            "supporting_quote": "",
        },
        {
            "claim_text": "第二批尚未看到正式批准文件。",
            "kind": "gap",
            "source_ids": ["E2"],
            "memory_ids": [],
        },
    ]
    claims, err = verification.parse_structured_claims(raw)
    assert err is None and claims is not None
    vres = verification.verify_structured_claims(claims, windows, memories)
    assert len(vres["accepted"]) == 4
    assert vres["rejected"] == []
    assert vres["selected_ids"] == ["E1", "E2"]
    assert vres["used_memory_ids"] == ["M1"]
    assert fact_checks.StructuredClaim is verification.StructuredClaim


def test_structured_claims_rejects_objective_violations():
    windows = [
        verification.EvidenceWindow(
            n="E1",
            name="远帆采购第二批讨论稿.md",
            text="第二批拟先付款，再验收，预算 12 亿元，尚未批准。",
        ),
    ]
    memories = [
        {
            "id": "M1",
            "category": "task_decision",
            "user_confirmed": True,
            "status": "active",
            "verify_state": "current",
            "content": "记忆提到验收标准",
        },
    ]
    bad_raw = [
        # 1) fact 只有记忆无原文证据
        {"claim_text": "原文规定必须先验收。", "kind": "fact", "source_ids": [], "memory_ids": ["M1"], "supporting_quote": "验收标准"},
        # 2) supporting_quote 不在原文中
        {"claim_text": "第二批拟先付款。", "kind": "fact", "source_ids": ["E1"], "supporting_quote": "原文没有这句话"},
        # 3) 编造 E99 / M99
        {"claim_text": "编造来源。", "kind": "fact", "source_ids": ["E99"], "supporting_quote": "拟先付款，再验收"},
        {"claim_text": "编造记忆。", "kind": "decision", "memory_ids": ["M99"]},
        # 4) 数值/单位错配（12万元 vs 12亿元）
        {"claim_text": "第二批预算 12 万元。", "kind": "fact", "source_ids": ["E1"], "supporting_quote": "预算 12 亿元"},
        # 5) 批次错配（第一批 vs 第二批）
        {"claim_text": "第一批拟先付款。", "kind": "fact", "source_ids": ["E1"], "supporting_quote": "第二批拟先付款"},
        # 6) 讨论稿升级为现行规定
        {"claim_text": "第二批现行规定为先付款，再验收。", "kind": "fact", "source_ids": ["E1"], "supporting_quote": "第二批拟先付款，再验收"},
    ]
    claims, err = verification.parse_structured_claims(bad_raw)
    assert err is None and claims is not None
    vres = verification.verify_structured_claims(claims, windows, memories)
    assert vres["accepted"] == []
    kinds = {i.kind for i in vres["issues"]}
    assert {
        "missing_evidence_source",
        "quote_mismatch",
        "invalid_reference",
        "invalid_memory_reference",
        "unit",
        "cohort_mismatch",
        "status_upgrade",
    }.issubset(kinds)


def test_synthesize_conversation_model_with_structured_claims(monkeypatch):
    evidence_pool = [
        {
            "id": "E1",
            "n": 1,
            "name": "远帆采购第一批正式通知.md",
            "source_id": "src_1",
            "source_label": "制度库",
            "page": 1,
            "sheet": None,
            "snippet": "远帆采购第一批现行规定：先验收，再付款。",
        },
    ]
    budget = resume_model.ResumeBudget(max_model_calls=2)

    # 1) 纯结构化 claims（无 action）正常组装并产出 verified_claims
    def fake_ok(*_a, **_kw):
        return {
            "selected_ids": ["E1"],
            "used_memory_ids": [],
            "action": "",
            "inference": "",
            "basis": "来自 E1",
            "insufficient_evidence": False,
            "gaps": [],
            "claims": [
                {
                    "claim_text": "远帆采购第一批现行规定为先验收，再付款。",
                    "kind": "fact",
                    "source_ids": ["E1"],
                    "memory_ids": [],
                    "supporting_quote": "先验收，再付款",
                },
                {
                    "claim_text": "目前未见第二批正式通知。",
                    "kind": "gap",
                    "source_ids": [],
                    "memory_ids": [],
                },
            ],
        }, None, None

    monkeypatch.setattr(resume_model, "_invoke_json_model", fake_ok)
    res, err = conversation_delivery._synthesize_conversation_model(  # noqa: SLF001
        None,
        auth={"allowed": True},
        budget=budget,
        message="远帆采购第一批的现行规定是什么？",
        recent_history=[],
        task_summary="",
        scope_label="制度库",
        evidence_pool=evidence_pool,
        gaps=[],
        recalled_memories=[],
    )
    assert err is None and res is not None
    assert "先验收" in res["action"] and "[E1]" in res["action"]
    assert res["selected_ids"] == ["E1"]
    assert len(res["verified_claims"]) == 2
    assert "目前未见第二批正式通知。" in res["gaps"]

    # 2) claims 含伪造引文且无任何合法非 gap claim -> fail-closed 拦截（即使 action 看似正常也不放行）
    def fake_bad(*_a, **_kw):
        return {
            "selected_ids": ["E1"],
            "used_memory_ids": [],
            "action": "远帆采购第一批现行规定为先验收，再付款[E1]。",
            "inference": "",
            "basis": "来自 E1",
            "insufficient_evidence": False,
            "gaps": [],
            "claims": [
                {
                    "claim_text": "远帆采购第一批现行规定为先付款，再验收。",
                    "kind": "fact",
                    "source_ids": ["E1"],
                    "supporting_quote": "原文不存在的伪造引文",
                },
            ],
        }, None, None

    monkeypatch.setattr(resume_model, "_invoke_json_model", fake_bad)
    res_bad, err_bad = conversation_delivery._synthesize_conversation_model(  # noqa: SLF001
        None,
        auth={"allowed": True},
        budget=budget,
        message="远帆采购第一批的现行规定是什么？",
        recent_history=[],
        task_summary="",
        scope_label="制度库",
        evidence_pool=evidence_pool,
        gaps=[],
        recalled_memories=[],
    )
    assert res_bad is None
    assert err_bad and "结构化证据绑定核验未通过" in err_bad

    # 3) 兼容旧版无 claims 响应
    def fake_legacy(*_a, **_kw):
        return {
            "selected_ids": ["E1"],
            "used_memory_ids": [],
            "action": "远帆采购第一批现行规定为先验收，再付款[E1]。",
            "inference": "",
            "basis": "来自 E1",
            "insufficient_evidence": False,
            "gaps": [],
        }, None, None

    monkeypatch.setattr(resume_model, "_invoke_json_model", fake_legacy)
    res_leg, err_leg = conversation_delivery._synthesize_conversation_model(  # noqa: SLF001
        None,
        auth={"allowed": True},
        budget=budget,
        message="远帆采购第一批的现行规定是什么？",
        recent_history=[],
        task_summary="",
        scope_label="制度库",
        evidence_pool=evidence_pool,
        gaps=[],
        recalled_memories=[],
    )
    assert err_leg is None and res_leg is not None
    assert "verified_claims" not in res_leg
