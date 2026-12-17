"""Personal Agent（Beta 4）双方案硬约束确定性计算与缺口识别纯函数引擎。"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import compare_extract as cx
from . import compare_rules as cr
from .models import PaError, TextSpanInput

RULE_VERSION = "beta4.1.v1"

CELL_STATUS_LABELS = {
    "pass": "满足",
    "fail": "不满足",
    "needs_verify": "待核实",
}

TAX_LABELS = {
    "included": "含税",
    "excluded": "未税",
    "unspecified": "未注明含税口径",
}

_SCOPE_LABELS = {
    "per_unit": "单套/每套",
    "batch_total": "整批/合计",
}

_APPROX_RE = re.compile(r"(?:大约|大概|左右|上下|预计|估算|预估|估计|约(?=\s*[+\-\u2212\uff0d]?\d))")

_START_EVENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("签约后", re.compile(r"(?:签约后|签订合同后|合同签订后|合同签署后|签署后)")),
    ("合同生效后", re.compile(r"(?:合同生效后|协议生效后|生效后)")),
    ("收到预付款后", re.compile(r"(?:收到预付款后|预付款到账后|首付款后|付款后)")),
    ("发货后", re.compile(r"(?:发货后|出库后|发运后)")),
    ("中标后", re.compile(r"(?:中标后)")),
    ("到货后", re.compile(r"(?:到货后)")),
    ("验收后", re.compile(r"(?:验收后|初验后|终验后)")),
    ("开工后", re.compile(r"(?:开工后|进场后)")),
    ("下单后", re.compile(r"(?:下单后|订货后)")),
)

_END_EVENT_SPECS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("arrival", "到货", re.compile(r"(?:货到现场|交付到场|到货|交货|送达|运抵)(?!后)")),
    ("shipment", "发货", re.compile(r"(?:出厂发货|发货|发运|出库|启运)(?!后)")),
    ("design", "完成设计", re.compile(r"(?:完成设计|出具设计方案|设计完成|设计定稿|提交设计)")),
    ("installation", "完成安装", re.compile(r"(?:完成安装调试|完成安装|安装调试完成|安装完成|安装就位|现场安装)")),
    ("commissioning", "完成联调", re.compile(r"(?:完成联调|联调完成|完成调试|调试完成|联调测试)")),
    ("acceptance", "完成验收", re.compile(r"(?:完成验收|通过验收|竣工验收|初验完成|终验完成|验收完成)(?!后)")),
    ("invoicing", "开具发票", re.compile(r"(?:开具发票|出具发票|提供发票|开票)")),
    ("payment", "付款", re.compile(r"(?:支付款项|结算付款|付款|回款)(?!后)")),
    ("training", "现场培训", re.compile(r"(?:现场培训|操作培训|技术培训|人员培训|培训)")),
    ("response", "响应", re.compile(r"(?:到达现场响应|响应|回复)")),
    ("repair", "修复恢复", re.compile(r"(?:故障修复|修复完成|恢复运行|恢复服务)")),
)

_DURATION_ACTIVITY_SPECS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("continuous_runtime", "连续运行", re.compile(r"(?:连续运行|连续工作|不间断运行|持续运行|稳定运行)")),
    ("training_duration", "培训", re.compile(r"(?:现场培训|操作培训|技术培训|人员培训|集中培训|培训)")),
    ("maintenance_duration", "维护/保养", re.compile(r"(?:现场维护|例行维护|停机维护|保养|巡检)")),
    ("warranty_period", "质保期", re.compile(r"(?:质保期|保修期|维保期|免费保修)")),
    ("response_time", "响应时间", re.compile(r"(?:响应时长|响应时间|响应延迟|接口延迟|延迟时间|到场响应)")),
    ("downtime", "停机/恢复时间", re.compile(r"(?:故障恢复|停机时间|停机时长|恢复时间|中断时间|宕机时间)")),
    ("acceptance_duration", "验收/测试时长", re.compile(r"(?:验收时长|验收时间|测试时长|试验时长|试运行)")),
    ("runtime_general", "一般运行时长", re.compile(r"(?:运行时长|运行时间|工作时长|工作时间)")),
    ("delivery_cycle", "交付/实施周期", re.compile(r"(?:到货|交货|发货|安装|设计|联调|调试|施工|开票|付款|交付|工期|竣工|完工)")),
)

_SPECIFIC_DURATION_METRIC_IDS = frozenset(
    {
        "continuous_runtime",
        "response_time",
        "downtime",
        "warranty_period",
        "acceptance_duration",
        "runtime_general",
    }
)

_PER_UNIT_RE = re.compile(r"(?:每套|单套|每台|单台|每件|单件|单套价格|单价)")
_BATCH_TOTAL_RE = re.compile(r"(?:全套|整批|总套数|全部合计|合计总价|整单|整体|打包总价|共\s*\d+\s*[套台件])")
_NON_BINDING_RE = re.compile(
    r"(?:仅为参考价|仅供参考使用|仅供参考|(?<!非)参考报价|(?<!非)参考价|指导价|估算价|测算价|意向价|暂定价|暂估价|预估价|概算价"
    r"|不作为正式报价|非正式报价|不构成正式承诺|不具约束力|不作为合同依据|最终以正式报价为准|最终以合同为准|待正式确认|草稿报价)"
)

_OP_SYMBOL = {
    "<=": "≤",
    "<": "<",
    ">=": "≥",
    ">": ">",
    "==": "=",
    "range": "~",
}


def _fmt_dec(d: Decimal) -> str:
    return cr._format_decimal_plain(d)  # noqa: SLF001


def _parse_dec(raw: str) -> Decimal:
    return Decimal(raw.replace(",", "").replace("\u2212", "-").replace("\uff0d", "-"))


def _domain_for_kind(kind: str) -> str:
    return "currency" if kind == "amount" else "time"


def _constraint_spec(c: dict[str, Any]) -> dict[str, Any]:
    unit = c["unit"].strip()
    _, fam, canon_unit, mult = cx._UNIT_LOOKUP[unit]  # noqa: SLF001
    v_lo = _parse_dec(c["value"])
    v_hi = _parse_dec(c["range_high"]) if c.get("range_high") is not None else None
    op = c["operator"]
    if op == "range" and v_hi is not None:
        r_iv = (min(v_lo, v_hi) * mult, True, max(v_lo, v_hi) * mult, True)
    elif op == "<=":
        r_iv = (None, False, v_lo * mult, True)
    elif op == "<":
        r_iv = (None, False, v_lo * mult, False)
    elif op == ">=":
        r_iv = (v_lo * mult, True, None, False)
    elif op == ">":
        r_iv = (v_lo * mult, False, None, False)
    else:
        r_iv = (v_lo * mult, True, v_lo * mult, True)

    matched_specs = cx._match_maximal_metric_specs(c["name"], 0)  # noqa: SLF001
    metric_spec = matched_specs[0][3] if matched_specs else None

    if op == "range" and c.get("range_high") is not None:
        display = f"{c['value']} ~ {c['range_high']} {unit}"
    else:
        sym = _OP_SYMBOL.get(op, "")
        display = f"{sym} {c['value']} {unit}".strip()

    return {
        **c,
        "unit": unit,
        "unit_family": fam,
        "canonical_unit": canon_unit,
        "unit_multiplier": mult,
        "interval": r_iv,
        "display": display,
        "metric_spec": metric_spec,
    }


def _cand_payload(c: cx.Candidate) -> dict[str, Any]:
    return {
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


def _normalize_start_event(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    s = raw.strip()
    for label, pat in _START_EVENT_PATTERNS:
        if pat.search(s):
            return label
    return s


def _mask_start_events(text_seg: str) -> str:
    masked = text_seg
    for _, pat in _START_EVENT_PATTERNS:
        masked = pat.sub(lambda m: " " * (m.end() - m.start()), masked)
    return masked


def _extract_start_event(
    text: str,
    cand: cx.Candidate,
    all_cands: list[cx.Candidate],
) -> dict[str, Any] | None:
    regions = cx._context_regions(text, cand, all_cands)  # noqa: SLF001
    for rs, re_ in regions:
        seg = text[rs:re_]
        hits: list[tuple[int, int, str]] = []
        for label, pat in _START_EVENT_PATTERNS:
            for m in pat.finditer(seg):
                hits.append((rs + m.start(), rs + m.end(), label))
        if hits:
            hits.sort(key=lambda h: (abs(cand.number_start - h[1]), h[0]))
            s, e, label = hits[0]
            return cx.span_field(text, s, e, label)
    return None


def _extract_constraint_end_event(name: str) -> tuple[str, str] | None:
    masked = _mask_start_events(name.strip())
    for event_id, label, pat in _END_EVENT_SPECS:
        if pat.search(masked):
            return event_id, label
    return None


def _extract_end_event(
    text: str,
    cand: cx.Candidate,
    all_cands: list[cx.Candidate],
) -> tuple[str, str] | None:
    regions = cx._context_regions(text, cand, all_cands)  # noqa: SLF001
    for rs, re_ in regions:
        masked = _mask_start_events(text[rs:re_])
        after_hits: list[tuple[int, str, str]] = []
        before_hits: list[tuple[int, str, str]] = []
        for event_id, label, pat in _END_EVENT_SPECS:
            for m in pat.finditer(masked):
                abs_s = rs + m.start()
                abs_e = rs + m.end()
                if abs_s >= cand.number_start:
                    after_hits.append((abs_s - cand.number_end, event_id, label))
                else:
                    before_hits.append((cand.number_start - abs_e, event_id, label))
        if after_hits:
            after_hits.sort(key=lambda x: x[0])
            _, eid, lbl = after_hits[0]
            return eid, lbl
        if before_hits:
            before_hits.sort(key=lambda x: x[0])
            _, eid, lbl = before_hits[0]
            return eid, lbl
    return None


def _extract_duration_activity(
    text: str,
    cand: cx.Candidate | None,
    all_cands: list[cx.Candidate],
) -> tuple[str, str] | None:
    regions = cx._context_regions(text, cand, all_cands) if cand is not None else [(0, len(text))]  # noqa: SLF001
    for rs, re_ in regions:
        seg = text[rs:re_]
        hits: list[tuple[int, int, str, str]] = []
        for act_id, label, pat in _DURATION_ACTIVITY_SPECS:
            for m in pat.finditer(seg):
                abs_s = rs + m.start()
                abs_e = rs + m.end()
                dist = abs(cand.number_start - abs_e) if cand is not None else abs_s
                hits.append((dist, -(abs_e - abs_s), act_id, label))
        if hits:
            hits.sort()
            _, _, act_id, label = hits[0]
            return act_id, label
    return None


def _extract_duration_activity_from_name(name: str) -> tuple[str, str] | None:
    s = name.strip()
    for act_id, label, pat in _DURATION_ACTIVITY_SPECS:
        if pat.search(s):
            return act_id, label
    return None


def _extract_quantity_scope(
    text: str,
    cand: cx.Candidate,
    all_cands: list[cx.Candidate],
) -> str | None:
    regions = cx._context_regions(text, cand, all_cands)  # noqa: SLF001
    for rs, re_ in regions:
        seg = text[rs:re_]
        if _PER_UNIT_RE.search(seg):
            return "per_unit"
        if _BATCH_TOTAL_RE.search(seg):
            return "batch_total"
    return None


def _parse_scope_note(scope_note: str | None) -> str | None:
    s = (scope_note or "").strip()
    if not s:
        return None
    if any(k in s for k in ("每套", "单套", "每台", "单台", "每件", "单件")):
        return "per_unit"
    if any(k in s for k in ("整批", "全套", "总套数", "全部合计", "合计", "整单", "整体")):
        return "batch_total"
    return None


def _extract_non_binding_qualifier(
    text: str,
    cand: cx.Candidate,
    all_cands: list[cx.Candidate],
) -> str | None:
    regions = cx._context_regions(text, cand, all_cands)  # noqa: SLF001
    for rs, re_ in regions:
        seg = text[rs:re_]
        m = _NON_BINDING_RE.search(seg)
        if m:
            return m.group(0)
    return None


def _interval_contains(
    req_iv: tuple[Decimal | None, bool, Decimal | None, bool],
    val_iv: tuple[Decimal | None, bool, Decimal | None, bool],
) -> bool:
    r_lo, r_lo_inc, r_hi, r_hi_inc = req_iv
    v_lo, v_lo_inc, v_hi, v_hi_inc = val_iv

    # 空集或倒置区间不得视为通过
    if v_lo is not None and v_hi is not None:
        if v_lo > v_hi or (v_lo == v_hi and not (v_lo_inc and v_hi_inc)):
            return False

    if r_lo is not None:
        if v_lo is None:
            return False
        if v_lo < r_lo:
            return False
        if v_lo == r_lo and v_lo_inc and not r_lo_inc:
            return False

    if r_hi is not None:
        if v_hi is None:
            return False
        if v_hi > r_hi:
            return False
        if v_hi == r_hi and v_hi_inc and not r_hi_inc:
            return False

    return True


def _format_candidate_value(cand: cx.Candidate, c_spec: dict[str, Any]) -> str:
    u_str = f" {cand.unit}" if cand.unit else ""
    if cand.operator == "range" and cand.range_high is not None:
        base = f"{_fmt_dec(cand.value)} ~ {_fmt_dec(cand.range_high)}{u_str}"
    else:
        prefix = ""
        if cand.operator in ("<=", "<", ">=", ">"):
            prefix = _OP_SYMBOL[cand.operator] + " "
        base = f"{prefix}{_fmt_dec(cand.value)}{u_str}"

    if cand.unit and cand.unit != c_spec["unit"] and cand.unit_family == c_spec["unit_family"]:
        mult = c_spec["unit_multiplier"]
        if cand.operator == "range" and cand.range_high is not None:
            c_lo = _fmt_dec(cand.canonical_value / mult)
            c_hi = _fmt_dec(cand.canonical_high / mult)  # type: ignore[operator]
            return f"{base}（= {c_lo} ~ {c_hi} {c_spec['unit']}）"
        c_val = _fmt_dec(cand.canonical_value / mult)
        return f"{base}（= {c_val} {c_spec['unit']}）"
    return base


def _describe_fail(cand: cx.Candidate, c_spec: dict[str, Any]) -> str:
    mult = c_spec["unit_multiplier"]
    req_lo, req_lo_inc, req_hi, req_hi_inc = c_spec["interval"]
    v_lo, v_lo_inc, v_hi, v_hi_inc = cr._to_interval(cand)  # noqa: SLF001
    val_label = _format_candidate_value(cand, c_spec)

    if req_hi is not None and v_lo is not None:
        if v_lo > req_hi:
            delta = _fmt_dec((v_lo - req_hi) / mult)
            return f"{val_label} 超过上限 {c_spec['display']}，超出 {delta} {c_spec['unit']}。"
        if v_lo == req_hi and v_lo_inc and not req_hi_inc:
            return f"{val_label} 处于上限边界，不满足严格条件 {c_spec['display']}。"

    if req_lo is not None and v_hi is not None:
        if v_hi < req_lo:
            delta = _fmt_dec((req_lo - v_hi) / mult)
            return f"{val_label} 低于下限 {c_spec['display']}，相差 {delta} {c_spec['unit']}。"
        if v_hi == req_lo and v_hi_inc and not req_lo_inc:
            return f"{val_label} 处于下限边界，不满足严格条件 {c_spec['display']}。"

    return f"{val_label} 与硬约束 {c_spec['display']} 无公共满足区间。"


def _extract_approx_word(text: str, cand: cx.Candidate) -> str | None:
    approx_window = text[max(cand.clause_start, cand.number_start - 10) : min(cand.clause_end, cand.number_end + 8)]
    m = _APPROX_RE.search(approx_window)
    return m.group(0) if m else None


def verify_evidence_constraint(
    c_spec: dict[str, Any],
    verified_source_item: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """校验 source_mode='evidence' 的硬约束是否与已核验原文数值、算子、单位及口径一致。"""
    if c_spec.get("source_mode") != "evidence":
        return None
    if verified_source_item is None or not (verified_source_item.get("snippet") or ""):
        raise PaError(422, "invalid_constraint_source", "来源型硬约束缺少当前有效的原文摘录")

    snippet = verified_source_item.get("snippet") or ""
    excluded, time_spans = cx.extract_protected_and_time_spans(snippet)
    all_cands = cx.extract_candidates(snippet, excluded)

    raw_span = c_spec.get("source_span")
    target_dom = _domain_for_kind(c_spec["kind"])
    if raw_span is not None:
        span_in = TextSpanInput.model_validate(raw_span)
        if span_in.start < 0 or span_in.end > len(snippet) or span_in.end <= span_in.start:
            raise PaError(422, "invalid_constraint_span", "约束来源选区超出当前摘录范围")
        matched = [
            cand for cand in all_cands if cand.number_start < span_in.end and cand.number_end > span_in.start
        ]
        if len(matched) != 1:
            raise PaError(422, "invalid_constraint_span", "约束来源选区必须精确对应原文中的单个合法数值")
        selected = matched[0]
    else:
        matching = [
            cand
            for cand in all_cands
            if cx.family_domain(cand.unit_family) == target_dom and cand.unit_supported
        ]
        if len(matching) != 1:
            raise PaError(422, "invalid_constraint_span", "来源型硬约束必须指定或唯一定位原文中的单个约束数值")
        selected = matching[0]

    if selected.negated:
        raise PaError(422, "constraint_evidence_mismatch", "原文数值含否定或免除限定，不能作为硬约束来源")
    if not selected.unit_supported or cx.family_domain(selected.unit_family) != target_dom:
        raise PaError(422, "constraint_evidence_mismatch", "原文所选数值的计量类别或单位不被当前硬约束支持")
    approx_word = _extract_approx_word(snippet, selected)
    if approx_word:
        raise PaError(
            422,
            "constraint_evidence_mismatch",
            f"原文包含约数或预计表述（{approx_word}），不能直接作为确定硬约束阈值",
        )
    non_binding = _extract_non_binding_qualifier(snippet, selected, all_cands)
    if non_binding:
        raise PaError(
            422,
            "constraint_evidence_mismatch",
            f"原文将该数值限定为参考或非正式表述（{non_binding}），不能直接作为硬约束阈值",
        )

    mismatches: list[str] = []
    if selected.unit_family != c_spec["unit_family"]:
        mismatches.append(f"单位口径不一致（原文「{selected.unit}」，填写「{c_spec['unit']}」）")
    if selected.operator != c_spec["operator"]:
        src_op = _OP_SYMBOL.get(selected.operator, selected.operator)
        req_op = _OP_SYMBOL.get(c_spec["operator"], c_spec["operator"])
        mismatches.append(f"比较方向不一致（原文为「{src_op}」，填写为「{req_op}」）")

    src_iv = cr._to_interval(selected)  # noqa: SLF001
    if src_iv != c_spec["interval"]:
        mismatches.append(f"数值或区间不一致（原文为「{_format_candidate_value(selected, c_spec)}」，填写为「{c_spec['display']}」）")

    ctx = cx.bind_context_for_side(
        snippet, focus=c_spec["name"], cand=selected, all_cands=all_cands, time_spans=time_spans
    )
    c_spec_metric: cx.MetricSpec | None = c_spec.get("metric_spec")
    v_spec_metric: cx.MetricSpec | None = ctx.get("metric_spec")
    if c_spec_metric and v_spec_metric and c_spec_metric.metric_id != v_spec_metric.metric_id:
        mismatches.append(f"约束事项不一致（原文为「{v_spec_metric.qualifier_label or ctx['metric']['quote']}」，填写为「{c_spec['name']}」）")

    if c_spec["kind"] == "amount":
        q_tax = ctx["qualifiers"].get("tax_basis")
        src_tax = "included" if (q_tax and q_tax["value"] == "含税") else ("excluded" if (q_tax and q_tax["value"] == "未税") else "unspecified")
        req_tax = c_spec.get("tax_basis") or "unspecified"
        if src_tax != req_tax:
            mismatches.append(f"含税口径不一致（原文「{TAX_LABELS[src_tax]}」，填写「{TAX_LABELS[req_tax]}」）")

        src_scope = _extract_quantity_scope(snippet, selected, all_cands)
        req_scope = _parse_scope_note(c_spec.get("scope_note"))
        if src_scope != req_scope:
            src_lbl = _SCOPE_LABELS[src_scope] if src_scope else "未注明数量范围"
            req_lbl = _SCOPE_LABELS[req_scope] if req_scope else "不限数量范围"
            mismatches.append(f"数量适用范围不一致（原文「{src_lbl}」，填写「{req_lbl}」）")
    else:
        src_start_span = _extract_start_event(snippet, selected, all_cands)
        src_start = src_start_span["value"] if src_start_span else None
        req_start = _normalize_start_event(c_spec.get("start_event"))
        if src_start != req_start:
            mismatches.append(f"起算点不一致（原文「{src_start or '未明'}」，填写「{req_start or '不限'}」）")

        src_end = _extract_end_event(snippet, selected, all_cands)
        req_end = _extract_constraint_end_event(c_spec["name"])
        if (src_end[0] if src_end else None) != (req_end[0] if req_end else None):
            mismatches.append(
                f"完成事项不一致（原文「{src_end[1] if src_end else '未明'}」，填写「{req_end[1] if req_end else c_spec['name']}」）"
            )

        src_act = _extract_duration_activity(snippet, selected, all_cands)
        req_act = _extract_duration_activity_from_name(c_spec["name"])
        if src_act and req_act and src_act[0] != req_act[0]:
            mismatches.append(f"时长事项不一致（原文「{src_act[1]}」，填写「{req_act[1]}」）")

    if mismatches:
        raise PaError(
            422,
            "constraint_evidence_mismatch",
            "来源型硬约束与所选原文不一致：" + "；".join(mismatches) + "。若需自定义条件，请切换为「用户设定」。",
            {"constraint_id": c_spec["constraint_id"], "mismatches": mismatches},
        )

    return {
        "constraint_id": c_spec["constraint_id"],
        "source_version_id": verified_source_item["saved_version_id"],
        "resolved_span": {"start": selected.start, "end": selected.end},
        "canonical_interval": [str(x) if isinstance(x, Decimal) else x for x in src_iv],
        "canonical_unit": selected.canonical_unit,
    }


def _empty_cell(
    option_id: str,
    constraint: dict[str, Any],
    *,
    reason_code: str,
    reason: str,
    next_question: str | None,
    citation: dict[str, Any] | None = None,
    candidates: list[dict[str, Any]] | None = None,
    selected_span: dict[str, Any] | None = None,
    extracted: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "option_id": option_id,
        "constraint_id": constraint["constraint_id"],
        "status": "needs_verify",
        "status_label": CELL_STATUS_LABELS["needs_verify"],
        "reason_code": reason_code,
        "reason": reason,
        "next_question": next_question,
        "display_value": "待核实",
        "extracted": extracted,
        "selected_span": selected_span,
        "candidates": candidates or [],
        "citation": citation,
    }


def evaluate_cell(
    *,
    option_id: str,
    constraint_spec: dict[str, Any],
    binding: dict[str, Any] | None,
    verified_item: dict[str, Any] | None,
) -> dict[str, Any]:
    """基于已复核且 current 的摘录，计算单个 (方案, 硬约束) 单元格结果。"""
    c = constraint_spec
    binding_confirmed = bool(binding.get("confirmed", False)) if binding is not None else False
    constraint_confirmed = c.get("confirmed") is not False

    snippet = (verified_item.get("snippet") or "") if verified_item is not None else ""
    citation: dict[str, Any] | None = None
    all_cands: list[cx.Candidate] = []
    time_spans: list[cx.TimeSpan] = []
    matching_domain: list[cx.Candidate] = []
    all_kind_cands: list[dict[str, Any]] = []
    selected: cx.Candidate | None = None
    preview_span: dict[str, Any] | None = None
    preview_extracted: dict[str, Any] | None = None
    preview_display: str | None = None
    target_dom = _domain_for_kind(c["kind"])

    if binding is not None and verified_item is not None:
        citation = {
            "ref": binding["ref"],
            "name": Path(str(verified_item.get("current_name") or verified_item["name"])).name,
            "version_id": verified_item["saved_version_id"],
            "page": verified_item.get("page"),
            "sheet": verified_item.get("sheet"),
            "snippet": snippet,
            "relation_mode": binding.get("relation_mode") or "same_metric",
            "confirmed": binding_confirmed,
        }
        excluded, time_spans = cx.extract_protected_and_time_spans(snippet)
        all_cands = cx.extract_candidates(snippet, excluded)
        matching_domain = [
            cand
            for cand in all_cands
            if cx.family_domain(cand.unit_family) == target_dom and cand.unit_supported
        ]
        all_kind_cands = [_cand_payload(cand) for cand in matching_domain]
        raw_span = binding.get("span")
        if raw_span is not None:
            span_in = TextSpanInput.model_validate(raw_span)
            if span_in.start < 0 or span_in.end > len(snippet) or span_in.end <= span_in.start:
                raise PaError(422, "invalid_span", "所选原文区间超出当前摘录范围")
            matched = [
                cand for cand in all_cands if cand.number_start < span_in.end and cand.number_end > span_in.start
            ]
            if len(matched) != 1:
                raise PaError(422, "invalid_span", "所选区间必须精确对应原文中的单个数值候选")
            selected = matched[0]
            preview_span = cx.span_field(snippet, selected.start, selected.end)
            preview_extracted = _cand_payload(selected)
            if selected.unit_supported and cx.family_domain(selected.unit_family) == target_dom and not selected.negated:
                preview_display = _format_candidate_value(selected, c)
        elif len(matching_domain) == 1:
            preview_cand = matching_domain[0]
            preview_span = cx.span_field(snippet, preview_cand.start, preview_cand.end)
            preview_extracted = _cand_payload(preview_cand)
            if not preview_cand.negated:
                preview_display = _format_candidate_value(preview_cand, c)

    if not constraint_confirmed:
        return {
            **_empty_cell(
                option_id,
                c,
                reason_code="constraint_unconfirmed",
                reason=f"硬约束「{c['name']}」尚未经过人工确认，暂不参与结果判定。",
                next_question=f"请先核对并勾选确认硬约束「{c['name']}」条件。",
                citation=citation,
                candidates=all_kind_cands,
                selected_span=preview_span,
                extracted=preview_extracted,
            ),
            "display_value": "待核实 · 约束未确认",
        }

    if binding is None or verified_item is None:
        return _empty_cell(
            option_id,
            c,
            reason_code="missing_evidence",
            reason=f"尚未为该项绑定可用原文证据，暂无法核验「{c['name']}」。",
            next_question=f"请补充并确认对应方案关于「{c['name']}」的原文依据。",
        )

    if not binding_confirmed:
        preview_note = f"（预览数值：{preview_display}）" if preview_display else ""
        return {
            **_empty_cell(
                option_id,
                c,
                reason_code="binding_unconfirmed",
                reason=f"已选材料，待确认用途{preview_note}；尚未勾选确认用于本约束，系统不将其作为已确认依据。",
                next_question=f"请打开原文核对对象与口径并确认用于该方案的「{c['name']}」。",
                citation=citation,
                candidates=all_kind_cands,
                selected_span=preview_span,
                extracted=preview_extracted,
            ),
            "display_value": "已选材料，待确认用途",
        }

    if selected is None:
        if len(matching_domain) > 1:
            return _empty_cell(
                option_id,
                c,
                reason_code="needs_selection",
                reason="同一摘录中出现多个同类数值（如分项费用与总价），系统不默认猜首个，请点选目标值。",
                next_question=f"请在原文摘录中点选代表「{c['name']}」的具体数值。",
                citation=citation,
                candidates=all_kind_cands,
            )
        if not matching_domain:
            if all_cands:
                unsupported = [cand for cand in all_cands if not cand.unit_supported]
                if unsupported:
                    u0 = unsupported[0].unit or "未内置单位"
                    return _empty_cell(
                        option_id,
                        c,
                        reason_code="unsupported_unit",
                        reason=f"原文数值单位「{u0}」不在当前精确换算支持范围内，需人工核对。",
                        next_question=f"请人工核对含「{u0}」单位的原条款是否符合「{c['name']}」要求。",
                        citation=citation,
                    )
            return _empty_cell(
                option_id,
                c,
                reason_code="missing_value",
                reason=f"该段原文中未提取到可对应「{c['name']}」的确定金额或时长数值。",
                next_question=f"请核对是否遗漏了涵盖「{c['name']}」的具体条款原文。",
                citation=citation,
            )
        selected = matching_domain[0]

    selected_span = cx.span_field(snippet, selected.start, selected.end)
    ctx = cx.bind_context_for_side(
        snippet, focus=c["name"], cand=selected, all_cands=all_cands, time_spans=time_spans
    )

    if selected.negated:
        return _empty_cell(
            option_id,
            c,
            reason_code="negated_value",
            reason=f"原文在相关数值（{_format_candidate_value(selected, c)}）处含否定或免除限定，不能视为有效承诺值。",
            next_question=f"请补充确认该方案针对「{c['name']}」的正面承诺文件。",
            citation=citation,
            candidates=all_kind_cands,
            selected_span=selected_span,
        )

    approx_word = _extract_approx_word(snippet, selected)
    if approx_word:
        return _empty_cell(
            option_id,
            c,
            reason_code="approximate_value",
            reason=f"原文在「{_format_candidate_value(selected, c)}」处包含约数或预计表述（{approx_word}），无法按确定数值判定。",
            next_question=f"请向该方确认「{c['name']}」的明确书面数值，而非预计/约数。",
            citation=citation,
            candidates=all_kind_cands,
            selected_span=selected_span,
        )

    if not selected.unit_supported or cx.family_domain(selected.unit_family) != target_dom:
        return _empty_cell(
            option_id,
            c,
            reason_code="incompatible_kind",
            reason=f"所选数值（{selected.unit or '无单位'}）的计量类别与硬约束「{c['name']}」不匹配。",
            next_question=f"请重新选择与「{c['name']}」同类单位的原文数值。",
            citation=citation,
            candidates=all_kind_cands,
            selected_span=selected_span,
        )

    # 0. 参考价/非正式报价限定识别（仅限同一陈述语义区，避免被其他句子的参考价污染）
    non_binding = _extract_non_binding_qualifier(snippet, selected, all_cands)
    if non_binding:
        return {
            **_empty_cell(
                option_id,
                c,
                reason_code="non_binding_reference",
                reason=f"原文将该数值限定为「{non_binding}」等参考/非正式表述，不构成正式报价或有效承诺。",
                next_question=f"请补充该方案关于「{c['name']}」的正式书面报价，勿以参考价替代。",
                citation=citation,
                candidates=all_kind_cands,
                selected_span=selected_span,
            ),
            "display_value": "待核实 · 参考/非正式",
        }

    # 1. 单位口径可比性（严禁自动将自然日/交易日与工作日等效换算，也不做跨币种汇率换算）
    if selected.unit_family != c["unit_family"]:
        return {
            **_empty_cell(
                option_id,
                c,
                reason_code="unit_caliber_mismatch",
                reason=f"口径不同：硬约束使用「{c['unit']}」，原文为「{selected.unit}」，未定义换算规则，不自动换算。",
                next_question=f"请确认该方案是否同意按「{c['unit']}」口径承诺「{c['name']}」。",
                citation=citation,
                candidates=all_kind_cands,
                selected_span=selected_span,
            ),
            "display_value": f"待核实 · {selected.unit or selected.quote}",
        }

    # 2. 指标与「报价对照预算」关系确认
    c_spec_metric: cx.MetricSpec | None = c.get("metric_spec")
    v_spec_metric: cx.MetricSpec | None = ctx.get("metric_spec")
    rel_mode = binding.get("relation_mode") or "same_metric"
    relation_note = ""
    if c_spec_metric and v_spec_metric and c_spec_metric.metric_id != v_spec_metric.metric_id:
        is_budget_quote_pair = (
            c_spec_metric.parent_group == "budget_vs_quote"
            and v_spec_metric.parent_group == "budget_vs_quote"
            and v_spec_metric.metric_id != "quote_unit_price"
        )
        if is_budget_quote_pair:
            if rel_mode == "quote_against_budget":
                relation_note = f"（已按用户确认的「{v_spec_metric.qualifier_label or ctx['metric']['quote']}对照{c['name']}」关系核验）"
            else:
                return _empty_cell(
                    option_id,
                    c,
                    reason_code="relation_unconfirmed",
                    reason=f"约束为「{c['name']}」，原文为「{ctx['metric']['quote']}」，两者并非同义词；请确认以报价对照预算上限关系核验。",
                    next_question=f"请确认是否将「{ctx['metric']['quote']}」作为「{c['name']}」的方案核验依据。",
                    citation=citation,
                    candidates=all_kind_cands,
                    selected_span=selected_span,
                )
        else:
            return _empty_cell(
                option_id,
                c,
                reason_code="metric_mismatch",
                reason=f"指标不匹配：硬约束关注「{c['name']}」，而摘录对应「{ctx['metric']['quote']}」，不可混算。",
                next_question=f"请重选明确描述「{c['name']}」的原文依据。",
                citation=citation,
                candidates=all_kind_cands,
                selected_span=selected_span,
            )

    # 2B. 时长类非交期事项匹配核对（如现场培训不能证明连续运行）
    if c["kind"] == "duration":
        c_act = _extract_duration_activity_from_name(c["name"])
        v_act = _extract_duration_activity(snippet, selected, all_cands)
        if c_act is not None and v_act is not None and c_act[0] != v_act[0]:
            return {
                **_empty_cell(
                    option_id,
                    c,
                    reason_code="metric_mismatch",
                    reason=f"事项不匹配：硬约束要求「{c['name']}」，方案原文对应「{v_act[1]}」，不能证明「{c['name']}」能力。",
                    next_question=f"请补充该方案关于「{c['name']}」的明确原文承诺。",
                    citation=citation,
                    candidates=all_kind_cands,
                    selected_span=selected_span,
                ),
                "display_value": f"待核实 · {v_act[1]}",
            }
        if c_spec_metric and c_spec_metric.metric_id in _SPECIFIC_DURATION_METRIC_IDS and v_act is None and v_spec_metric is None:
            return _empty_cell(
                option_id,
                c,
                reason_code="missing_metric_context",
                reason=f"原文数值附近未指明对应「{c['name']}」活动，不能仅凭小时/时长数值判通过。",
                next_question=f"请确认原文中该时长是否确指「{c['name']}」。",
                citation=citation,
                candidates=all_kind_cands,
                selected_span=selected_span,
            )

    # 3. 含税口径核对（金额约束）
    if c["kind"] == "amount" and c.get("tax_basis") in ("included", "excluded"):
        q_tax = ctx["qualifiers"].get("tax_basis")
        v_tax = "included" if (q_tax and q_tax["value"] == "含税") else ("excluded" if (q_tax and q_tax["value"] == "未税") else "unspecified")
        if v_tax != c["tax_basis"]:
            req_lbl = TAX_LABELS[c["tax_basis"]]
            val_lbl = TAX_LABELS[v_tax]
            return {
                **_empty_cell(
                    option_id,
                    c,
                    reason_code="tax_basis_mismatch",
                    reason=f"含税口径无法确认一致：硬约束要求「{req_lbl}」，方案摘录为「{val_lbl}」（不默认推算税率）。",
                    next_question=f"请确认该方案此项金额是否按「{req_lbl}」口径计算。",
                    citation=citation,
                    candidates=all_kind_cands,
                    selected_span=selected_span,
                ),
                "display_value": f"待核实 · {val_lbl}",
            }

    # 4. 起算节点与完成/截止事项核对（时长约束，例如签约后/合同生效后、到货/发货/完成安装/开票）
    if c["kind"] == "duration":
        req_start = _normalize_start_event(c.get("start_event"))
        if req_start:
            v_start = _extract_start_event(snippet, selected, all_cands)
            if v_start is None:
                return {
                    **_empty_cell(
                        option_id,
                        c,
                        reason_code="missing_start_event",
                        reason=f"起算节点未明：硬约束限定为「{req_start}」，方案摘录未写明起算节点。",
                        next_question=f"请确认该方案承诺周期是否同样从「{req_start}」起算。",
                        citation=citation,
                        candidates=all_kind_cands,
                        selected_span=selected_span,
                    ),
                    "display_value": "待核实 · 未明起算点",
                }
            if v_start["value"] != req_start:
                return {
                    **_empty_cell(
                        option_id,
                        c,
                        reason_code="start_event_mismatch",
                        reason=f"起算点不同：硬约束要求「{req_start}」，方案原文为「{v_start['value']}」（两者未必同日），不能直接比较。",
                        next_question=f"请补充确认按「{req_start}」计算的承诺周期或合同生效与签署日约定。",
                        citation=citation,
                        candidates=all_kind_cands,
                        selected_span=selected_span,
                    ),
                    "display_value": f"待核实 · {v_start['value']}",
                }

        req_end = _extract_constraint_end_event(c["name"])
        if req_end is not None:
            val_end = _extract_end_event(snippet, selected, all_cands)
            if val_end is None:
                return {
                    **_empty_cell(
                        option_id,
                        c,
                        reason_code="missing_end_event",
                        reason=f"对应环节未明：硬约束要求「{req_end[1]}」，方案摘录未说明具体完成事项。",
                        next_question=f"请确认该期限是否严格针对「{req_end[1]}」完成。",
                        citation=citation,
                        candidates=all_kind_cands,
                        selected_span=selected_span,
                    ),
                    "display_value": "待核实 · 未明环节",
                }
            if val_end[0] != req_end[0]:
                return {
                    **_empty_cell(
                        option_id,
                        c,
                        reason_code="end_event_mismatch",
                        reason=f"原文只给出了「{val_end[1]}」期限，无法证明满足「{req_end[1]}」要求（属于不同环节）。",
                        next_question=f"原文只给出了{val_end[1]}期限，请补充明确{req_end[1]}期限。",
                        citation=citation,
                        candidates=all_kind_cands,
                        selected_span=selected_span,
                    ),
                    "display_value": f"待核实 · {val_end[1]}",
                }

    # 5. 双向套数/整批数量范围校验（禁止按单套推算整批，也禁止整批混充单套）
    req_scope = _parse_scope_note(c.get("scope_note"))
    if req_scope is not None:
        qty_scope = _extract_quantity_scope(snippet, selected, all_cands)
        if qty_scope is None:
            return {
                **_empty_cell(
                    option_id,
                    c,
                    reason_code="missing_quantity_scope",
                    reason=f"数量范围未明：硬约束限定「{_SCOPE_LABELS[req_scope]}」，原文未说明对应单套还是整批，不直接推算。",
                    next_question=f"请确认原文中该数值针对「{_SCOPE_LABELS[req_scope]}」还是其他套数范围。",
                    citation=citation,
                    candidates=all_kind_cands,
                    selected_span=selected_span,
                ),
                "display_value": "待核实 · 未明范围",
            }
        if qty_scope != req_scope:
            return {
                **_empty_cell(
                    option_id,
                    c,
                    reason_code="quantity_scope_mismatch",
                    reason=f"数量范围不匹配：硬约束限定「{_SCOPE_LABELS[req_scope]}」，方案摘录仅给出「{_SCOPE_LABELS[qty_scope]}」，套数与包含范围未明时不自行乘除折算。",
                    next_question=f"请补充对应「{_SCOPE_LABELS[req_scope]}」的明确金额与数量依据。",
                    citation=citation,
                    candidates=all_kind_cands,
                    selected_span=selected_span,
                ),
                "display_value": f"待核实 · {_SCOPE_LABELS[qty_scope]}",
            }

    # 6. 精确区间包含判定 V ⊆ R vs V ∩ R = ∅
    r_iv = c["interval"]
    v_iv = cr._to_interval(selected)  # noqa: SLF001
    display_val = _format_candidate_value(selected, c)

    if _interval_contains(r_iv, v_iv):
        return {
            "option_id": option_id,
            "constraint_id": c["constraint_id"],
            "status": "pass",
            "status_label": CELL_STATUS_LABELS["pass"],
            "reason_code": "interval_satisfied",
            "reason": f"{display_val} 符合硬约束「{c['display']}」{relation_note}。",
            "next_question": None,
            "display_value": display_val,
            "extracted": _cand_payload(selected),
            "selected_span": selected_span,
            "candidates": all_kind_cands,
            "citation": citation,
        }

    _, _, _, _, has_intersection = cr._intersect_intervals(r_iv, v_iv)  # noqa: SLF001
    if not has_intersection:
        return {
            "option_id": option_id,
            "constraint_id": c["constraint_id"],
            "status": "fail",
            "status_label": CELL_STATUS_LABELS["fail"],
            "reason_code": "interval_violated",
            "reason": _describe_fail(selected, c) + relation_note,
            "next_question": None,
            "display_value": display_val,
            "extracted": _cand_payload(selected),
            "selected_span": selected_span,
            "candidates": all_kind_cands,
            "citation": citation,
        }

    return {
        "option_id": option_id,
        "constraint_id": c["constraint_id"],
        "status": "needs_verify",
        "status_label": CELL_STATUS_LABELS["needs_verify"],
        "reason_code": "interval_ambiguous",
        "reason": f"{display_val} 与硬约束「{c['display']}」虽有交集但可能越界或承诺范围更宽，尚不能证明完全满足{relation_note}。",
        "next_question": f"请进一步明确「{c['name']}」的确定取值是否严格落在「{c['display']}」内。",
        "display_value": f"待核实 · {display_val}",
        "extracted": _cand_payload(selected),
        "selected_span": selected_span,
        "candidates": all_kind_cands,
        "citation": citation,
    }


def evaluate_matrix(
    *,
    options: list[dict[str, Any]],
    constraints: list[dict[str, Any]],
    bindings: list[dict[str, Any]],
    verified_by_ref_key: dict[tuple[Any, ...], dict[str, Any]],
    ref_key_fn,
) -> dict[str, Any]:
    """计算双方案全部硬约束矩阵、汇总排序（不满足 -> 待核实 -> 满足）及待追问事项。"""
    c_specs = [_constraint_spec(c) for c in constraints]
    constraint_provenance: list[dict[str, Any]] = []
    for cs in c_specs:
        if cs.get("source_mode") == "evidence":
            src_ref = cs.get("source_ref")
            v_src = verified_by_ref_key.get(ref_key_fn(src_ref)) if src_ref else None
            prov = verify_evidence_constraint(cs, v_src)
            if prov is not None:
                constraint_provenance.append(prov)

    c_name_by_id = {cs["constraint_id"]: cs["name"] for cs in c_specs}
    bind_map = {(b["option_id"], b["constraint_id"]): b for b in bindings}

    cells: list[dict[str, Any]] = []
    open_questions: list[str] = []

    for cs in c_specs:
        for opt in options:
            oid = opt["option_id"]
            b = bind_map.get((oid, cs["constraint_id"]))
            v_item = verified_by_ref_key.get(ref_key_fn(b["ref"])) if b else None
            cell = evaluate_cell(
                option_id=oid,
                constraint_spec=cs,
                binding=b,
                verified_item=v_item,
            )
            cells.append(cell)
            if cell["next_question"]:
                q_text = f"{opt['label']} · {cs['name']}：{cell['next_question']}"
                if q_text not in open_questions:
                    open_questions.append(q_text)

    option_summaries: list[dict[str, Any]] = []
    brief_parts: list[str] = []
    for opt in options:
        oid = opt["option_id"]
        opt_cells = [cell for cell in cells if cell["option_id"] == oid]
        fail_names = [c_name_by_id[cell["constraint_id"]] for cell in opt_cells if cell["status"] == "fail"]
        verify_names = [c_name_by_id[cell["constraint_id"]] for cell in opt_cells if cell["status"] == "needs_verify"]
        pass_names = [c_name_by_id[cell["constraint_id"]] for cell in opt_cells if cell["status"] == "pass"]
        all_passed = len(fail_names) == 0 and len(verify_names) == 0 and len(pass_names) == len(c_specs)

        # 严格排序：先不满足项，再待核实项，最后满足项
        ordered_lines: list[str] = []
        if fail_names:
            ordered_lines.append(f"不满足 {len(fail_names)} 项（{'、'.join(fail_names)}）")
        if verify_names:
            ordered_lines.append(f"待核实 {len(verify_names)} 项（{'、'.join(verify_names)}）")
        if pass_names:
            ordered_lines.append(f"满足 {len(pass_names)} 项（{'、'.join(pass_names)}）")

        overall_status = "all_passed" if all_passed else ("has_fail" if fail_names else "has_gaps")
        overall_label = "符合已列条件" if all_passed else ("存在不满足项" if fail_names else "尚有待核实项")
        option_summaries.append(
            {
                "option_id": oid,
                "label": opt["label"],
                "pass_count": len(pass_names),
                "fail_count": len(fail_names),
                "needs_verify_count": len(verify_names),
                "all_passed": all_passed,
                "overall_status": overall_status,
                "overall_label": overall_label,
                "ordered_summary": "；".join(ordered_lines),
            }
        )
        brief_parts.append(f"{opt['label']}{'符合已列条件' if all_passed else ('存在' + '、'.join(ordered_lines))}")

    both_passed = all(s["all_passed"] for s in option_summaries)
    comparison_note: str | None = None
    if both_passed:
        cell_by_key = {(cell["option_id"], cell["constraint_id"]): cell for cell in cells}
        diffs: list[str] = []
        for cs in c_specs:
            pair_parts = [
                f"{opt['label']}「{cell_by_key[(opt['option_id'], cs['constraint_id'])]['display_value']}」"
                for opt in options
            ]
            diffs.append(f"{cs['name']}：" + " vs ".join(pair_parts))
        comparison_note = "两个方案均符合已列硬约束，系统不代替做最终选择；客观指标对比：" + "；".join(diffs) + "。"

    return {
        "rule_version": RULE_VERSION,
        "recommended_option": None,  # 永不自动选中方案，决定权归人类用户
        "summary_text": "；".join(brief_parts) + "。",
        "both_passed": both_passed,
        "comparison_note": comparison_note,
        "option_summaries": option_summaries,
        "cells": cells,
        "open_questions": open_questions,
        "constraint_provenance": constraint_provenance,
    }
