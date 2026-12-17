"""Personal Agent（Beta 3 / 3.1）两份原文确定性数值与范围对照入口。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from . import compare_extract as cx
from . import compare_rules as cr
from . import evidence
from .models import CompareRequest, PaError, RefInput, TextSpanInput

STATUS_LABELS = cr.STATUS_LABELS


def _format_requirement(cand: cx.Candidate | None) -> str | None:
    if cand is None:
        return None
    op_map = {
        ">=": "≥ ",
        ">": "> ",
        "<=": "≤ ",
        "<": "< ",
        "==": "",
        "negated": "不规定/免除 ",
    }
    unit_suffix = f" {cand.unit}" if cand.unit else ""
    if cand.operator == "range" and cand.range_high is not None:
        return f"{cand.value} ~ {cand.range_high}{unit_suffix}"
    return f"{op_map.get(cand.operator, '')}{cand.value}{unit_suffix}"


def _side_payload(
    *,
    verified: dict[str, Any],
    snippet: str,
    candidates: list[cx.Candidate],
    selected: cx.Candidate | None,
    ctx: dict[str, Any],
    version_relation: dict[str, Any] | None,
) -> dict[str, Any]:
    mspec = ctx.get("metric_spec")
    return {
        "ref": RefInput.model_validate(
            {k: verified["ref"][k] for k in RefInput.model_fields}
        ).model_dump(),
        "source_id": verified["ref"]["source_id"],
        "asset_id": verified["ref"]["asset_id"],
        "version_id": verified["saved_version_id"],
        "name": verified.get("current_name") or verified["name"],
        "page": verified.get("page"),
        "sheet": verified.get("sheet"),
        "snippet": snippet,
        "entity": ctx["entity"],
        "metric": ctx["metric"],
        "metric_id": ctx.get("metric_concept"),
        "metric_qualifier": mspec.qualifier_label if mspec else None,
        "time_scope": ctx["time_scope"],
        "sample_scope": ctx["sample_scope"],
        "version_relation": version_relation,
        "qualifiers": ctx["qualifiers"],
        "value": str(selected.value) if selected is not None else None,
        "range_high": str(selected.range_high) if (selected and selected.range_high is not None) else None,
        "unit": selected.unit if selected is not None else None,
        "unit_family": selected.unit_family if selected is not None else None,
        "operator": selected.operator if selected is not None else None,
        "negated": selected.negated if selected is not None else False,
        "requirement_display": _format_requirement(selected),
        "selected_span": cx.span_field(snippet, selected.start, selected.end) if selected is not None else None,
        "candidates": [
            {
                "quote": c.quote,
                "start": c.start,
                "end": c.end,
                "value": str(c.value),
                "range_high": str(c.range_high) if c.range_high is not None else None,
                "unit": c.unit,
                "unit_family": c.unit_family,
                "operator": c.operator,
                "negated": c.negated,
            }
            for c in candidates
        ],
    }


def _side_semantic_fp(side: dict[str, Any]) -> dict[str, Any]:
    return {
        "ref": side["ref"],
        "snippet": side["snippet"],
        "entity": side["entity"],
        "metric": side["metric"],
        "metric_id": side.get("metric_id"),
        "metric_qualifier": side.get("metric_qualifier"),
        "time_scope": side["time_scope"],
        "sample_scope": side["sample_scope"],
        "version_relation": side["version_relation"],
        "qualifiers": side["qualifiers"],
        "value": side["value"],
        "range_high": side["range_high"],
        "unit": side["unit"],
        "operator": side["operator"],
        "negated": side["negated"],
        "selected_span": side["selected_span"],
    }


def analyze_excerpts(
    left_verified: dict[str, Any],
    right_verified: dict[str, Any],
    *,
    focus: str,
    left_span: TextSpanInput | None = None,
    right_span: TextSpanInput | None = None,
    task_id: str = "",
    revision: int = 1,
    checked_at: str = "",
) -> dict[str, Any]:
    """基于两段已核验摘录执行：1) 保护区与时间全扫描 2) 抽数 3) 选数 4) 居中语境绑定 5) 可比性及约束判定。"""
    l_snip = left_verified.get("snippet") or ""
    r_snip = right_verified.get("snippet") or ""

    l_excluded, l_times = cx.extract_protected_and_time_spans(l_snip)
    r_excluded, r_times = cx.extract_protected_and_time_spans(r_snip)

    l_cands = cx.extract_candidates(l_snip, l_excluded)
    r_cands = cx.extract_candidates(r_snip, r_excluded)

    l_sel, l_ambig, l_focus_bad = cx.select_candidate(l_snip, l_cands, focus, left_span)
    r_sel, r_ambig, r_focus_bad = cx.select_candidate(r_snip, r_cands, focus, right_span)

    l_ctx = cx.bind_context_for_side(
        l_snip, focus=focus, cand=l_sel, all_cands=l_cands, time_spans=l_times
    )
    r_ctx = cx.bind_context_for_side(
        r_snip, focus=focus, cand=r_sel, all_cands=r_cands, time_spans=r_times
    )

    l_ver_rel = cr.extract_version_relation(
        l_snip,
        sent_start=l_sel.sentence_start if l_sel else None,
        sent_end=l_sel.sentence_end if l_sel else None,
    )
    r_ver_rel = cr.extract_version_relation(
        r_snip,
        sent_start=r_sel.sentence_start if r_sel else None,
        sent_end=r_sel.sentence_end if r_sel else None,
    )

    same_asset = left_verified["ref"]["asset_id"] == right_verified["ref"]["asset_id"]
    assessment = cr.evaluate_comparison(
        focus=focus,
        l_sel=l_sel,
        r_sel=r_sel,
        l_ambiguous=l_ambig,
        r_ambiguous=r_ambig,
        l_focus_mismatch=l_focus_bad,
        r_focus_mismatch=r_focus_bad,
        l_ctx=l_ctx,
        r_ctx=r_ctx,
        l_ver_rel=l_ver_rel,
        r_ver_rel=r_ver_rel,
        same_asset=same_asset,
        l_cand_count=len(l_cands),
        r_cand_count=len(r_cands),
    )

    left_side = _side_payload(
        verified=left_verified,
        snippet=l_snip,
        candidates=l_cands,
        selected=l_sel,
        ctx=l_ctx,
        version_relation=l_ver_rel,
    )
    right_side = _side_payload(
        verified=right_verified,
        snippet=r_snip,
        candidates=r_cands,
        selected=r_sel,
        ctx=r_ctx,
        version_relation=r_ver_rel,
    )

    fp_payload = {
        "task_id": task_id,
        "revision": revision,
        "focus": focus,
        "left_span": left_span.model_dump() if left_span else None,
        "right_span": right_span.model_dump() if right_span else None,
        "left": _side_semantic_fp(left_side),
        "right": _side_semantic_fp(right_side),
        "assessment": {
            "status": assessment["status"],
            "reason_code": assessment["reason_code"],
            "summary": assessment["summary"],
            "observations": assessment["observations"],
            "uncertainties": assessment["uncertainties"],
            "next_action": assessment["next_action"],
        },
    }
    assessment["fingerprint"] = hashlib.sha256(
        json.dumps(fp_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return {
        "task_id": task_id,
        "revision": revision,
        "focus": focus,
        "checked_at": checked_at,
        "span_base": "normalized_snippet",
        "same_source": same_asset,
        "left": left_side,
        "right": right_side,
        "assessment": assessment,
    }


def compare_references(conn, req: CompareRequest) -> dict[str, Any]:
    """在单次只读快照内核对检查点归属并对比两份当前有效摘录，绝不修改数据库。"""
    with evidence.readonly_snapshot(conn):
        task_row = conn.execute(
            "SELECT task_id, source_id, revision FROM pa_tasks WHERE task_id = ?",
            (req.task_id,),
        ).fetchone()
        if task_row is None:
            raise PaError(404, "task_not_found", "任务不存在或已删除")

        current_rev = int(task_row["revision"])
        if current_rev != req.base_revision:
            raise PaError(
                409,
                "revision_conflict",
                "任务已更新，请重新加载当前检查点后再对照。",
                {"current_revision": current_rev},
            )

        _, scope_issue = evidence.resolve_scope(conn, task_row["source_id"])
        if scope_issue is not None:
            raise PaError(409, "scope_unavailable", scope_issue["message"], {"scope_issue": scope_issue})

        cp_row = conn.execute(
            "SELECT evidence_refs FROM pa_checkpoints WHERE task_id = ? AND revision = ?",
            (req.task_id, current_rev),
        ).fetchone()
        if cp_row is None:
            raise PaError(404, "task_not_found", "任务检查点不存在")

        saved_by_key = {
            evidence.ref_identity(item): dict(item)
            for item in list(cp_row["evidence_refs"] or [])
        }
        left_key = evidence.ref_identity(req.left_ref.model_dump())
        right_key = evidence.ref_identity(req.right_ref.model_dump())
        if left_key not in saved_by_key or right_key not in saved_by_key:
            raise PaError(
                409,
                "reference_not_in_checkpoint",
                "所选依据尚未保存到当前检查点，请先点击「保存进度」再对照。",
            )

        verified = evidence.verify_references(
            conn,
            [saved_by_key[left_key], saved_by_key[right_key]],
            task_row["source_id"],
        )
        left_item, right_item = verified["items"]
        if (
            left_item["state"] != "current"
            or right_item["state"] != "current"
            or not left_item.get("snippet")
            or not right_item.get("snippet")
        ):
            raise PaError(
                409,
                "reference_changed",
                "所选依据已变化、待确认或不可读取，请先在任务内处理依据状态后再对照。",
                {
                    "left_state": left_item["state"],
                    "right_state": right_item["state"],
                },
            )

        return analyze_excerpts(
            left_item,
            right_item,
            focus=req.focus,
            left_span=req.left_span,
            right_span=req.right_span,
            task_id=req.task_id,
            revision=current_rev,
            checked_at=verified["checked_at"],
        )
