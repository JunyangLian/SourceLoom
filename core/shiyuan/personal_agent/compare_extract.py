"""Personal Agent（Beta 3.2）原文保护区、带符号数值与单位抽取、细粒度指标语义及上下文绑定。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .models import PaError, TextSpanInput

_SENTENCE_SPLIT_RE = re.compile(r"[。；！？\n;!?]+")
_CLAUSE_SPLIT_RE = re.compile(r"[，。；！？\n,;!?]+")

# 结构编号、页码、版本号、型号等非指标数值保护区
_STRUCTURAL_RE_LIST = (
    re.compile(r"(?:合同|项目|文件|文档|条款|方案|订单|设备|资产)?编号\s*[:：]?\s*[A-Za-z0-9.\-]+"),
    re.compile(r"第\s*\d+\s*[页条章节款项行列次版轮批]"),
    re.compile(r"\b[vV]\d+(?:\.\d+)*\b"),
    re.compile(r"(?:图|表|附表|附图|款号)\s*[A-Za-z0-9.\-]+"),
    re.compile(r"(?:设备|仪器|型号|装置|机组|方案|产品|系统|模块)\s*[A-Za-z]?\d+(?:[.\-]\d+)*"),
    re.compile(r"[A-Za-z]?\d+号(?:机|设备|线)"),
)

_PHASE_CORE = (
    r"(?:出厂验收|现场验收|竣工验收|最终验收|正式验收|试运行阶段|试运行期|试运行"
    r"|(?:第?[一二三四]|一期|二期|三期)验收阶段|(?:一期|二期|三期)验收"
    r"|交付验收期|交付验收|验收阶段|初验|终验|复验|预验|首验|报告期|考核期|质保期"
    r"|投产前|投产后|上线前|上线后|测试阶段|生产阶段|试点阶段|推广阶段)"
)

_TIME_RANGE_RE = re.compile(
    rf"(?:20|19)\d{{2}}\s*(?:-|—|–|~|～|至|到)\s*(?:20|19)\d{{2}}\s*年度?(?:\s*(?:Q[1-4]|[上下]半年|第[一二三四]季度|{_PHASE_CORE}))?"
)
_TIME_YEAR_RE = re.compile(
    rf"(?:20|19)\d{{2}}\s*年(?:\s*\d{{1,2}}\s*月(?:\s*\d{{1,2}}\s*日)?)?(?:\s*(?:Q[1-4]|[上下]半年|第[一二三四]季度|{_PHASE_CORE}))?"
)
_PHASE_ONLY_RE = re.compile(_PHASE_CORE)

_ENTITY_PATTERNS = (
    re.compile(
        r"(?:设备|仪器|型号|装置|机组|方案|产品|系统|模块|节点)\s*[A-Za-z0-9\-甲乙丙丁一二三]+"
    ),
    re.compile(r"(?:[A-Za-z][A-Za-z0-9\-]{0,6}|甲|乙|丙|主机|备机)型?(?:设备|方案|机组|系统)"),
    re.compile(r"(?<![\u4e00-\u9fffA-Za-z0-9])(?:主机|备机)(?![\u4e00-\u9fffA-Za-z0-9])"),
    re.compile(r"(?:冷储区|库区|试验区|实验室|机房|车间|冷库)"),
)

@dataclass(frozen=True)
class MetricSpec:
    metric_id: str
    domain: str
    aliases: tuple[str, ...]
    parent_group: str | None = None
    is_generic: bool = False
    qualifier_label: str | None = None
    missing_hint: str | None = None


# 细粒度指标词典：domain 仅用于候选定位，只有同一 metric_id 才是可比等义指标
_METRIC_SPECS: tuple[MetricSpec, ...] = (
    # 时长与交付周期（细分连续运行 / 响应 / 停机 / 交货 / 联调 / 工期 / 泛化交付）
    MetricSpec(
        "continuous_runtime",
        "time",
        ("连续运行时长", "连续运行时间", "连续工作时长", "连续工作时间", "连续运行", "连续工作"),
    ),
    MetricSpec(
        "response_time",
        "time",
        ("响应时长", "响应时间", "响应延迟", "接口延迟", "延迟时间"),
    ),
    MetricSpec(
        "downtime",
        "time",
        ("故障恢复时间", "停机时间", "停机时长", "恢复时间", "中断时间", "宕机时间"),
    ),
    MetricSpec(
        "runtime_general",
        "time",
        ("运行时长", "运行时间", "工作时长", "工作时间"),
    ),
    MetricSpec(
        "acceptance_duration",
        "time",
        ("验收时长", "验收时间", "测试时长", "试验时长"),
    ),
    MetricSpec(
        "delivery_lead_time",
        "time",
        ("交货周期", "交货期限", "交货期", "到货周期", "到货期限", "供货周期", "到货"),
        parent_group="delivery",
        qualifier_label="交货环节",
    ),
    MetricSpec(
        "integration_cycle",
        "time",
        ("联调周期", "完成联调", "联调时间", "调试周期"),
        parent_group="delivery",
        qualifier_label="联调环节",
    ),
    MetricSpec(
        "construction_period",
        "time",
        ("施工周期", "工期"),
        parent_group="delivery",
        qualifier_label="工期环节",
    ),
    MetricSpec(
        "delivery_generic",
        "time",
        ("交付周期", "交付期限"),
        parent_group="delivery",
        is_generic=True,
        missing_hint="未说明具体是交货周期、联调周期还是整体交付环节",
    ),
    MetricSpec("warranty_period", "time", ("质保期", "保修期", "维保期")),
    # 质量与误差率（严禁误报/漏报、准确率/精确率混同）
    MetricSpec("false_positive_rate", "ratio", ("误报率", "假阳性率"), parent_group="error_rate"),
    MetricSpec("false_negative_rate", "ratio", ("漏报率", "假阴性率"), parent_group="error_rate"),
    MetricSpec("error_rate", "ratio", ("错误率",), parent_group="error_rate"),
    MetricSpec("fault_rate", "ratio", ("故障率",), parent_group="error_rate"),
    MetricSpec("failure_rate", "ratio", ("失效率", "失败率"), parent_group="error_rate"),
    MetricSpec("accuracy_rate", "ratio", ("准确率", "正确率"), parent_group="eval_rate"),
    MetricSpec("precision_rate", "ratio", ("精确率", "查准率"), parent_group="eval_rate"),
    MetricSpec("recall_rate", "ratio", ("召回率", "检出率", "覆盖率"), parent_group="eval_rate"),
    MetricSpec("pass_rate", "ratio", ("一次性通过率", "合格率", "通过率", "达标率")),
    MetricSpec("availability_rate", "ratio", ("可用率", "开机率", "在线率")),
    # 增长与占比（严禁同比/环比混同）
    MetricSpec(
        "yoy_growth_rate",
        "ratio",
        ("同比增长率", "同比增速", "同比增幅", "同比增长"),
        parent_group="growth_rate",
        qualifier_label="同比",
    ),
    MetricSpec(
        "mom_growth_rate",
        "ratio",
        ("环比增长率", "环比增速", "环比增幅", "环比增长"),
        parent_group="growth_rate",
        qualifier_label="环比",
    ),
    MetricSpec(
        "growth_rate_generic",
        "ratio",
        ("增长率", "增速", "增幅", "涨幅", "提升幅度", "提高幅度"),
        parent_group="growth_rate",
        is_generic=True,
        missing_hint="未说明是同比增长率还是环比增长率",
    ),
    MetricSpec("decline_rate", "ratio", ("下降幅度", "降低幅度", "降幅", "跌幅")),
    MetricSpec("share_ratio", "ratio", ("占比", "比例", "比重", "份额")),
    # 利润、营收与预算/报价（严禁净利润/毛利润混同；严禁预算约束与方案报价混为同一事实）
    MetricSpec("net_profit", "currency", ("净利润", "净利"), parent_group="profit", qualifier_label="净利润"),
    MetricSpec("gross_profit", "currency", ("毛利润", "毛利"), parent_group="profit", qualifier_label="毛利润"),
    MetricSpec("operating_profit", "currency", ("营业利润",), parent_group="profit", qualifier_label="营业利润"),
    MetricSpec(
        "profit_generic",
        "currency",
        ("利润",),
        parent_group="profit",
        is_generic=True,
        missing_hint="未说明是净利润、毛利润还是营业利润",
    ),
    MetricSpec("revenue", "currency", ("营业收入", "总营收", "营收", "收入", "销售额")),
    MetricSpec(
        "budget_limit",
        "currency",
        ("采购预算", "项目预算", "总预算", "预算金额", "预算"),
        parent_group="budget_vs_quote",
        qualifier_label="预算限制",
    ),
    MetricSpec(
        "quote_total_price",
        "currency",
        ("含税总价", "未税总价", "不含税总价", "合同总价", "总报价", "总价"),
        parent_group="budget_vs_quote",
        qualifier_label="总价报价",
    ),
    MetricSpec(
        "quote_unit_price",
        "currency",
        ("单套报价", "单套价格", "单价"),
        parent_group="budget_vs_quote",
        qualifier_label="单价报价",
    ),
    MetricSpec(
        "quote_generic",
        "currency",
        ("方案报价", "投标报价", "含税报价", "未税报价", "报价", "合同金额", "采购金额", "金额"),
        parent_group="budget_vs_quote",
        qualifier_label="方案报价",
    ),
    MetricSpec(
        "cost_expense",
        "currency",
        ("采购成本", "运维费用", "成本", "费用"),
        parent_group="budget_vs_quote",
        qualifier_label="成本费用",
    ),
    # 温度（细分工作/存储/环境/表面工况与泛化温度）
    MetricSpec(
        "operating_temp",
        "temperature",
        ("工作温度", "运行温度"),
        parent_group="temperature",
        qualifier_label="工作工况",
    ),
    MetricSpec(
        "storage_temp",
        "temperature",
        ("存储温度", "储存温度", "贮存温度"),
        parent_group="temperature",
        qualifier_label="存储工况",
    ),
    MetricSpec(
        "ambient_temp",
        "temperature",
        ("环境温度",),
        parent_group="temperature",
        qualifier_label="环境工况",
    ),
    MetricSpec(
        "surface_temp",
        "temperature",
        ("表面温度",),
        parent_group="temperature",
        qualifier_label="表面工况",
    ),
    MetricSpec("temp_rise", "temperature", ("温升",), parent_group="temperature", qualifier_label="温升"),
    MetricSpec(
        "temp_generic",
        "temperature",
        ("温度",),
        parent_group="temperature",
        is_generic=True,
        missing_hint="未说明是工作温度、存储温度还是环境温度",
    ),
    # 存储与内存（细分内存/磁盘/剩余/总容量与泛化存储容量）
    MetricSpec(
        "memory_capacity",
        "storage",
        ("内存容量", "运行内存", "内存"),
        parent_group="storage_capacity",
        qualifier_label="内存介质",
    ),
    MetricSpec(
        "disk_capacity",
        "storage",
        ("磁盘容量", "硬盘容量", "固态硬盘容量", "磁盘空间", "硬盘空间", "磁盘", "硬盘"),
        parent_group="storage_capacity",
        qualifier_label="磁盘介质",
    ),
    MetricSpec(
        "storage_remaining",
        "storage",
        ("剩余存储容量", "可用存储容量", "剩余容量", "可用容量", "剩余存储空间", "可用存储空间"),
        parent_group="storage_capacity",
        qualifier_label="剩余容量",
    ),
    MetricSpec(
        "storage_total",
        "storage",
        ("总存储容量", "总容量"),
        parent_group="storage_capacity",
        qualifier_label="总容量",
    ),
    MetricSpec(
        "storage_generic",
        "storage",
        ("存储容量", "存储空间", "容量"),
        parent_group="storage_capacity",
        is_generic=True,
        missing_hint="未说明是剩余容量还是总容量",
    ),
    # 质量、功率、吞吐
    MetricSpec("load_mass", "mass", ("最大载荷", "额定载荷", "载荷", "承重", "重量", "质量")),
    MetricSpec("power", "power", ("额定功率", "最大功耗", "功耗", "功率")),
    MetricSpec("throughput", "throughput", ("吞吐量", "并发量", "处理能力")),
)

_TAX_PRE_RE = re.compile(r"(?:所得税前|税前)")
_TAX_POST_RE = re.compile(r"(?:所得税后|税后)")

_FALLBACK_METRIC_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z]{1,8}(?:准确率|合格率|通过率|转化率|留存率|故障率|误报率|毛利率|净利率|速率|效率|比例|占比|浓度|压力|电压|电流|功率|功耗|体积|面积|噪声|噪音|时长|时间|周期|延迟|预算|费用|成本|金额|温度|容量|载荷|湿度|(?<!概)率|度|量))"
)
_METRIC_PREFIX_STRIP_RE = re.compile(
    r"^(?:的|为|是|有|达|到|要求|规定|保持|实测|平均|均值|最大|最高|最小|最低|总|人均|总体|全样本|含税|未税|不含税|计划|预计|实际)+"
)

_SAMPLE_OVERALL_RE = re.compile(
    r"(?:总体样本|全量样本|整体样本|全体样本|全样本|总样本|总体数据|论文总体|全口径样本|全口径)"
)
_SAMPLE_SUB_RE = re.compile(
    r"(?:[^\s，。；！？在按对仅及与的]{1,6}子样本|子样本|分组样本|局部样本|对照组|实验组|测试集|训练集|验证集)"
)

_TAX_EXCLUDE_RE = re.compile(r"(?:不含税|未税)")
_TAX_INCLUDE_RE = re.compile(r"(?:含税|价税合计)")
_AGG_PER_CAPITA_RE = re.compile(r"(?:人均|单台|单套|户均)")
_AGG_TOTAL_RE = re.compile(r"(?:总量|总计|合计|总预算|总额)")
_STAT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("月均", re.compile(r"(?:月平均值?|月均|每月平均)")),
    ("年均", re.compile(r"(?:年平均值?|年均|每年平均)")),
    ("日均", re.compile(r"(?:日平均值?|日均|每日平均)")),
    ("月末", re.compile(r"(?:月末|月底)")),
    ("年末", re.compile(r"(?:年末|年底)")),
    ("期初", re.compile(r"(?:期初)")),
    ("期末", re.compile(r"(?:期末)")),
    ("平均", re.compile(r"(?:平均值|平均|均值)")),
    ("最大", re.compile(r"(?:最大值|峰值|最高值|最大(?!程度|化|载荷|承重|功率|容量))")),
    ("最小", re.compile(r"(?:最小值|谷值|最低值)")),
    ("中位数", re.compile(r"(?:中位数|中位值|中位)")),
    ("分位数", re.compile(r"(?:P99|P95|P90|P50|第?\d{1,2}百分位(?:数|值)?|分位数)")),
)
_PLAN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "目标",
        re.compile(
            r"(?:计划值|计划指标|计划目标|计划预算|预计值|目标值"
            r"|目标(?=(?:交付|交货|响应|运行|存储|内存|磁盘|采购|项目|预算|报价|利润|营收|收入|成本|费用|增长|准确|精确|合格|通过|召回|误报|漏报|故障|可用|吞吐|载荷|温度|工期|周期|时长|时间|金额)))"
        ),
    ),
    ("实际", re.compile(r"(?:实际值|实测值|实际达成|实测|实际)")),
)

# 单位规范化词典：ASCII 符号保持大小写敏感，禁止将 GB 与 Gb、GiB 混同
_UNIT_SPECS: list[tuple[str, str, str, Decimal]] = [
    ("个百分点", "percentage_point", "百分点", Decimal("1")),
    ("百分点", "percentage_point", "百分点", Decimal("1")),
    ("pp", "percentage_point", "百分点", Decimal("1")),
    ("％", "percent", "%", Decimal("1")),
    ("%", "percent", "%", Decimal("1")),
    ("工作日", "workday", "工作日", Decimal("1")),
    ("自然日", "calendar_day", "自然日", Decimal("1")),
    ("日历日", "calendar_day", "自然日", Decimal("1")),
    ("交易日", "trading_day", "交易日", Decimal("1")),
    ("毫秒", "duration_exact", "秒", Decimal("0.001")),
    ("小时", "duration_exact", "秒", Decimal("3600")),
    ("分钟", "duration_exact", "秒", Decimal("60")),
    ("min", "duration_exact", "秒", Decimal("60")),
    ("sec", "duration_exact", "秒", Decimal("1")),
    ("ms", "duration_exact", "秒", Decimal("0.001")),
    ("hr", "duration_exact", "秒", Decimal("3600")),
    ("秒", "duration_exact", "秒", Decimal("1")),
    ("h", "duration_exact", "秒", Decimal("3600")),
    ("s", "duration_exact", "秒", Decimal("1")),
    ("亿元", "currency_cny", "元", Decimal("100000000")),
    ("万元", "currency_cny", "元", Decimal("10000")),
    ("元", "currency_cny", "元", Decimal("1")),
    ("美元", "currency_usd", "USD", Decimal("1")),
    ("USD", "currency_usd", "USD", Decimal("1")),
    ("毫克", "mass_exact", "克", Decimal("0.001")),
    ("千克", "mass_exact", "克", Decimal("1000")),
    ("公斤", "mass_exact", "克", Decimal("1000")),
    ("mg", "mass_exact", "克", Decimal("0.001")),
    ("kg", "mass_exact", "克", Decimal("1000")),
    ("克", "mass_exact", "克", Decimal("1")),
    ("吨", "mass_exact", "克", Decimal("1000000")),
    ("g", "mass_exact", "克", Decimal("1")),
    ("t", "mass_exact", "克", Decimal("1000000")),
    ("毫米", "length_exact", "毫米", Decimal("1")),
    ("厘米", "length_exact", "毫米", Decimal("10")),
    ("千米", "length_exact", "毫米", Decimal("1000000")),
    ("公里", "length_exact", "毫米", Decimal("1000000")),
    ("mm", "length_exact", "毫米", Decimal("1")),
    ("cm", "length_exact", "毫米", Decimal("10")),
    ("km", "length_exact", "毫米", Decimal("1000000")),
    ("米", "length_exact", "毫米", Decimal("1000")),
    ("m", "length_exact", "毫米", Decimal("1000")),
    ("摄氏度", "temperature_c", "℃", Decimal("1")),
    ("°C", "temperature_c", "℃", Decimal("1")),
    ("℃", "temperature_c", "℃", Decimal("1")),
    ("华氏度", "temperature_f", "℉", Decimal("1")),
    ("°F", "temperature_f", "℉", Decimal("1")),
    ("℉", "temperature_f", "℉", Decimal("1")),
    ("开尔文", "temperature_k", "K", Decimal("1")),
    ("K", "temperature_k", "K", Decimal("1")),
    ("TiB", "storage_bin_bytes", "B_bin", Decimal(1024) ** 4),
    ("GiB", "storage_bin_bytes", "B_bin", Decimal(1024) ** 3),
    ("MiB", "storage_bin_bytes", "B_bin", Decimal(1024) ** 2),
    ("KiB", "storage_bin_bytes", "B_bin", Decimal(1024)),
    ("PiB", "storage_bin_bytes", "B_bin", Decimal(1024) ** 5),
    ("PB", "storage_dec_bytes", "B", Decimal(1000) ** 5),
    ("TB", "storage_dec_bytes", "B", Decimal(1000) ** 4),
    ("GB", "storage_dec_bytes", "B", Decimal(1000) ** 3),
    ("MB", "storage_dec_bytes", "B", Decimal(1000) ** 2),
    ("KB", "storage_dec_bytes", "B", Decimal(1000)),
    ("B", "storage_dec_bytes", "B", Decimal("1")),
    ("Gbps", "storage_bits", "bps", Decimal(1000) ** 3),
    ("Mbps", "storage_bits", "bps", Decimal(1000) ** 2),
    ("Kbps", "storage_bits", "bps", Decimal(1000)),
    ("bps", "storage_bits", "bps", Decimal("1")),
    ("Gb", "storage_bits", "b", Decimal(1000) ** 3),
    ("Mb", "storage_bits", "b", Decimal(1000) ** 2),
    ("kb", "storage_bits", "b", Decimal(1000)),
    ("个月", "month", "个月", Decimal("1")),
    ("月", "month", "个月", Decimal("1")),
    ("天", "day_unspecified", "天/日", Decimal("1")),
    ("日", "day_unspecified", "天/日", Decimal("1")),
]
_UNIT_LOOKUP = {u: (u, fam, canon, mult) for u, fam, canon, mult in _UNIT_SPECS}
_UNIT_ALTERNATIVES = "|".join(
    re.escape(u) for u, *_ in sorted(_UNIT_SPECS, key=lambda item: len(item[0]), reverse=True)
)

_UNSUPPORTED_CN_UNITS = (
    "毫升", "微升", "公升", "升", "千焦", "兆焦", "焦耳", "千瓦时", "度电",
    "千牛", "牛顿", "兆帕", "千帕", "帕斯卡", "赫兹", "分贝", "流明", "勒克斯", "转/分", "次/秒",
)
_UNSUPPORTED_CN_ALT = "|".join(re.escape(u) for u in _UNSUPPORTED_CN_UNITS)
_UNKNOWN_UNIT_RE = re.compile(
    rf"^\s*(?:({_UNSUPPORTED_CN_ALT})(?![A-Za-z0-9\u4e00-\u9fff])"
    r"|([A-Za-zµμΩ℃°℉]+(?:/[A-Za-z\u4e00-\u9fff]+)?)(?![A-Za-z0-9_]))"
)
_NON_UNIT_WORDS = frozenset({"and", "or", "to", "of", "in", "for", "with", "vs", "VS", "the", "a", "an"})

_SIGNED_NUM = r"[+\-\u2212\uff0d]?\d+(?:,\d{3})*(?:\.\d+)?"
_KNOWN_UNIT_AFTER = rf"(?:个\s*(?=(?:工作日|自然日|日历日|交易日|小时|月)))?({_UNIT_ALTERNATIVES})(?![A-Za-z0-9_])"

_RANGE_RE = re.compile(
    rf"(?<![A-Za-z0-9.+\-\u2212\uff0d])({_SIGNED_NUM})\s*(?:~|～|至|到|—|–|(?<=\d)-(?=\d)|\s-\s)\s*({_SIGNED_NUM})(?:\s*{_KNOWN_UNIT_AFTER})?(?![A-Za-z0-9.])"
)
_NUMBER_RE = re.compile(
    rf"(?<![A-Za-z0-9.+\-\u2212\uff0d])({_SIGNED_NUM})(?:\s*{_KNOWN_UNIT_AFTER})?(?![A-Za-z0-9.])"
)

# 豁免/否定、双否界限与比较算子
_NEGATION_PAT = re.compile(
    r"(?:并未规定|未规定|并未要求|未要求|未强制|不必|不用|无需|无须|不需要|无必要|免于|免除|可不"
    r"|不再强制要求|不再要求|不再需要|不强制|不要求|不作.{0,4}要求|不设.{0,4}(?:要求|限制|上限|下限|门槛)"
    r"|取消了?|并非|未设定|没有规定|没有要求|不适用|无此要求|不限制|不受.{0,4}限制)"
)
_CONTRAST_TURN_RE = re.compile(r"(?:但|不过|而是|改为|然而)")

_OP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("negated", _NEGATION_PAT),
    (">=", re.compile(r"(?:不得少于|不得低于|不少于|不低于|至少|最低(?:为|要求)?|下限(?:为|是)?|>=|≥)")),
    ("<=", re.compile(r"(?:不得超过|不得高于|不得多于|不超过|不高于|不多于|最多|至多|上限(?:为|是)?|<=|≤)")),
    (">", re.compile(r"(?:严格大于|大于|高于|超过|多于|>)")),
    ("<", re.compile(r"(?:严格小于|小于|低于|少于|<)")),
]
_SUFFIX_BOUND_RE = re.compile(
    r"^\s*(以上(?!内容)|以下|以内|内(?=(?:到货|交付|完成|响应|回复|送达|验收|供货|修复|解决|处理|发货|提供|，|。|；|$)))"
)
_NORMATIVE_VERB_RE = re.compile(r"(?:必须|应当|应该|须|需|要求|规定|标准为|设定为|固定为|应满足|不得)")


@dataclass
class TimeSpan:
    quote: str
    start: int
    end: int
    value: str
    year_norm: str
    phase_norm: str
    phase_quote: str | None
    phase_start: int | None
    phase_end: int | None


@dataclass
class Candidate:
    quote: str
    start: int
    end: int
    number_start: int
    number_end: int
    raw_value: str
    value: Decimal
    range_high: Decimal | None
    unit: str | None
    unit_family: str | None
    unit_supported: bool
    canonical_unit: str | None
    canonical_value: Decimal
    canonical_high: Decimal | None
    operator: str
    negated: bool
    is_normative: bool
    clause_start: int
    clause_end: int
    clause_text: str
    sentence_start: int
    sentence_end: int


def span_field(text: str, start: int, end: int, value: str | None = None) -> dict[str, Any]:
    quote = text[start:end]
    return {
        "value": quote if value is None else value,
        "quote": quote,
        "start": start,
        "end": end,
    }


def _overlaps(a_start: int, a_end: int, spans: list[tuple[int, int]]) -> bool:
    return any(a_start < b_end and a_end > b_start for b_start, b_end in spans)


def _split_phase_from_time(text: str, s: int, e: int) -> tuple[str, str, str | None, int | None, int | None]:
    raw = text[s:e]
    m_phase = _PHASE_ONLY_RE.search(raw)
    if not m_phase:
        return re.sub(r"\s+", "", raw), "", None, None, None
    ps = s + m_phase.start()
    pe = s + m_phase.end()
    phase_q = text[ps:pe]
    phase_norm = re.sub(r"\s+", "", phase_q)
    year_part = re.sub(r"\s+", "", raw[: m_phase.start()])
    return year_part, phase_norm, phase_q, ps, pe


def extract_protected_and_time_spans(text: str) -> tuple[list[tuple[int, int]], list[TimeSpan]]:
    """阶段 1：优先保护结构编号，并收集原文全部时间与验收阶段片段（不预先绑定单一时期）。"""
    protected: list[tuple[int, int]] = []
    for pat in _STRUCTURAL_RE_LIST:
        for m in pat.finditer(text):
            s, e = m.span()
            if not _overlaps(s, e, protected):
                protected.append((s, e))

    time_spans: list[TimeSpan] = []
    time_occupied: list[tuple[int, int]] = list(protected)

    for pat in (_TIME_RANGE_RE, _TIME_YEAR_RE):
        for m in pat.finditer(text):
            s, e = m.span()
            if _overlaps(s, e, time_occupied):
                continue
            time_occupied.append((s, e))
            year_norm, phase_norm, pq, ps, pe = _split_phase_from_time(text, s, e)
            time_spans.append(
                TimeSpan(
                    quote=text[s:e],
                    start=s,
                    end=e,
                    value=re.sub(r"\s+", "", text[s:e]),
                    year_norm=year_norm,
                    phase_norm=phase_norm,
                    phase_quote=pq,
                    phase_start=ps,
                    phase_end=pe,
                )
            )

    for m in _PHASE_ONLY_RE.finditer(text):
        s, e = m.span()
        if _overlaps(s, e, time_occupied):
            continue
        time_occupied.append((s, e))
        q = text[s:e]
        pn = re.sub(r"\s+", "", q)
        time_spans.append(
            TimeSpan(
                quote=q,
                start=s,
                end=e,
                value=pn,
                year_norm="",
                phase_norm=pn,
                phase_quote=q,
                phase_start=s,
                phase_end=e,
            )
        )

    time_spans.sort(key=lambda t: t.start)
    excluded = list(time_occupied)
    return excluded, time_spans


def _bounds(text: str, pos: int, splitter: re.Pattern[str]) -> tuple[int, int]:
    left = 0
    for m in splitter.finditer(text, 0, pos):
        left = m.end()
    m_right = splitter.search(text, pos)
    right = m_right.start() if m_right else len(text)
    return left, right


def _detect_operator(
    text: str,
    clause_start: int,
    num_start: int,
    num_end: int,
    clause_end: int,
) -> tuple[str, bool, bool, int, int]:
    prefix = text[clause_start:num_start]
    matches: list[tuple[int, str, int, int]] = []
    for op, pat in _OP_PATTERNS:
        for m in pat.finditer(prefix):
            matches.append((m.end(), op, clause_start + m.start(), clause_start + m.end()))

    has_normative_verb = bool(_NORMATIVE_VERB_RE.search(prefix))
    if matches:
        neg_matches = [item for item in matches if item[1] == "negated"]
        non_neg = [item for item in matches if item[1] != "negated"]
        # 同分句若没有转折连词推翻否定，以最后一次或外层否定为准
        if neg_matches:
            last_neg = neg_matches[-1]
            tail_after_neg = text[last_neg[3] : num_start]
            if not _CONTRAST_TURN_RE.search(tail_after_neg):
                return "negated", True, False, last_neg[2], num_end
        if non_neg:
            latest = max(non_neg, key=lambda item: item[0])
            return latest[1], False, True, latest[2], num_end

    suffix_text = text[num_end:clause_end]
    m_suf = _SUFFIX_BOUND_RE.match(suffix_text)
    if m_suf:
        token = m_suf.group(1)
        end_pos = num_end + m_suf.end()
        return (">=" if token == "以上" else "<="), False, True, num_start, end_pos

    return "==", False, has_normative_verb, num_start, num_end


def _parse_decimal(raw: str) -> Decimal | None:
    cleaned = raw.replace(",", "").replace("\u2212", "-").replace("\uff0d", "-")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _resolve_unit(text: str, raw_unit: str | None, base_end: int) -> tuple[str | None, str | None, bool, str | None, Decimal, int]:
    if raw_unit:
        spec = _UNIT_LOOKUP.get(raw_unit.strip())
        if spec is None:
            clean = raw_unit.strip()
            return clean, f"unsupported:{clean}", False, clean, Decimal("1"), base_end
        u, fam, canon, mult = spec
        return u, fam, True, canon, mult, base_end

    # 检测邻近未支持科学/工程单位，防止误当无量纲相等
    tail = text[base_end : min(len(text), base_end + 18)]
    m_unk = _UNKNOWN_UNIT_RE.match(tail)
    if m_unk:
        token = (m_unk.group(1) or m_unk.group(2) or "").strip()
        if token and token not in _NON_UNIT_WORDS and len(token) <= 12:
            # 排除紧跟的英语连接词后保留真实未知单位（如 kWh, MPa, dB, 次/秒）
            return token, f"unsupported:{token}", False, token, Decimal("1"), base_end + m_unk.end()

    return None, None, True, None, Decimal("1"), base_end


def extract_candidates(text: str, excluded: list[tuple[int, int]]) -> list[Candidate]:
    """阶段 2：抽取全部候选数值、正负号、区间与精确单位。"""
    taken_spans: list[tuple[int, int]] = list(excluded)
    candidates: list[Candidate] = []

    for m in _RANGE_RE.finditer(text):
        ns, raw_ne = m.span()
        if _overlaps(ns, raw_ne, taken_spans):
            continue
        low = _parse_decimal(m.group(1))
        high = _parse_decimal(m.group(2))
        if low is None or high is None:
            continue
        unit, fam, supported, canon, mult, ne = _resolve_unit(text, m.group(3), raw_ne)
        cs, ce = _bounds(text, ns, _CLAUSE_SPLIT_RE)
        ss, se = _bounds(text, ns, _SENTENCE_SPLIT_RE)
        op, negated, is_norm, qs, qe = _detect_operator(text, cs, ns, ne, ce)
        if not negated:
            op = "range"
            is_norm = True
        taken_spans.append((ns, ne))
        candidates.append(
            Candidate(
                quote=text[qs:qe],
                start=qs,
                end=qe,
                number_start=ns,
                number_end=ne,
                raw_value=f"{m.group(1)}~{m.group(2)}",
                value=min(low, high),
                range_high=max(low, high),
                unit=unit,
                unit_family=fam,
                unit_supported=supported,
                canonical_unit=canon,
                canonical_value=min(low, high) * mult,
                canonical_high=max(low, high) * mult,
                operator=op,
                negated=negated,
                is_normative=is_norm,
                clause_start=cs,
                clause_end=ce,
                clause_text=text[cs:ce],
                sentence_start=ss,
                sentence_end=se,
            )
        )

    for m in _NUMBER_RE.finditer(text):
        ns, raw_ne = m.span()
        if _overlaps(ns, raw_ne, taken_spans):
            continue
        val = _parse_decimal(m.group(1))
        if val is None:
            continue
        unit, fam, supported, canon, mult, ne = _resolve_unit(text, m.group(2), raw_ne)
        cs, ce = _bounds(text, ns, _CLAUSE_SPLIT_RE)
        ss, se = _bounds(text, ns, _SENTENCE_SPLIT_RE)
        op, negated, is_norm, qs, qe = _detect_operator(text, cs, ns, ne, ce)
        taken_spans.append((ns, ne))
        candidates.append(
            Candidate(
                quote=text[qs:qe],
                start=qs,
                end=qe,
                number_start=ns,
                number_end=ne,
                raw_value=m.group(1),
                value=val,
                range_high=None,
                unit=unit,
                unit_family=fam,
                unit_supported=supported,
                canonical_unit=canon,
                canonical_value=val * mult,
                canonical_high=None,
                operator=op,
                negated=negated,
                is_normative=is_norm,
                clause_start=cs,
                clause_end=ce,
                clause_text=text[cs:ce],
                sentence_start=ss,
                sentence_end=se,
            )
        )

    candidates.sort(key=lambda c: c.number_start)
    return candidates


def _focus_tokens(focus: str) -> list[str]:
    clean = re.sub(r"\s+", "", focus)
    if not clean:
        return []
    tokens: list[str] = [clean]
    if len(clean) >= 2:
        for i in range(len(clean) - 1):
            bg = clean[i : i + 2]
            if bg not in tokens:
                tokens.append(bg)
    return tokens


def focus_domain(focus: str) -> str | None:
    if any(k in focus for k in ("时", "天", "日", "周期", "期限", "工期", "响应", "运行", "时长", "延迟")):
        return "time"
    if any(k in focus for k in ("预算", "金额", "费用", "成本", "价格", "价款", "元", "营收", "利润")):
        return "currency"
    if any(k in focus for k in ("率", "比例", "占比", "百分点", "增长", "提高", "下降", "幅度")):
        return "ratio"
    if any(k in focus for k in ("温度", "温升", "℃", "摄氏", "华氏")):
        return "temperature"
    if any(k in focus for k in ("存储", "磁盘", "内存", "容量", "空间")):
        return "storage"
    if any(k in focus for k in ("重量", "质量", "载荷", "承重", "克", "吨")):
        return "mass"
    if any(k in focus for k in ("长度", "距离", "厚度", "高度", "尺寸")):
        return "length"
    return None


def family_domain(fam: str | None) -> str | None:
    if not fam:
        return None
    if fam in ("duration_exact", "workday", "calendar_day", "trading_day", "day_unspecified", "month"):
        return "time"
    if fam in ("currency_cny", "currency_usd"):
        return "currency"
    if fam in ("percent", "percentage_point"):
        return "ratio"
    if fam in ("temperature_c", "temperature_f", "temperature_k"):
        return "temperature"
    if fam in ("storage_dec_bytes", "storage_bin_bytes", "storage_bits"):
        return "storage"
    if fam == "mass_exact":
        return "mass"
    if fam == "length_exact":
        return "length"
    return None


def _domain_match(focus: str, fam: str | None) -> int:
    f_dom = focus_domain(focus)
    c_dom = family_domain(fam)
    if not f_dom or not c_dom:
        return 0
    return 2 if f_dom == c_dom else -3


def _score_candidate(text: str, cand: Candidate, focus: str, tokens: list[str]) -> int:
    score = 0
    local_start = max(cand.clause_start, cand.start - 16)
    local_text = re.sub(r"\s+", "", text[local_start : cand.end])
    if tokens and tokens[0] in local_text:
        score += 6
    bg_hits = sum(1 for bg in tokens[1:] if bg in local_text)
    score += min(bg_hits, 4) * 2
    score += _domain_match(focus, cand.unit_family)
    if cand.unit is not None:
        score += 1
    return score


def select_candidate(
    text: str,
    candidates: list[Candidate],
    focus: str,
    explicit_span: TextSpanInput | None,
) -> tuple[Candidate | None, bool, bool]:
    """阶段 3：按用户目标与显式选区选数；返回 (选定候选, 是否需用户选择, 是否主题明显不相关)。"""
    if explicit_span is not None:
        if explicit_span.start < 0 or explicit_span.end > len(text) or explicit_span.end <= explicit_span.start:
            raise PaError(422, "invalid_span", "所选区间超出当前摘录文本范围")
        matched = [
            c
            for c in candidates
            if c.number_start < explicit_span.end and c.number_end > explicit_span.start
        ]
        if len(matched) != 1:
            raise PaError(422, "invalid_span", "所选区间必须精确对应单个数值候选")
        return matched[0], False, False

    if not candidates:
        return None, False, False

    tokens = _focus_tokens(focus)
    if len(candidates) == 1:
        cand = candidates[0]
        f_dom = focus_domain(focus)
        c_dom = family_domain(cand.unit_family)
        clause_compact = re.sub(r"\s+", "", cand.clause_text)
        has_token = any(tok in clause_compact for tok in tokens)
        if f_dom and c_dom and f_dom != c_dom and not has_token:
            return cand, False, True
        return cand, False, False

    scored = sorted(
        ((_score_candidate(text, c, focus, tokens), idx, c) for idx, c in enumerate(candidates)),
        key=lambda item: (-item[0], item[1]),
    )
    top_score, _, top_cand = scored[0]
    second_score = scored[1][0]
    same_family_close = (
        scored[1][2].unit_family == top_cand.unit_family
        and top_score - second_score < 4
    )
    if top_score == second_score or top_score - second_score < 2 or same_family_close:
        return None, True, False

    f_dom = focus_domain(focus)
    c_dom = family_domain(top_cand.unit_family)
    clause_compact = re.sub(r"\s+", "", top_cand.clause_text)
    if f_dom and c_dom and f_dom != c_dom and not any(t in clause_compact for t in tokens):
        return top_cand, False, True
    return top_cand, False, False


def _context_regions(text: str, cand: Candidate | None, all_cands: list[Candidate]) -> list[tuple[int, int]]:
    """构造以所选数值为中心的搜索区间顺序：同分句 -> 同句中无其他数字的前置/后置限定分句。"""
    if cand is None:
        return [(0, len(text))]
    regions: list[tuple[int, int]] = [(cand.clause_start, cand.clause_end)]
    other_cands = [c for c in all_cands if c is not cand]

    # 同句内位于 cand 之前的连续纯限定前置分句（如“2025 年初验，设备 A ...”）
    if cand.clause_start > cand.sentence_start:
        prefix_start = cand.clause_start
        for other in reversed(other_cands):
            if cand.sentence_start <= other.number_start < cand.clause_start:
                # 退到 other 所在分句的末尾之后
                prefix_start = max(prefix_start, other.clause_end + 1)
                break
        else:
            prefix_start = cand.sentence_start
        if prefix_start < cand.clause_start:
            regions.append((prefix_start, cand.clause_start))

    # 同句紧跟的纯括号补充或无数字尾随说明（如“100 万元（含税）”）
    if cand.clause_end < cand.sentence_end:
        suffix_end = cand.sentence_end
        for other in other_cands:
            if cand.clause_end < other.number_start <= cand.sentence_end:
                suffix_end = min(suffix_end, other.clause_start)
                break
        if suffix_end > cand.clause_end:
            regions.append((cand.clause_end, suffix_end))

    return regions


def _match_maximal_metric_specs(region: str, region_start: int) -> list[tuple[int, int, str, MetricSpec]]:
    """按最长依据词组优先匹配指标，避免短词（如“增长率”）吞并完整限定词（如“同比增长率”）。"""
    raw_hits: list[tuple[int, int, str, MetricSpec]] = []
    for spec in _METRIC_SPECS:
        for alias in spec.aliases:
            pos = 0
            while True:
                idx = region.find(alias, pos)
                if idx < 0:
                    break
                raw_hits.append((region_start + idx, region_start + idx + len(alias), alias, spec))
                pos = idx + 1

    maximal: list[tuple[int, int, str, MetricSpec]] = []
    for item in raw_hits:
        s0, e0, a0, _ = item
        contained = any(
            (s1 <= s0 and e0 <= e1 and (e1 - s1) > (e0 - s0))
            for s1, e1, _, _ in raw_hits
        )
        if not contained and item not in maximal:
            maximal.append(item)
    return maximal


def bind_context_for_side(
    text: str,
    *,
    focus: str,
    cand: Candidate | None,
    all_cands: list[Candidate],
    time_spans: list[TimeSpan],
) -> dict[str, Any]:
    """阶段 4：以选定数值为中心绑定对象、细粒度指标、时期、阶段、样本与口径（禁止跨越其他独立陈述或用 focus 补全原文缺失限定）。"""
    regions = _context_regions(text, cand, all_cands)

    # 1. 对象绑定（距离选定数值最近）
    entity: dict[str, Any] | None = None
    for rs, re_ in regions:
        region = text[rs:re_]
        hits = []
        for pat in _ENTITY_PATTERNS:
            for m in pat.finditer(region):
                hits.append((rs + m.start(), rs + m.end()))
        if hits:
            if cand is not None:
                hits.sort(key=lambda sp: (abs(sp[0] - cand.number_start), sp[0]))
            s, e = hits[0]
            entity = span_field(text, s, e, re.sub(r"\s+", "", text[s:e]).upper())
            break

    # 2. 时间与阶段绑定（仅限所选数值同分句或无干扰前置限定语）
    bound_time: TimeSpan | None = None
    for rs, re_ in regions:
        in_region = [t for t in time_spans if t.start >= rs and t.end <= re_]
        if in_region:
            in_region.sort(
                key=lambda t: (
                    0 if t.phase_norm else 1,
                    abs(t.start - cand.number_start) if cand else t.start,
                )
            )
            bound_time = in_region[0]
            break

    time_scope = (
        span_field(text, bound_time.start, bound_time.end, bound_time.value)
        if bound_time is not None
        else None
    )

    # 3. 细粒度指标与原文区间绑定（严禁从用户 focus 反向补全原文缺失限定）
    metric: dict[str, Any] | None = None
    metric_concept: str | None = None
    metric_spec: MetricSpec | None = None
    f_dom = focus_domain(focus)

    for rs, re_ in regions:
        region = text[rs:re_]
        found = _match_maximal_metric_specs(region, rs)
        if found:
            def _metric_rank(item: tuple[int, int, str, MetricSpec]) -> tuple[int, int, int, int]:
                ms, me, alias, spec = item
                dist = abs(cand.number_start - me) if cand else ms
                dom_match = 0 if (f_dom and spec.domain == f_dom) else 1
                focus_exact = 0 if alias == focus.strip() else 1
                return (dom_match, dist, -len(alias), focus_exact)

            found.sort(key=_metric_rank)
            ms, me, m_alias, chosen_spec = found[0]
            metric = span_field(text, ms, me, m_alias)
            metric_concept = chosen_spec.metric_id
            metric_spec = chosen_spec
            break

    if metric is None:
        for rs, re_ in regions:
            region = text[rs:re_]
            for m in _FALLBACK_METRIC_RE.finditer(region):
                raw_m = m.group(1)
                trimmed = _METRIC_PREFIX_STRIP_RE.sub("", raw_m)
                if trimmed:
                    offset = raw_m.rfind(trimmed)
                    ms = rs + m.start() + max(0, offset)
                    me = ms + len(trimmed)
                    raw_id = f"raw:{text[ms:me]}"
                    metric = span_field(text, ms, me, text[ms:me])
                    metric_concept = raw_id
                    metric_spec = MetricSpec(raw_id, f_dom or "unknown", (text[ms:me],))
                    break
            if metric is not None:
                break

    # 4. 样本范围与多维口径绑定
    sample_scope: dict[str, Any] | None = None
    for rs, re_ in regions:
        region = text[rs:re_]
        m_sub = _SAMPLE_SUB_RE.search(region)
        m_all = _SAMPLE_OVERALL_RE.search(region)
        if m_sub:
            s, e = rs + m_sub.start(), rs + m_sub.end()
            sample_scope = span_field(text, s, e, re.sub(r"\s+", "", text[s:e]))
            break
        if m_all:
            s, e = rs + m_all.start(), rs + m_all.end()
            sample_scope = span_field(text, s, e, "总体样本")
            break

    qualifiers: dict[str, dict[str, Any]] = {}
    if bound_time and bound_time.phase_norm and bound_time.phase_start is not None and bound_time.phase_end is not None:
        qualifiers["phase_scope"] = span_field(
            text, bound_time.phase_start, bound_time.phase_end, bound_time.phase_norm
        )

    if cand and cand.unit_family in ("workday", "calendar_day", "trading_day"):
        day_label = {"workday": "工作日", "calendar_day": "自然日", "trading_day": "交易日"}[cand.unit_family]
        idx = text.find(cand.unit or day_label, cand.number_start)
        if idx >= 0:
            qualifiers["day_basis"] = span_field(text, idx, idx + len(cand.unit or day_label), day_label)

    if cand and cand.unit_family in ("percent", "percentage_point"):
        ratio_label = "百分点" if cand.unit_family == "percentage_point" else "百分比"
        idx = text.find(cand.unit or "%", cand.number_start)
        if idx >= 0:
            qualifiers["ratio_basis"] = span_field(text, idx, idx + len(cand.unit or "%"), ratio_label)

    for rs, re_ in regions:
        region = text[rs:re_]
        if "tax_basis" not in qualifiers:
            m_ex = _TAX_EXCLUDE_RE.search(region)
            m_in = _TAX_INCLUDE_RE.search(region)
            if m_ex:
                qualifiers["tax_basis"] = span_field(text, rs + m_ex.start(), rs + m_ex.end(), "未税")
            elif m_in:
                qualifiers["tax_basis"] = span_field(text, rs + m_in.start(), rs + m_in.end(), "含税")
        if "pre_post_tax" not in qualifiers:
            m_pre = _TAX_PRE_RE.search(region)
            m_post = _TAX_POST_RE.search(region)
            if m_pre:
                qualifiers["pre_post_tax"] = span_field(text, rs + m_pre.start(), rs + m_pre.end(), "税前")
            elif m_post:
                qualifiers["pre_post_tax"] = span_field(text, rs + m_post.start(), rs + m_post.end(), "税后")
        if "agg_basis" not in qualifiers:
            m_per = _AGG_PER_CAPITA_RE.search(region)
            m_tot = _AGG_TOTAL_RE.search(region)
            if m_per:
                qualifiers["agg_basis"] = span_field(text, rs + m_per.start(), rs + m_per.end(), "人均")
            elif m_tot:
                qualifiers["agg_basis"] = span_field(text, rs + m_tot.start(), rs + m_tot.end(), "总量")
        if "stat_basis" not in qualifiers:
            for val, pat in _STAT_PATTERNS:
                m = pat.search(region)
                if m:
                    qualifiers["stat_basis"] = span_field(text, rs + m.start(), rs + m.end(), val)
                    break
        if "plan_basis" not in qualifiers:
            for val, pat in _PLAN_PATTERNS:
                m = pat.search(region)
                if m:
                    qualifiers["plan_basis"] = span_field(text, rs + m.start(), rs + m.end(), val)
                    break

    return {
        "entity": entity,
        "metric": metric,
        "metric_concept": metric_concept,
        "metric_spec": metric_spec,
        "time_scope": time_scope,
        "time_obj": bound_time,
        "sample_scope": sample_scope,
        "qualifiers": qualifiers,
    }
