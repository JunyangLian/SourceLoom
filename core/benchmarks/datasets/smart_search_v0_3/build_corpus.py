"""构建并冻结 `smart_search_v0_3` 独立盲测集（16 题全新自然查询 `R01–R16`，不与 v0.1 / v0.2 重叠）。

原则：
1. 绝不修改或覆盖 `smart_search_v0_1` 与 `smart_search_v0_2` 下的任何语料、标注与结果；
2. 独立覆盖四大验收焦点：
   - 办公文件身份与状态冲突（草稿、模板、征求意见稿、异类文书、防误杀）；
   - 中文词内连接字保护与复合主题（主题对象 + 分析维度）拆分及专名守卫；
   - 跨页方法证据、定语型方法与口语双语；
   - 多轮追问零调用与硬无答案近似负例；
3. 全部样例默认归入 `split="blind"`，生成后冻结真值，出盲测结果后禁止针对调参。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
CORPUS = BASE / "corpus"
V1_BASE = BASE.parent / "smart_search_v0_1"

sys.path.insert(0, str(V1_BASE))
from build_corpus import _write_docx, _write_pdf, _write_text  # noqa: E402


def build_v3_corpus() -> None:
    if CORPUS.exists():
        shutil.rmtree(CORPUS)

    # 1. 办公文件身份、状态栏、模板与会议纪要对照 (R01-R04, R11, R13, R14)
    _write_text(
        CORPUS / "plans" / "gateway_formal_plan_2025.md",
        """# 核心网关改造正式技术方案
说明：此前草稿已废止，现发布正式版，替代旧模板和征求意见稿。
正文：核心网关改造方案涵盖双活容灾架构设计与分阶段灰度切流机制，本正式技术方案自发布之日起实施。
""",
    )
    _write_text(
        CORPUS / "plans" / "gateway_plan_draft.md",
        """# 核心网关改造正式技术方案（草稿）
状态：草稿，仅供架构评审小组审阅，尚未生效。
正文：本核心网关改造正式技术方案草案列出初步双活切换与灰度发布建议。
""",
    )
    _write_text(
        CORPUS / "plans" / "gateway_plan_opinion.md",
        """# 核心网关改造正式技术方案（征求意见稿）
状态：征求意见稿，暂未定稿，不作正式技术方案执行依据。
正文：广泛征求运维对核心网关改造及灰度切流的调整意见。
""",
    )
    _write_text(
        CORPUS / "plans" / "gateway_plan_template.md",
        """# 技术方案标准模板
用途：通用模板文本，使用前请替换核心网关改造及正式技术方案具体参数。
""",
    )
    _write_text(
        CORPUS / "plans" / "gateway_review_minutes.md",
        """# 核心网关改造技术方案评审会议纪要
日期：2025年4月12日
说明：评审会议纪要记录了架构组围绕核心网关改造的正式技术方案提出的压测建议。
""",
    )

    _write_pdf(
        CORPUS / "office" / "cold_chain_approval_2025.pdf",
        [
            "冷链物流正式立项批复（2025年）\n文号：批复〔2025〕33号\n经审议，原则同意冷链物流园区一期项目正式立项批复，纳入年度重点投资计划。",
            "第二条 建设与温控标准\n冷链物流各冷库分区须配置双回路冷媒与实时温度在线监控系统。",
        ],
    )
    _write_text(
        CORPUS / "office" / "cold_chain_doc_pending.md",
        """# 冷链物流正式立项批复
状态：初稿，待财务复核，尚未生效。
正文：本正式立项批复初稿梳理冷链物流建设工期与预算测算口径。
""",
    )
    _write_docx(
        CORPUS / "office" / "cold_chain_eval_report.docx",
        [
            "2025年度冷链物流项目立项前评估报告",
            "说明：本文为评估报告，作为正式立项批复的前置参考材料，涵盖冷链物流经济效益测算。",
        ],
    )

    _write_text(
        CORPUS / "contracts" / "maintenance_contract_template.md",
        """# 设备维保合同模板
用途：标准合同模板范本，签约前请填写设备维保周期、响应SLA及甲乙双方主体。
""",
    )
    _write_docx(
        CORPUS / "contracts" / "maintenance_formal_contract_2025.docx",
        [
            "设备维保正式服务合同（2025年度）",
            "第一条 本正式合同约定机房设备维保响应时效、备件更换与季度巡检责任。",
        ],
    )
    _write_text(
        CORPUS / "office" / "procurement_review_minutes.md",
        """# 年度物资评审会议纪要
日期：2025年3月28日
纪要正文：本次评审会议纪要重点引用采购合同第七条验收及违约索赔条款，核定供应商履约边界。
""",
    )

    _write_docx(
        CORPUS / "contracts" / "yangtze_pearl_formal_service_2025.docx",
        [
            "正式服务协议（2025年度跨区干线物流）",
            "第一条 协议效力：本正式服务协议约定长三角和珠三角干线冷链运输服务标准与违约条款。",
            "第二条 签字生效：双方授权代表签署并加盖合同专用章后即时生效。",
        ],
        tables=[[
            ["区域", "物流报价", "违约条款"],
            ["长三角", "干线专车 8.4 万元/月", "按违约条款第5条执行延时赔付"],
            ["珠三角", "干线专车 7.9 万元/月", "按违约条款第5条执行货损赔付"],
        ]],
    )
    _write_text(
        CORPUS / "contracts" / "yangtze_pearl_service_draft.md",
        """# 正式服务协议（草稿）
状态：草稿，待物流运营与法务联合修改，尚未生效。
摘要：本正式服务协议草案对比长三角和珠三角物流报价，拟定违约条款框架。
""",
    )
    _write_docx(
        CORPUS / "contracts" / "yangtze_pearl_eval_report.docx",
        [
            "长三角与珠三角干线物流供应商报价专项评估报告",
            "说明：本文为评估报告，系正式服务协议签订前置比价材料，对比长三角与珠三角物流报价并附建议违约条款。",
        ],
    )

    _write_text(
        CORPUS / "contracts" / "biomed_cold_chain_draft.md",
        """# 正式服务协议（草稿）
状态：草稿，仅供合规部预审，尚未生效。
正文：本文件涉及生物医药冷链运输及质保条款建议。
""",
    )
    _write_text(
        CORPUS / "contracts" / "biomed_cold_chain_opinion.md",
        """# 正式服务协议（征求意见稿）
状态：征求意见稿，禁止用于正式签署。
正文：公开征询生物医药冷链承运商关于质保条款的意见。
""",
    )

    # 2. 中文词内连接字、复合主题与专名保护 (R05-R08, R15)
    _write_pdf(
        CORPUS / "papers" / "labor_employment_2025.pdf",
        [
            "城市群户籍改革与城镇劳动参与率研究\n发表时间：2025年3月\n学术期刊 · 中文论文\n摘要：本文分析户籍积分落户政策对中青年群体劳动参与率的中长期影响。",
            "第二节 实证回归结果\n机制检验表明，劳动力流动壁垒下降同步提升了区域就业率与家庭劳动参与率。",
        ],
    )
    _write_text(
        CORPUS / "papers" / "labor_participation_only_2025.md",
        """# 延退预期与劳动参与率动态变化
发表时间：2025年2月
学术期刊
摘要：本文利用微观调查数据考察城镇职工劳动参与率变动轨迹，侧重工时供给弹性。
""",
    )
    _write_text(
        CORPUS / "office" / "carbon_neutral_meeting_notice.md",
        """# 关于召开2025年重点园区碳中和推进专题会的通知
一、与会人员：各新能源研究组负责人与电网调度专家。
二、会议预算：本次碳中和专项研讨会的会议预算按差旅及会务定额报销。
三、其他事项：请与会人员提前准备汇报材料。
""",
    )
    _write_text(
        CORPUS / "office" / "carbon_peak_agenda_draft.md",
        """# 碳达峰工作调研会通知（草稿）
状态：草稿，尚未印发。
一、与会人员：气候政策组内部人员。
二、经费说明：暂不涉及碳中和专项会议预算。
""",
    )
    _write_text(
        CORPUS / "papers" / "green_credit_emission_2025.md",
        """# 绿色信贷对高耗能企业减排效应检验
发表时间：2025年4月
学术期刊
摘要：本文实证评估绿色信贷引导重污染企业降低排放的减排效应及融资约束渠道。
研究方法：本文采用工具变量法克服内生性，未使用倾向得分匹配。
""",
    )
    _write_text(
        CORPUS / "papers" / "green_credit_psm_2025.md",
        """# 绿色信贷减排效应的多期对比研究
发表时间：2025年4月
学术期刊
摘要：本文测算绿色信贷对高碳行业的减排效应。
研究设计：本文采用倾向得分匹配为授信企业筛选对照组。
""",
    )
    _write_text(
        CORPUS / "papers" / "digital_literacy_tfp_2025.md",
        """# “数字素养与就业质量”对制造企业全要素生产率的影响
发表时间：2025年5月
学术期刊
摘要：本文基于企业调查数据，检验数字素养与就业质量如何通过人力资本升级促进全要素生产率增长。
""",
    )
    _write_text(
        CORPUS / "papers" / "digital_literacy_split_2025.md",
        """# 数字素养与就业质量调查简报
发表时间：2025年4月
学术期刊
摘要：本文测算青年群体数字素养与就业质量得分，未测度企业技术进步率。
""",
    )
    _write_text(
        CORPUS / "papers" / "republic_institution_only_2025.md",
        """# 近代宪政视野下的共和制度演进
发表时间：2025年1月
学术期刊
摘要：本文梳理共和制度的历史形成与议会权责划分，未讨论当代社会层面的组织动员。
""",
    )
    _write_text(
        CORPUS / "papers" / "political_participation_only_2025.md",
        """# 基层治理数字化与社区政治参与机制
发表时间：2025年1月
学术期刊
摘要：本文基于居民问卷评估线上议事平台对城镇居民政治参与度的影响。
""",
    )

    # 3. 跨页方法、定语型方法、双语口语及偏好排序 (R09-R12, R16)
    _write_pdf(
        CORPUS / "papers" / "medical_insurance_psm_2025.pdf",
        [
            "城乡医保扩面与农村居民消费升级\n发表时间：2025年2月\n学术期刊 · 中文论文\n摘要：本文评估大病医保扩面政策对农村家庭日常居民消费支出的释放效应。",
            "第三章 识别策略与匹配设计\n为克服参保自选择偏误，本文采用倾向得分匹配为参保样本匹配非参保对照组。",
        ],
    )
    _write_text(
        CORPUS / "papers" / "medical_insurance_unused_psm_2025.md",
        """# 医保扩面与居民消费行为分析
发表时间：2025年2月
学术期刊
摘要：本文考察医保扩面对居民消费的影响。由于样本比例受限，本文未使用倾向得分匹配。
""",
    )
    _write_text(
        CORPUS / "papers" / "psm_limitation_2025.md",
        """# 倾向得分匹配的局限与适用条件评述
发表时间：2025年3月
学术期刊
摘要：本文讨论倾向得分匹配的局限及共同支撑域缺失问题，未开展医保扩面与居民消费实证。
""",
    )
    _write_pdf(
        CORPUS / "papers" / "esg_iv_en_2025.pdf",
        [
            "ESG Rating Dispersion and Corporate Debt Financing Cost\nPublished online: March 2025\nAcademic Journal\nAbstract: We study how divergence in ESG rating agencies affects corporate bond financing cost.",
            "Section 2 Identification Strategy\nWe apply instrumental variable estimation using regional green fund inflows to address endogeneity.",
        ],
    )
    _write_text(
        CORPUS / "papers" / "esg_iv_zh_2025.md",
        """# ESG rating 分歧与企业 financing cost 研究
发表时间：2025年3月
学术期刊 · 中文版
摘要：本文讨论 ESG rating 差异对企业 financing cost 的作用，全文为中文撰写，使用工具变量法检验。
""",
    )
    _write_pdf(
        CORPUS / "papers" / "esg_no_iv_en_2025.pdf",
        [
            "ESG Rating Profiles and Financing Cost in Manufacturing\nPublished online: April 2025\nAcademic Journal\nAbstract: We evaluate how ESG rating scores correlate with bank loan financing cost.",
            "Section 2 Method Notes\nWe do not use instrumental variable estimation because valid instruments are unavailable.",
        ],
    )
    _write_text(
        CORPUS / "papers" / "ma_event_study_robust_2025.md",
        """# 并购溢价与短期市场异常收益：事件研究法检验
发表时间：2025年4月
学术期刊 · 中文论文
摘要：本文分析控股型交易的并购溢价与公告窗口期股价反应。
研究方法与检验：本文采用事件研究法测算累计超额收益，并补充替换窗口期和安慰剂稳健性检验。
""",
    )
    _write_text(
        CORPUS / "papers" / "ma_event_study_basic_2025.md",
        """# 跨境并购溢价的价值创造分析
发表时间：2025年2月
学术期刊 · 中文论文
摘要：本文聚焦制造业企业并购溢价成因，本文使用事件研究法度量公告日市场反应，未做额外分组敏感性分析。
""",
    )
    _write_text(
        CORPUS / "papers" / "ma_event_ref_only_2025.md",
        """# 企业并购溢价与高管薪酬契约
发表时间：2025年3月
学术期刊 · 中文论文
摘要：本文考察高管激励对并购溢价的影响，采用面板回归，未使用事件研究法。
参考文献：[1] MacKinlay. 事件研究法在公司金融中的应用综述.
""",
    )
    _write_text(
        CORPUS / "papers" / "green_credit_synth_2023.md",
        """# 绿色信贷试点与低碳转型
发表时间：2023年6月
学术期刊
摘要：本文采用合成控制法评估早期绿色信贷改革试验区的工业降碳效应。
""",
    )
    _write_text(
        CORPUS / "papers" / "green_credit_synth_limit_2025.md",
        """# 绿色信贷评价中的方法比较
发表时间：2025年1月
学术期刊
摘要：本文比较多种绿色信贷评价思路，指出合成控制法的局限在于供体池权重敏感，本文未采用合成控制法。
""",
    )


def build_v3_cases() -> list[dict]:
    return [
        # --- 1. 办公文件身份与状态冲突 (R01-R04) ---
        {
            "id": "R01_formal_tech_plan_supersedes_draft",
            "split": "blind",
            "category": "office_identity",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找核心网关改造的正式技术方案",
                "expected_conditions": [
                    {"kind": "term", "terms": ["核心网关改造"]},
                    {"kind": "term", "terms": ["正式技术方案"]},
                ],
                "expected_full_ids": ["plans/gateway_formal_plan_2025.md"],
                "forbidden_ids": [
                    "plans/gateway_plan_draft.md",
                    "plans/gateway_plan_opinion.md",
                    "plans/gateway_plan_template.md",
                    "plans/gateway_review_minutes.md",
                ],
                "evidence": [
                    {"file": "plans/gateway_formal_plan_2025.md", "kind": "term", "terms": ["核心网关改造"], "quote": "核心网关改造"},
                    {"file": "plans/gateway_formal_plan_2025.md", "kind": "term", "terms": ["正式技术方案"], "quote": "正式技术方案"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R02_formal_approval_status_line_only",
            "split": "blind",
            "category": "office_identity",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找冷链物流的正式立项批复",
                "expected_conditions": [
                    {"kind": "term", "terms": ["冷链物流"]},
                    {"kind": "term", "terms": ["正式立项批复"]},
                ],
                "expected_full_ids": ["office/cold_chain_approval_2025.pdf"],
                "forbidden_ids": [
                    "office/cold_chain_doc_pending.md",
                    "office/cold_chain_eval_report.docx",
                ],
                "evidence": [
                    {"file": "office/cold_chain_approval_2025.pdf", "kind": "term", "terms": ["冷链物流"], "page": 1, "quote": "冷链物流"},
                    {"file": "office/cold_chain_approval_2025.pdf", "kind": "term", "terms": ["正式立项批复"], "page": 1, "quote": "正式立项批复"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R03_find_contract_template_only",
            "split": "blind",
            "category": "office_identity",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找设备维保的合同模板",
                "expected_conditions": [
                    {"kind": "term", "terms": ["设备维保"]},
                    {"kind": "term", "terms": ["合同模板"]},
                ],
                "expected_full_ids": ["contracts/maintenance_contract_template.md"],
                "forbidden_ids": ["contracts/maintenance_formal_contract_2025.docx"],
                "evidence": [
                    {"file": "contracts/maintenance_contract_template.md", "kind": "term", "terms": ["合同模板"], "quote": "合同模板"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R04_minutes_citing_contract",
            "split": "blind",
            "category": "office_identity",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找引用采购合同的评审会议纪要",
                "expected_conditions": [
                    {"kind": "term", "terms": ["采购合同"]},
                    {"kind": "term", "terms": ["评审会议纪要"]},
                ],
                "expected_full_ids": ["office/procurement_review_minutes.md"],
                "forbidden_ids": ["contracts/maintenance_formal_contract_2025.docx"],
                "evidence": [
                    {"file": "office/procurement_review_minutes.md", "kind": "term", "terms": ["采购合同"], "quote": "采购合同"},
                    {"file": "office/procurement_review_minutes.md", "kind": "term", "terms": ["评审会议纪要"], "quote": "评审会议纪要"},
                ],
                "ranking_pairs": [],
            }],
        },
        # --- 2. 中文词内连接字与复合主题 (R05-R08) ---
        {
            "id": "R05_inword_conjunction_labor_employment",
            "split": "blind",
            "category": "chinese_segmentation_and_compound",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找研究劳动参与率和就业率的中文论文",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["劳动参与率"]},
                    {"kind": "term", "terms": ["就业率"]},
                ],
                "expected_full_ids": ["papers/labor_employment_2025.pdf"],
                "forbidden_ids": ["papers/labor_participation_only_2025.md"],
                "evidence": [
                    {"file": "papers/labor_employment_2025.pdf", "kind": "term", "terms": ["劳动参与率"], "page": 1, "quote": "劳动参与率"},
                    {"file": "papers/labor_employment_2025.pdf", "kind": "term", "terms": ["就业率"], "page": 2, "quote": "就业率"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R06_inword_conjunction_carbon_neutral_notice",
            "split": "blind",
            "category": "chinese_segmentation_and_compound",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找包含与会人员和会议预算的碳中和通知",
                "expected_conditions": [
                    {"kind": "term", "terms": ["与会人员"]},
                    {"kind": "term", "terms": ["会议预算"]},
                    {"kind": "term", "terms": ["碳中和"]},
                    {"kind": "term", "terms": ["通知"]},
                ],
                "expected_full_ids": ["office/carbon_neutral_meeting_notice.md"],
                "forbidden_ids": ["office/carbon_peak_agenda_draft.md"],
                "evidence": [
                    {"file": "office/carbon_neutral_meeting_notice.md", "kind": "term", "terms": ["与会人员"], "quote": "与会人员"},
                    {"file": "office/carbon_neutral_meeting_notice.md", "kind": "term", "terms": ["会议预算"], "quote": "会议预算"},
                    {"file": "office/carbon_neutral_meeting_notice.md", "kind": "term", "terms": ["碳中和"], "quote": "碳中和"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R07_compound_policy_green_credit_emission",
            "split": "blind",
            "category": "chinese_segmentation_and_compound",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "帮我找分析绿色信贷减排效应的中文论文，不要倾向得分匹配",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["绿色信贷"]},
                    {"kind": "term", "terms": ["减排效应"]},
                    {"kind": "exclude", "terms": ["倾向得分匹配"]},
                ],
                "expected_full_ids": ["papers/green_credit_emission_2025.md"],
                "forbidden_ids": ["papers/green_credit_psm_2025.md"],
                "evidence": [
                    {"file": "papers/green_credit_emission_2025.md", "kind": "term", "terms": ["绿色信贷"], "quote": "绿色信贷"},
                    {"file": "papers/green_credit_emission_2025.md", "kind": "term", "terms": ["减排效应"], "quote": "减排效应"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R08_quote_and_proper_noun_guard",
            "split": "blind",
            "category": "chinese_segmentation_and_compound",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找研究“数字素养与就业质量”和全要素生产率的论文",
                "expected_conditions": [
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["数字素养与就业质量"]},
                    {"kind": "term", "terms": ["全要素生产率"]},
                ],
                "expected_full_ids": ["papers/digital_literacy_tfp_2025.md"],
                "forbidden_ids": ["papers/digital_literacy_split_2025.md"],
                "evidence": [
                    {"file": "papers/digital_literacy_tfp_2025.md", "kind": "term", "terms": ["数字素养与就业质量"], "quote": "数字素养与就业质量"},
                    {"file": "papers/digital_literacy_tfp_2025.md", "kind": "term", "terms": ["全要素生产率"], "quote": "全要素生产率"},
                ],
                "ranking_pairs": [],
            }],
        },
        # --- 3. 跨页方法、定语方法与口语双语 (R09-R12) ---
        {
            "id": "R09_attributive_psm_crosspage",
            "split": "blind",
            "category": "crosspage_method_and_colloquial",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "帮我找评估医保扩面对居民消费影响的倾向得分匹配中文论文",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["医保扩面"]},
                    {"kind": "term", "terms": ["居民消费"]},
                    {"kind": "method", "terms": ["倾向得分匹配"]},
                ],
                "expected_full_ids": ["papers/medical_insurance_psm_2025.pdf"],
                "forbidden_ids": [
                    "papers/medical_insurance_unused_psm_2025.md",
                    "papers/psm_limitation_2025.md",
                ],
                "evidence": [
                    {"file": "papers/medical_insurance_psm_2025.pdf", "kind": "term", "terms": ["医保扩面"], "page": 1, "quote": "医保扩面"},
                    {"file": "papers/medical_insurance_psm_2025.pdf", "kind": "method", "terms": ["倾向得分匹配"], "page": 2, "quote": "倾向得分匹配"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R10_colloquial_bilingual_esg_iv",
            "split": "blind",
            "category": "crosspage_method_and_colloquial",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "之前看过一篇用工具变量法探讨ESG rating如何影响financing cost的英文论文",
                "expected_conditions": [
                    {"kind": "language", "terms": ["英文"]},
                    {"kind": "paper"},
                    {"kind": "method", "terms": ["工具变量法"]},
                    {"kind": "term", "terms": ["ESG rating"]},
                    {"kind": "term", "terms": ["financing cost"]},
                ],
                "expected_full_ids": ["papers/esg_iv_en_2025.pdf"],
                "forbidden_ids": [
                    "papers/esg_iv_zh_2025.md",
                    "papers/esg_no_iv_en_2025.pdf",
                ],
                "evidence": [
                    {"file": "papers/esg_iv_en_2025.pdf", "kind": "term", "terms": ["ESG rating"], "page": 1, "quote": "ESG rating"},
                    {"file": "papers/esg_iv_en_2025.pdf", "kind": "method", "terms": ["工具变量法"], "page": 2, "quote": "instrumental variable"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R11_colloquial_regions_formal_agreement",
            "split": "blind",
            "category": "crosspage_method_and_colloquial",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找那份比较长三角和珠三角物流报价并含违约条款的正式服务协议",
                "expected_conditions": [
                    {"kind": "term", "terms": ["长三角"]},
                    {"kind": "term", "terms": ["珠三角"]},
                    {"kind": "term", "terms": ["物流报价"]},
                    {"kind": "term", "terms": ["违约条款"]},
                    {"kind": "term", "terms": ["正式服务协议"]},
                ],
                "expected_full_ids": ["contracts/yangtze_pearl_formal_service_2025.docx"],
                "forbidden_ids": [
                    "contracts/yangtze_pearl_service_draft.md",
                    "contracts/yangtze_pearl_eval_report.docx",
                ],
                "evidence": [
                    {"file": "contracts/yangtze_pearl_formal_service_2025.docx", "kind": "term", "terms": ["正式服务协议"], "quote": "正式服务协议"},
                    {"file": "contracts/yangtze_pearl_formal_service_2025.docx", "kind": "term", "terms": ["长三角"], "quote": "长三角"},
                    {"file": "contracts/yangtze_pearl_formal_service_2025.docx", "kind": "term", "terms": ["物流报价"], "quote": "物流报价"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R12_method_scope_and_preference_ranking",
            "split": "blind",
            "category": "crosspage_method_and_colloquial",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找采用事件研究法并且包含并购溢价的中文论文，最好有稳健性检验",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "paper"},
                    {"kind": "method", "terms": ["事件研究法"]},
                    {"kind": "term", "terms": ["并购溢价"]},
                    {"kind": "prefer", "terms": ["稳健性检验"]},
                ],
                "expected_full_ids": [
                    "papers/ma_event_study_robust_2025.md",
                    "papers/ma_event_study_basic_2025.md",
                ],
                "forbidden_ids": ["papers/ma_event_ref_only_2025.md"],
                "evidence": [
                    {"file": "papers/ma_event_study_robust_2025.md", "kind": "method", "terms": ["事件研究法"], "quote": "事件研究法"},
                    {"file": "papers/ma_event_study_robust_2025.md", "kind": "term", "terms": ["并购溢价"], "quote": "并购溢价"},
                    {"file": "papers/ma_event_study_basic_2025.md", "kind": "method", "terms": ["事件研究法"], "quote": "事件研究法"},
                ],
                "ranking_pairs": [
                    ["papers/ma_event_study_robust_2025.md", "papers/ma_event_study_basic_2025.md"],
                ],
            }],
        },
        # --- 4. 多轮追问与硬无答案近似负例 (R13-R16) ---
        {
            "id": "R13_followup_formal_plan_add_resume_remove",
            "split": "blind",
            "category": "followup_and_no_full_near_miss",
            "pool_scale": "base",
            "turns": [
                {
                    "action": "query",
                    "text": "找核心网关改造的正式技术方案",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["核心网关改造"]},
                        {"kind": "term", "terms": ["正式技术方案"]},
                    ],
                    "expected_full_ids": ["plans/gateway_formal_plan_2025.md"],
                    "forbidden_ids": [
                        "plans/gateway_plan_draft.md",
                        "plans/gateway_plan_opinion.md",
                        "plans/gateway_plan_template.md",
                        "plans/gateway_review_minutes.md",
                    ],
                    "evidence": [
                        {"file": "plans/gateway_formal_plan_2025.md", "kind": "term", "terms": ["正式技术方案"], "quote": "正式技术方案"},
                    ],
                    "ranking_pairs": [],
                },
                {
                    "action": "query",
                    "text": "必须包含灰度切流",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["核心网关改造"]},
                        {"kind": "term", "terms": ["正式技术方案"]},
                        {"kind": "term", "terms": ["灰度切流"]},
                    ],
                    "expected_full_ids": ["plans/gateway_formal_plan_2025.md"],
                    "forbidden_ids": [
                        "plans/gateway_plan_draft.md",
                        "plans/gateway_plan_opinion.md",
                        "plans/gateway_plan_template.md",
                        "plans/gateway_review_minutes.md",
                    ],
                    "evidence": [
                        {"file": "plans/gateway_formal_plan_2025.md", "kind": "term", "terms": ["灰度切流"], "quote": "灰度切流"},
                    ],
                    "ranking_pairs": [],
                },
                {
                    "action": "resume",
                    "text": "resume",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["核心网关改造"]},
                        {"kind": "term", "terms": ["正式技术方案"]},
                        {"kind": "term", "terms": ["灰度切流"]},
                    ],
                    "expected_full_ids": ["plans/gateway_formal_plan_2025.md"],
                    "forbidden_ids": ["plans/gateway_plan_draft.md", "plans/gateway_plan_opinion.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
                {
                    "action": "remove",
                    "remove_kind": "term",
                    "remove_term": "灰度切流",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["核心网关改造"]},
                        {"kind": "term", "terms": ["正式技术方案"]},
                    ],
                    "expected_full_ids": ["plans/gateway_formal_plan_2025.md"],
                    "forbidden_ids": ["plans/gateway_plan_draft.md", "plans/gateway_plan_opinion.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
            ],
        },
        {
            "id": "R14_no_formal_agreement_only_draft_opinion",
            "split": "blind",
            "category": "followup_and_no_full_near_miss",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找包含生物医药冷链和质保条款的正式服务协议",
                "expected_conditions": [
                    {"kind": "term", "terms": ["生物医药冷链"]},
                    {"kind": "term", "terms": ["质保条款"]},
                    {"kind": "term", "terms": ["正式服务协议"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": [
                    "contracts/biomed_cold_chain_draft.md",
                    "contracts/biomed_cold_chain_opinion.md",
                ],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R15_split_republic_political_participation_no_full",
            "split": "blind",
            "category": "followup_and_no_full_near_miss",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找同时包含共和制度与政治参与的中文文件",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "term", "terms": ["共和制度"]},
                    {"kind": "term", "terms": ["政治参与"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": [
                    "papers/republic_institution_only_2025.md",
                    "papers/political_participation_only_2025.md",
                ],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "R16_method_discussion_and_year_mismatch_no_full",
            "split": "blind",
            "category": "followup_and_no_full_near_miss",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找2024年以后发表，使用合成控制法的绿色信贷论文",
                "expected_conditions": [
                    {"kind": "year", "start": 2025, "end": None},
                    {"kind": "paper"},
                    {"kind": "method", "terms": ["合成控制法"]},
                    {"kind": "term", "terms": ["绿色信贷"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": [
                    "papers/green_credit_synth_2023.md",
                    "papers/green_credit_synth_limit_2025.md",
                ],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
    ]


def main() -> None:
    build_v3_corpus()
    cases = build_v3_cases()
    (BASE / "cases.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    turns = sum(len(c["turns"]) for c in cases)
    files = sum(1 for p in CORPUS.rglob("*") if p.is_file())
    readme = (
        "# `smart_search_v0_3` 独立盲测集\n\n"
        f"- 生成脚本：`build_corpus.py`\n"
        f"- 语料文件数：{files}（不与 v0.1 / v0.2 重叠）\n"
        f"- 盲测案例数：{len(cases)} 题（共 {turns} 轮，全部标记为 `split=\"blind\"`）\n"
        "- 分类覆盖：`office_identity`（4 题）、`chinese_segmentation_and_compound`（4 题）、"
        "`crosspage_method_and_colloquial`（4 题）、`followup_and_no_full_near_miss`（4 题）\n"
    )
    (BASE / "README.md").write_text(readme, encoding="utf-8")
    print(f"Generated smart_search_v0_3: {files} files, {len(cases)} cases, {turns} turns")


if __name__ == "__main__":
    main()
