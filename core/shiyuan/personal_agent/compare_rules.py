"""Personal Agent（Beta 3.2）细粒度指标可比性判定、严格版本演进识别及区间求交引擎。"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from .compare_extract import Candidate, MetricSpec, TimeSpan, span_field

STATUS_LABELS = {
    "numeric_consistent": "数值一致",
    "numeric_different": "数值或门槛不同",
    "scope_different": "范围不同",
    "version_evolution": "版本演进",
    "possible_conflict": "可能冲突",
    "insufficient_data": "资料不足",
    "needs_selection": "需要选择",
}

_VERSION_AFFIRMATIVE_RE = re.compile(
    r"(?:(?:自\s*(?:20|19)\d{2}\s*年(?:\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?)?\s*起(?:生效|执行|实施|启用)[，,、并且而\s]*)?"
    r"(?:正式|明确|现已|已)?(?:取代|替代|废止)(?:了)?(?:原|旧|上一|前期|此前)?(?:版本|旧版|原版|规范|标准|要求|条款|规定|合同|文件)"
    r"|(?:旧版|原版|上一版|原标准|原规范|前期规范)(?:要求|规定|条款)?(?:正式|现已|已)?(?:废止|作废|失效|不再适用)"
    r"|以(?:本版|新版|最新版|修订版)为准"
    r"|(?:本版|新版|本规范|本合同)(?:已)?(?:修订为|更新为|变更为))"
)
_VERSION_NEG_BEFORE_RE = re.compile(r"(?:并不会|不曾|并未|未曾|不会|不再|不得|并非|并不|不能|不可|没有|不)\s*$")
_VERSION_HYPOTHETICAL_RE = re.compile(r"(?:拟|计划|打算|预计|准备|若|如果|假如|倘若|假设|可能|或将|尚待|暂未|如)")
_VERSION_STILL_VALID_RE = re.compile(r"(?:(?:旧版|原版)(?:仍|依然|继续)有效|(?:旧版|原版)与(?:新版|本版)(?:并行|同时)有效)")
_VERSION_OTHER_OBJECT_RE = re.compile(r"(?:取代|替代)其他(?:设备|项目|系统|规范|产品)")


def extract_version_relation(text: str, *, sent_start: int | None = None, sent_end: int | None = None) -> dict[str, Any] | None:
    """严格核对肯定性版本替代陈述；排除普通名词（替代方案）、否定（不取代）、假设与单方生效日期。"""
    s0 = sent_start if sent_start is not None else 0
    s1 = sent_end if sent_end is not None else len(text)
    scope = text[s0:s1]
    if _VERSION_STILL_VALID_RE.search(scope) or _VERSION_OTHER_OBJECT_RE.search(scope):
        return None

    for m in _VERSION_AFFIRMATIVE_RE.finditer(scope):
        ms = s0 + m.start()
        me = s0 + m.end()
        # 检查从当前分句开头到动词前缀是否有否定或假设修饰
        clause_left = text.rfind("。", s0, ms)
        comma_left = text.rfind("，", s0, ms)
        semi_left = text.rfind("；", s0, ms)
        clause_start = max(s0, clause_left + 1, comma_left + 1, semi_left + 1)
        prefix = text[clause_start:ms]
        # 同时检查匹配内部生效期和动词之间的否定词（如“自2025年起不取代旧版”）
        inner_clause = text[clause_start:me]
        if _VERSION_NEG_BEFORE_RE.search(prefix) or _VERSION_HYPOTHETICAL_RE.search(prefix):
            continue
        if re.search(r"(?:不|未|并未|不再|并非)(?:取代|替代|废止)", inner_clause):
            continue
        return span_field(text, ms, me, text[ms:me])
    return None


def _assess_metric_comparability(
    l_metric: dict[str, Any] | None,
    l_spec: MetricSpec | None,
    r_metric: dict[str, Any] | None,
    r_spec: MetricSpec | None,
) -> tuple[str, str | None, str | None]:
    if l_spec and r_spec:
        if l_spec.metric_id == r_spec.metric_id:
            return "confirmed_same", None, None

        lq = l_metric["quote"] if l_metric else l_spec.metric_id
        rq = r_metric["quote"] if r_metric else r_spec.metric_id

        if l_spec.parent_group and l_spec.parent_group == r_spec.parent_group:
            if l_spec.is_generic != r_spec.is_generic:
                gen_is_left = l_spec.is_generic
                gen_side = "左侧" if gen_is_left else "右侧"
                gen_spec = l_spec if gen_is_left else r_spec
                gen_q = lq if gen_is_left else rq
                other_q = rq if gen_is_left else lq
                hint = gen_spec.missing_hint or "缺少具体口径限定"
                return (
                    "missing_qualifier",
                    f"{gen_side}仅写为「{gen_q}」（{hint}），与另一侧「{other_q}」口径定义不清，请重选包含明确指标定义的原文。",
                    "missing_metric_qualifier",
                )
            if l_spec.parent_group == "budget_vs_quote" and (
                l_spec.metric_id == "budget_limit" or r_spec.metric_id == "budget_limit"
            ):
                b_side = "左侧" if l_spec.metric_id == "budget_limit" else "右侧"
                q_side = "右侧" if b_side == "左侧" else "左侧"
                b_q = lq if b_side == "左侧" else rq
                q_q = rq if b_side == "左侧" else lq
                return (
                    "different",
                    f"{b_side}为约束上限「{b_q}」，{q_side}为方案数值「{q_q}」，分属限制门槛与方案数值，不能直接当成同一事实比较；如需核验报价是否满足预算，请在「比较方案」中按硬约束核验。",
                    "budget_vs_quote_mismatch",
                )

        return (
            "different",
            f"左侧指标为「{lq}」，右侧指标为「{rq}」，含义、计算口径或适用工况不同，不可直接比较或判为冲突；请选择同一具体指标的原文。",
            "metric_mismatch",
        )
    if l_metric or r_metric:
        present_side = "左侧" if l_metric else "右侧"
        present_q = (l_metric or r_metric)["quote"]
        return (
            "unknown",
            f"仅{present_side}明确指标「{present_q}」，另一侧未写明具体指标名称，不能直接确认同类。",
            "missing_metric_confirmation",
        )
    return "unknown", "两侧摘录均未写明具体指标名称，仅见字面数值。", "missing_metric_confirmation"


def _to_interval(cand: Candidate) -> tuple[Decimal | None, bool, Decimal | None, bool]:
    if cand.operator == "==":
        return cand.canonical_value, True, cand.canonical_value, True
    if cand.operator == ">=":
        return cand.canonical_value, True, None, False
    if cand.operator == ">":
        return cand.canonical_value, False, None, False
    if cand.operator == "<=":
        return None, False, cand.canonical_value, True
    if cand.operator == "<":
        return None, False, cand.canonical_value, False
    if cand.operator == "range" and cand.canonical_high is not None:
        return cand.canonical_value, True, cand.canonical_high, True
    return cand.canonical_value, True, cand.canonical_value, True


def _intersect_intervals(
    a: tuple[Decimal | None, bool, Decimal | None, bool],
    b: tuple[Decimal | None, bool, Decimal | None, bool],
) -> tuple[Decimal | None, bool, Decimal | None, bool, bool]:
    a_lo, a_lo_inc, a_hi, a_hi_inc = a
    b_lo, b_lo_inc, b_hi, b_hi_inc = b

    if a_lo is None:
        lo, lo_inc = b_lo, b_lo_inc
    elif b_lo is None:
        lo, lo_inc = a_lo, a_lo_inc
    elif a_lo > b_lo:
        lo, lo_inc = a_lo, a_lo_inc
    elif b_lo > a_lo:
        lo, lo_inc = b_lo, b_lo_inc
    else:
        lo, lo_inc = a_lo, (a_lo_inc and b_lo_inc)

    if a_hi is None:
        hi, hi_inc = b_hi, b_hi_inc
    elif b_hi is None:
        hi, hi_inc = a_hi, a_hi_inc
    elif a_hi < b_hi:
        hi, hi_inc = a_hi, a_hi_inc
    elif b_hi < a_hi:
        hi, hi_inc = b_hi, b_hi_inc
    else:
        hi, hi_inc = a_hi, (a_hi_inc and b_hi_inc)

    if lo is None or hi is None:
        return lo, lo_inc, hi, hi_inc, True
    if lo < hi:
        return lo, lo_inc, hi, hi_inc, True
    if lo == hi and lo_inc and hi_inc:
        return lo, lo_inc, hi, hi_inc, True
    return lo, lo_inc, hi, hi_inc, False


def _same_interval(
    a: tuple[Decimal | None, bool, Decimal | None, bool],
    b: tuple[Decimal | None, bool, Decimal | None, bool],
) -> bool:
    return a[0] == b[0] and a[1] == b[1] and a[2] == b[2] and a[3] == b[3]


def _format_decimal_plain(d: Decimal) -> str:
    txt = format(d, "f")
    if "." in txt:
        txt = txt.rstrip("0").rstrip(".")
    return txt or "0"


def _compare_periods(l_time: TimeSpan | None, r_time: TimeSpan | None) -> tuple[bool, bool, str | None, bool]:
    """返回 (是否明确时间范围一致, 是否存在明确时期/阶段冲突, 差异说明, 是否存在单侧阶段缺失)。"""
    if l_time is None or r_time is None:
        return False, False, None, False
    if l_time.year_norm and r_time.year_norm and l_time.year_norm != r_time.year_norm:
        return False, True, f"适用期或样本期不同：左侧为「{l_time.quote}」，右侧为「{r_time.quote}」", False
    if l_time.phase_norm and r_time.phase_norm and l_time.phase_norm != r_time.phase_norm:
        return False, True, f"验收/适用阶段不同：左侧为「{l_time.phase_quote}」，右侧为「{r_time.phase_quote}」", False
    if bool(l_time.phase_norm) != bool(r_time.phase_norm):
        return False, False, None, True
    return True, False, None, False


def evaluate_comparison(
    *,
    focus: str,
    l_sel: Candidate | None,
    r_sel: Candidate | None,
    l_ambiguous: bool,
    r_ambiguous: bool,
    l_focus_mismatch: bool,
    r_focus_mismatch: bool,
    l_ctx: dict[str, Any],
    r_ctx: dict[str, Any],
    l_ver_rel: dict[str, Any] | None,
    r_ver_rel: dict[str, Any] | None,
    same_asset: bool,
    l_cand_count: int,
    r_cand_count: int,
) -> dict[str, Any]:
    """按可比性优先顺序产出结构化评估，绝不把不可比指标、否定数值或未定义单位判为冲突或一致。"""
    observations: list[str] = []
    uncertainties: list[str] = []
    technical_notes: list[str] = [
        f"核对方式：仅对比两段当前有效摘录（左侧候选 {l_cand_count} 个 / 右侧候选 {r_cand_count} 个，0 次模型调用）。"
    ]
    if same_asset:
        observations.append("两段引文来自同一份文档的不同片段位置（同源文档不同位置）。")

    need_sides: list[str] = []
    if l_ambiguous:
        need_sides.append("left")
    if r_ambiguous:
        need_sides.append("right")

    l_entity = l_ctx["entity"]
    r_entity = r_ctx["entity"]
    l_metric = l_ctx["metric"]
    r_metric = r_ctx["metric"]
    l_spec: MetricSpec | None = l_ctx.get("metric_spec")
    r_spec: MetricSpec | None = r_ctx.get("metric_spec")
    l_time: TimeSpan | None = l_ctx["time_obj"]
    r_time: TimeSpan | None = r_ctx["time_obj"]
    l_sample = l_ctx["sample_scope"]
    r_sample = r_ctx["sample_scope"]
    l_quals = l_ctx["qualifiers"]
    r_quals = r_ctx["qualifiers"]

    metric_compat, metric_msg, metric_reason_code = _assess_metric_comparability(
        l_metric, l_spec, r_metric, r_spec
    )

    status = "insufficient_data"
    reason_code = "insufficient_data"
    summary = ""
    next_action: str | None = None

    # 1. 多候选消歧优先
    if need_sides:
        status = "needs_selection"
        reason_code = "needs_selection"
        side_desc = "左、右" if len(need_sides) == 2 else ("左侧" if need_sides[0] == "left" else "右侧")
        summary = f"{side_desc}摘录包含多个数值，请先点选要核对的数值，系统再绑定对应上下文进行比较。"
        observations.append("同一片段内出现多个数值或不同年份的数据，系统拒绝默认猜测。")
        uncertainties.append("需由用户明确所比较的目标数值及所属句段。")
        next_action = "请在上方点击要比较的具体数值，系统将自动重新绑定年份与对象。"

    # 2. 主题错配 / 无可核对数值 / 明确否定或免除
    elif l_focus_mismatch or r_focus_mismatch:
        status = "insufficient_data"
        reason_code = "focus_mismatch"
        found_labels = [m["quote"] for m in (l_metric, r_metric) if m]
        found_hint = f"（摘录中仅提取到「{'、'.join(found_labels)}」）" if found_labels else ""
        summary = f"未在摘录中找到与核对事项「{focus}」对应的指标{found_hint}，无法比较。"
        if l_sel:
            observations.append(f"左侧摘录数值为「{l_sel.quote}」，与当前核对事项领域不匹配。")
        if r_sel:
            observations.append(f"右侧摘录数值为「{r_sel.quote}」，与当前核对事项领域不匹配。")
        uncertainties.append("请核对当前选用的摘录与核对事项是否一致。")
        next_action = "请修改上方「核对事项」，或在已选依据中重新选取对应条款。"

    elif l_sel is None or r_sel is None:
        status = "insufficient_data"
        reason_code = "missing_value"
        summary = "至少一侧摘录未提取到可核对的数值，资料不足，已完整保留双方原文。"
        observations.append(f"左侧：{f'提到「{l_sel.quote}」' if l_sel else '未见明确数值指标'}。")
        observations.append(f"右侧：{f'提到「{r_sel.quote}」' if r_sel else '未见明确数值指标'}。")
        uncertainties.append("两段原文是否构成可比较的数量要求需人工判断。")
        next_action = "如原文确有数值要求，请确认摘录区间是否完整包含相关条款。"

    elif l_sel.negated or r_sel.negated:
        status = "insufficient_data"
        reason_code = "negated_requirement"
        summary = "至少一侧原文对所含数字作了否定或免除说明，被否定的数值不构成有效门槛。"
        if l_sel.negated:
            observations.append(f"左侧存在否定或免除表述「{l_sel.quote}」，不形成有效数值门槛。")
        else:
            observations.append(f"左侧陈述为「{l_sel.quote}」。")
        if r_sel.negated:
            observations.append(f"右侧存在否定或免除表述「{r_sel.quote}」，不形成有效数值门槛。")
        else:
            observations.append(f"右侧陈述为「{r_sel.quote}」。")
        uncertainties.append("请核查是否存在其他补充文件规定该指标要求。")
        next_action = "请查看原文上下文确认是否确属豁免条款。"

    else:
        # 3. 实体、指标语义、样本与口径可比性检查（对象或指标不同先于版本演进检查）
        scope_reasons: list[str] = []
        primary_reason = "scope_mismatch"

        if l_entity and r_entity and l_entity["value"] != r_entity["value"]:
            scope_reasons.append(f"适用对象不同：左侧为「{l_entity['quote']}」，右侧为「{r_entity['quote']}」")
            primary_reason = "entity_mismatch"

        if metric_compat == "different" and metric_msg:
            scope_reasons.append(metric_msg)
            if primary_reason == "scope_mismatch":
                primary_reason = metric_reason_code or "metric_mismatch"

        if l_sample and r_sample and l_sample["value"] != r_sample["value"]:
            scope_reasons.append(f"样本范围不同：左侧为「{l_sample['quote']}」，右侧为「{r_sample['quote']}」")
            if primary_reason == "scope_mismatch":
                primary_reason = "sample_mismatch"

        periods_match, period_conflict, period_msg, one_sided_phase = _compare_periods(l_time, r_time)
        has_ver = bool(l_ver_rel or r_ver_rel)
        if period_conflict and period_msg and not has_ver:
            scope_reasons.append(period_msg)
            if primary_reason == "scope_mismatch":
                primary_reason = "phase_mismatch" if "阶段" in period_msg else "period_mismatch"

        if (
            l_sel.unit_family in ("workday", "calendar_day", "trading_day")
            and r_sel.unit_family in ("workday", "calendar_day", "trading_day")
            and l_sel.unit_family != r_sel.unit_family
        ):
            scope_reasons.append(f"日期口径不同：左侧使用「{l_sel.unit}」，右侧使用「{r_sel.unit}」，不可等价换算")
            primary_reason = "caliber_mismatch"

        if {l_sel.unit_family, r_sel.unit_family} == {"percent", "percentage_point"}:
            scope_reasons.append("比率口径不同：一侧为百分比（%），另一侧为百分点，不可混同比较")
            primary_reason = "caliber_mismatch"

        for qkey, qname in (
            ("tax_basis", "计税口径"),
            ("pre_post_tax", "税前/税后口径"),
            ("agg_basis", "统计口径"),
            ("stat_basis", "统计量口径"),
            ("plan_basis", "阶段口径"),
        ):
            lq = l_quals.get(qkey)
            rq = r_quals.get(qkey)
            if lq and rq and lq["value"] != rq["value"]:
                scope_reasons.append(f"{qname}不同：左侧标注「{lq['quote']}」，右侧标注「{rq['quote']}」")
                primary_reason = "caliber_mismatch"

        if scope_reasons:
            status = "scope_different"
            reason_code = primary_reason
            if primary_reason in ("metric_mismatch", "budget_vs_quote_mismatch"):
                summary = scope_reasons[0]
            else:
                summary = "两段原文在适用对象、指标、阶段或口径上存在差异，不能直接按同一条件比较。"
            observations.extend(scope_reasons)
            observations.append(f"两侧原始表述分别为「{l_sel.quote}」与「{r_sel.quote}」（未作跨口径换算）。")
            uncertainties.append("请先确认或重选处于相同对象、同一指标与统一口径下的两段依据。")
            next_action = "如需核对，请选择同一对象与同一指标口径下的两条原文依据。"

        # 4. 严格确认的版本替代/演进（仅在对象与指标均未冲突时生效）
        elif has_ver:
            status = "version_evolution"
            reason_code = "explicit_version_evolution"
            summary = "摘录正文包含明确的版本替代或修订说明，提示按版本演进关系人工核查。"
            if l_ver_rel:
                observations.append(f"左侧摘录原文说明版本演进：「{l_ver_rel['quote']}」。")
            if r_ver_rel:
                observations.append(f"右侧摘录原文说明版本演进：「{r_ver_rel['quote']}」。")
            uncertainties.append("系统仅据原文提示替代关系，不自动断定另一份文件已失效，请结合签发时间与正文确认。")
            next_action = "请点击两侧「查看原文」核对正式版本号与适用范围。"

        else:
            # 5. 未支持单位、不可比单位族、指标限定缺失及单侧关键口径/阶段缺失
            one_sided_gaps: list[str] = []
            for qkey, qname in (
                ("tax_basis", "计税口径"),
                ("pre_post_tax", "税前/税后口径"),
                ("agg_basis", "统计口径"),
                ("stat_basis", "统计口径"),
                ("plan_basis", "计划/实际口径"),
            ):
                lq = l_quals.get(qkey)
                rq = r_quals.get(qkey)
                if bool(lq) != bool(rq):
                    side_has = "左侧" if lq else "右侧"
                    side_lack = "右侧" if lq else "左侧"
                    qval = (lq or rq)["quote"]
                    one_sided_gaps.append(f"{side_has}明确标注{qname}「{qval}」，{side_lack}未说明是否适用同一口径")

            if one_sided_phase:
                side_has = "左侧" if (l_time and l_time.phase_norm) else "右侧"
                p_val = (l_time if (l_time and l_time.phase_norm) else r_time).phase_quote  # type: ignore[union-attr]
                one_sided_gaps.append(f"{side_has}限定了适用阶段「{p_val}」，另一侧未说明对应验收阶段")

            if not l_sel.unit_supported or not r_sel.unit_supported:
                status = "insufficient_data"
                reason_code = "unsupported_unit"
                summary = "摘录包含当前版本暂不支持自动换算的单位，已保留原文供人工核对。"
                observations.append(
                    f"左侧为「{l_sel.quote}」（单位：{l_sel.unit or '未提取'}），"
                    f"右侧为「{r_sel.quote}」（单位：{r_sel.unit or '未提取'}）。"
                )
                uncertainties.append("当前仅对常见时长、人民币、质量、长度、摄氏度及十进制/二进制存储字节做精确换算。")
                next_action = "请结合原文人工核对换算关系，不建议自动折算。"
            elif l_sel.unit_family != r_sel.unit_family:
                status = "insufficient_data"
                reason_code = "incompatible_unit_family"
                if {l_sel.unit_family, r_sel.unit_family} == {"storage_dec_bytes", "storage_bin_bytes"}:
                    summary = "一侧使用十进制存储单位（GB/TB），另一侧使用二进制单位（GiB/TiB），口径不同且不直接等价。"
                elif {l_sel.unit_family, r_sel.unit_family} & {"storage_bits"}:
                    summary = "比特单位（bps/Gb）与字节单位（B/GB）含义不同，不能直接对比。"
                else:
                    summary = "两侧单位不一致或一侧缺少单位，资料不足以直接换算比较。"
                observations.append(
                    f"左侧为「{l_sel.quote}」（单位：{l_sel.unit or '未提取'}），"
                    f"右侧为「{r_sel.quote}」（单位：{r_sel.unit or '未提取'}）。"
                )
                uncertainties.append("请核实两侧单位定义及是否具备明确换算前提。")
                next_action = "请查看两侧原文确认单位一致后再比较。"
            elif metric_compat == "missing_qualifier" and metric_msg:
                status = "insufficient_data"
                reason_code = metric_reason_code or "missing_metric_qualifier"
                summary = metric_msg
                observations.append(f"左侧指标为「{l_metric['quote']}」，右侧指标为「{r_metric['quote']}」。")
                uncertainties.append("一侧缺少决定性指标限定词，不能用泛化词或相同数字直接推定等效。")
                next_action = "请重选包含完整指标口径定义的原文依据。"
            elif one_sided_gaps:
                status = "insufficient_data"
                reason_code = "one_sided_caliber"
                summary = one_sided_gaps[0] + "，无法直接确认等效或冲突。"
                observations.extend(one_sided_gaps)
                observations.append(f"两侧原始表述分别为「{l_sel.quote}」与「{r_sel.quote}」。")
                uncertainties.append("请补充未写明口径一侧的原文依据或人工确认双方口径一致。")
                next_action = "可先保留两侧原值作为差异线索，并补充统一口径的条文依据。"
            else:
                # 6. 十进制标准化与约束区间求交
                if l_sel.unit_family == "storage_dec_bytes":
                    technical_notes.append("存储容量按十进制换算（1 TB = 1000 GB），与二进制 TiB/GiB 区分。")
                elif l_sel.unit_family == "storage_bin_bytes":
                    technical_notes.append("存储容量按二进制换算（1 TiB = 1024 GiB），与十进制 TB/GB 区分。")

                l_iv = _to_interval(l_sel)
                r_iv = _to_interval(r_sel)
                lo, lo_inc, hi, hi_inc, has_intersection = _intersect_intervals(l_iv, r_iv)

                if _same_interval(l_iv, r_iv):
                    if metric_compat != "confirmed_same":
                        status = "insufficient_data"
                        reason_code = "missing_metric_confirmation"
                        summary = f"两侧数值一致（{l_sel.quote} 与 {r_sel.quote}），但{metric_msg}"
                        observations.append(f"左侧「{l_sel.quote}」与右侧「{r_sel.quote}」经换算后数值相等。")
                        uncertainties.append("在尚未证实两段文字描述同一具体指标前，不能据此宣称结论一致。")
                        next_action = "请点开两侧原文确认两者对应同一指标后再下结论。"
                    else:
                        status = "numeric_consistent"
                        reason_code = "equivalent_value"
                        converted = _format_decimal_plain(l_sel.canonical_value)
                        canon_u = f" {l_sel.canonical_unit}" if l_sel.canonical_unit else ""
                        if l_sel.unit != r_sel.unit and l_sel.unit is not None:
                            summary = f"同一指标「{l_metric['quote']}」按可比单位换算后数值与方向一致（仅反映当前两条摘录）。"
                            observations.append(
                                f"左侧「{l_sel.quote}」与右侧「{r_sel.quote}」换算后均等价于 {converted}{canon_u}。"
                            )
                        else:
                            summary = f"同一指标「{l_metric['quote']}」在当前两条摘录中的数值与约束方向一致（不代表整份文件一致）。"
                            observations.append(
                                f"左侧「{l_sel.quote}」与右侧「{r_sel.quote}」在适用条件「{l_time.quote if l_time else '未明示适用期'}」下一致。"
                            )
                        if not (l_time and r_time):
                            uncertainties.append("两份资料是否适用于同一验收阶段或时期仍需人工核对。")
                        technical_notes.append(f"十进制标准化区间完全重合（基准单位：{l_sel.canonical_unit or '无单位'}）。")

                elif has_intersection:
                    status = "numeric_different"
                    reason_code = "compatible_bounds"
                    canon_u = f" {l_sel.canonical_unit}" if l_sel.canonical_unit else ""
                    if lo is not None and hi is not None and lo == hi and lo_inc and hi_inc:
                        summary = "两侧门槛不同，但存在公共边界点可同时满足，不直接判为冲突。"
                        observations.append(
                            f"左侧「{l_sel.quote}」与右侧「{r_sel.quote}」要求不同，"
                            f"但仅在 {_format_decimal_plain(lo)}{canon_u} 这一点可同时满足。"
                        )
                    else:
                        summary = "两侧门槛或范围不同，但可行区间存在交集，满足较严格约束即可同时满足。"
                        observations.append(
                            f"左侧「{l_sel.quote}」与右侧「{r_sel.quote}」数值有差异，可行约束存在公共交集，不直接构成冲突。"
                        )
                    if metric_compat != "confirmed_same" and metric_msg:
                        uncertainties.append(metric_msg)
                    if not (l_time and r_time):
                        uncertainties.append("两份资料是否适用于同一验收阶段仍需人工核对。")
                    if l_entity is None or r_entity is None:
                        uncertainties.append("至少一侧未明示适用对象，请确认是否指向同一设备或项目。")

                else:
                    # 区间无交集：必须同时满足同指标、同对象、同期阶段且双方均为规范性约束才可提示可能冲突
                    missing_preconds: list[str] = []
                    if metric_compat != "confirmed_same":
                        missing_preconds.append("未能确认两侧为同一具体指标")
                    if l_entity is None or r_entity is None:
                        missing_preconds.append("至少一侧未明示适用对象")
                    if not periods_match:
                        missing_preconds.append("缺少同一适用期或验收阶段依据")

                    both_normative = l_sel.is_normative and r_sel.is_normative
                    if missing_preconds or not both_normative:
                        status = "numeric_different"
                        reason_code = "descriptive_difference" if not both_normative else "missing_conflict_precondition"
                        if not both_normative and not missing_preconds:
                            summary = "两侧陈述或实测数值不同且不重合，但原文未体现两条相互排斥的强制规范，不直接判为冲突。"
                            observations.append(
                                f"左侧「{l_sel.quote}」与右侧「{r_sel.quote}」数值不同（按客观差异展示）。"
                            )
                            uncertainties.append("实测值、状态描述或非规范性指标差异不直接等同于规定冲突。")
                        else:
                            summary = "两侧数值或约束在数值上不重合，但前提依据尚不完整，暂不升级为可能冲突。"
                            observations.append(f"左侧「{l_sel.quote}」与右侧「{r_sel.quote}」数值区间不重合。")
                            uncertainties.append("；".join(missing_preconds) + "，请补充核对后人工判断。")
                    else:
                        status = "possible_conflict"
                        reason_code = "empty_intersection_conflict"
                        summary = (
                            f"同对象「{l_entity['quote']}」、同指标「{l_metric['quote']}」及适用条件「{l_time.quote}」下"
                            "两侧规范约束无交集，提示可能冲突，请人工核查依据。"
                        )
                        observations.append(
                            f"相同对象「{l_entity['quote']}」在「{l_time.quote}」条件下，"
                            f"左侧要求「{l_sel.quote}」与右侧要求「{r_sel.quote}」可行取值无交集。"
                        )
                        uncertainties.append("系统仅列出依据矛盾与原文出处，不自动裁定哪份文件有效。")
                        next_action = "请核查两侧原件效力、修订日期及补充说明后由人工决定。"

    if not uncertainties:
        uncertainties.append("对照结论仅反映当前两条选中摘录，请结合各自全文上下文复核。")

    return {
        "status": status,
        "status_label": STATUS_LABELS[status],
        "reason_code": reason_code,
        "summary": summary,
        "observations": observations,
        "uncertainties": uncertainties,
        "technical_notes": technical_notes,
        "needs_selection_sides": need_sides,
        "next_action": next_action,
    }
