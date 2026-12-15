"""构建并冻结 `smart_search_v0_2` 评测集（含 v0.1 修订版 dev/holdout + 16 题全新盲测 blind）。

原则：
1. 绝不覆盖 `smart_search_v0_1` 下任何文件；先完整复制 v0.1 语料，再追加 v0.2 新样本；
2. 修订 C19 必须保留「正式采购合同」身份要求，禁止靠删词或允许前置评估报告冒充合同来提分；
3. 新增 16 题 `blind` 覆盖办公文件身份、科研方法、连接词作用范围与无答案近似文件。
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
CORPUS = BASE / "corpus"
V1_BASE = BASE.parent / "smart_search_v0_1"
V1_CORPUS = V1_BASE / "corpus"

sys.path.insert(0, str(V1_BASE))
from build_corpus import _write_docx, _write_pdf, _write_text  # noqa: E402


def build_v2_corpus() -> None:
    if CORPUS.exists():
        shutil.rmtree(CORPUS)
    shutil.copytree(V1_CORPUS, CORPUS)

    # 1. 办公文件身份对照（华北与西南机柜采购 & 算力中心扩容，避免与 C19 华东/华南混用）
    _write_docx(
        CORPUS / "contracts" / "north_west_formal_contract_2025.docx",
        [
            "正式采购合同（2025年度华北与西南数据中心机柜采购）",
            "第一条 合同标的：本正式采购合同约定华北与西南核心机房高密机柜及配电柜供货。",
            "第二条 验收标准：设备到货后依据附件验收标准完成连续 72 小时满载联调测试。",
            "第三条 签署生效：自甲乙双方授权代表签字并加盖公章之日起正式生效。",
        ],
        tables=[[
            ["区域", "供应商报价", "验收条款"],
            ["华北", "机柜包 240 万元", "执行机房一级验收标准"],
            ["西南", "机柜包 218 万元", "执行机房一级验收标准及现场签字"],
        ]],
    )
    _write_docx(
        CORPUS / "contracts" / "north_west_pre_eval_report.docx",
        [
            "2025年度华北与西南机柜采购专项评估报告",
            "说明：本文为采购合同前置阶段调研评估报告，尚未签订正式协议，用于内部比价。",
        ],
        tables=[[
            ["区域", "供应商报价对比", "建议验收条款"],
            ["华北", "基准报价 245 万元", "参考国标验收标准"],
            ["西南", "基准报价 220 万元", "参考国标验收标准"],
        ]],
    )
    _write_text(
        CORPUS / "contracts" / "north_west_contract_draft.md",
        """# 正式采购合同（草稿）
状态：草稿，仅供法务及采购部门内部审阅修改，尚未生效。
摘要：本正式采购合同草案比较华北和西南供应商报价，附带初步验收标准。
""",
    )
    _write_text(
        CORPUS / "contracts" / "north_west_contract_template.md",
        """# 机柜设备采购合同模板
用途：通用模板文本，使用前请替换华北和西南供应商报价及验收标准占位符。
""",
    )
    _write_pdf(
        CORPUS / "office" / "computing_expansion_approval_2025.pdf",
        [
            "算力中心扩容正式立项批复（2025年3月）\n文号：批复〔2025〕18号\n经审议，原则同意算力中心扩容一期建设方案，纳入年度投资计划。",
            "第二条 实施与验收要求\n算力中心扩容项目须按节点完成机房制冷和供电测试，由主管领导签字确认后归档。",
        ],
    )
    _write_text(
        CORPUS / "office" / "computing_expansion_draft_memo.md",
        """# 算力中心扩容立项申请（草稿）
状态：草稿，仅供前期预算测算参考，尚未提交正式立项批复流程。
""",
    )
    _write_text(
        CORPUS / "office" / "computing_expansion_meeting_notes.md",
        """# 算力中心扩容专家评审会议纪要
日期：2025年2月18日
纪要内容：专家组围绕算力中心扩容机柜功率密度提出评审会议纪要，建议补充备份方案。
""",
    )
    _write_text(
        CORPUS / "contracts" / "north_split_only.md",
        """# 华北区域交付确认单
地区：华北机房。
摘要：已收到华北区域供应商报价明细清单及交付确认单，不涵盖其他大区。
""",
    )
    _write_text(
        CORPUS / "contracts" / "west_split_only.md",
        """# 西南区域交付确认单
地区：西南机房。
摘要：已完成西南区域供应商报价核对与现场交付确认单归档。
""",
    )

    # 2. 科研方法（定语型方法、局限讨论、政策效应主题词、未使用与仅参考文献）
    _write_pdf(
        CORPUS / "papers" / "rdd_retirement_age_2025.pdf",
        [
            "延迟退休与城镇劳动参与率研究\n发表时间：2025年4月\n学术期刊 · 中文论文\n摘要：本文评估渐进式延迟退休政策对中老年群体劳动参与率的净变化。",
            "第二章 识别策略与研究设计\n基于年龄断点规则，本文使用断点回归估计延迟退休政策对劳动参与率的局部平均处理效应。",
            "第三章 稳健性检验\n改变带宽和多项式阶数后，断点回归结果依然稳健。",
        ],
    )
    _write_text(
        CORPUS / "papers" / "rdd_limitation_note_2025.md",
        """# 断点回归方法的理论局限综述
发表时间：2025年4月
文献类型：方法评述论文
摘要：本文系统梳理断点回归的局限与外部有效性约束，指出带宽选择敏感性及操控检验难点。
说明：本文为纯方法综述，并未采用断点回归进行实证估计。
""",
    )
    _write_text(
        CORPUS / "papers" / "fe_limitation_discussion_2025.md",
        """# 固定效应估计偏误与方法边界讨论
发表时间：2025年3月
文献类型：方法讨论论文
摘要：本文重点讨论固定效应的局限、时间维度较短时的 Nickell 偏误与组内去均值损失。本文未采用固定效应开展实证回归。
""",
    )
    _write_text(
        CORPUS / "papers" / "policy_effect_subsidy_2025.md",
        """# 新能源补贴对制造业研发投入的政策效应分析
发表时间：2025年5月
学术期刊
摘要：本文测算财政新能源补贴对企业创新产出的政策效应及滞后周期。
研究方法：本文采用倾向得分匹配构建对照组，未使用面板回归。
""",
    )
    _write_text(
        CORPUS / "papers" / "iv_ref_only_2025.md",
        """# 供应链融资对中小企业流动性的促进作用
发表时间：2025年2月
学术期刊
摘要：本文分析供应链融资如何缓解上游中小企业流动性压力。本文采用分组均值比较分析，未采用工具变量法。
参考文献：[1] Angrist J D. 工具变量法在因果推断中的经典应用, 2009.
""",
    )
    _write_text(
        CORPUS / "papers" / "iv_unused_zh_2025.md",
        """# 供应链融资渠道与商业信用替代
发表时间：2025年3月
学术期刊
摘要：本文探讨核心企业确权下的供应链融资效率。由于缺乏严格外生工具，本文未使用工具变量法。
""",
    )
    _write_pdf(
        CORPUS / "papers" / "iv_unused_en_2025.pdf",
        [
            "Trade Credit and Supply Chain Finance in Asia\nPublished online: March 2025\nAcademic Journal\nAbstract: We study supply chain financing channels across manufacturing suppliers.",
            "Section 2 Empirical Notes\nWe do not use instrumental variables estimation due to weak first-stage diagnostics.",
        ],
    )

    # 3. 连接词作用范围与方法/多轮追加正例（避开「财务报告」以免影响 C30）
    _write_pdf(
        CORPUS / "office" / "credit_rating_rf_blockchain_2025.pdf",
        [
            "2025年度供应链企业信用评级报告\n发表时间：2025年4月\n第一部分：核查区块链审计存证记录与供应商应收账款流转。",
            "第二部分：违约风险测算模型\n风险评分引擎部分本文采用随机森林算法输出违约概率分级。",
        ],
    )
    _write_text(
        CORPUS / "office" / "credit_rating_rf_unused_2025.md",
        """# 2025年度商业信用评级报告（线性基准版）
发表时间：2025年4月
内容：本信用评级报告归集了区块链审计存证摘要。建模说明：由于可解释性要求，本文未使用随机森林，而使用逻辑回归。
""",
    )
    _write_pdf(
        CORPUS / "papers" / "smart_mfg_did_fe_2025.pdf",
        [
            "智能制造示范试点与制造业升级\n发表时间：2025年5月\n学术期刊\n摘要：本文分析智能制造试点政策对企业全要素生产率的作用路径。",
            "第三章 识别设计\n实证检验中本文使用双重差分法，并同时采用固定效应模型控制地区与行业不随时间变化的因素。",
        ],
    )
    _write_text(
        CORPUS / "office" / "supply_chain_audit_zh_2025.md",
        """# 供应链专项风险评估报告
发表时间：2025年3月
摘要：本报告结合区块链审计台账与内控评估指标开展风控复核。
方法说明：在异常交易识别环节，本文使用随机森林对多维财务指标进行分类预警。
""",
    )
    _write_text(
        CORPUS / "office" / "cross_validation_only_report.md",
        """# 模型基线评估与样本外测试报告
发表时间：2025年3月
摘要：本报告整理内控评估规则和阈值测试结果，未使用随机森林，也未使用交叉验证。
""",
    )
    _write_text(
        CORPUS / "office" / "default_pred_rf_cv_2025.md",
        """# 企业违约预测模型验证报告
发表时间：2025年5月
摘要：本报告围绕资产质量指标构建预测流程。
实验设计：模型训练采用随机森林，并通过交叉验证确定最优树深度参数，验证样本外稳定度。
""",
    )

    # 4. 无答案近似反例（跨境外包服务草稿 + 备忘录；双引号碳达峰中文PDF / 英文MD）
    _write_text(
        CORPUS / "contracts" / "cross_border_service_draft.md",
        """# 跨境外包服务协议（草稿）
状态：草稿，仅供商务法务校对条款，禁止用于正式签署。
正文：本文件约定跨境外包服务范围及 SLA验收标准，尚未正式立项签署。
""",
    )
    _write_text(
        CORPUS / "office" / "cross_border_policy_memo.md",
        """# 跨境外包服务法务审查与合规指引备忘录
内容：说明跨境外包服务中的 SLA验收标准审核要点，本文为内部合规指引，非业务服务文书，无签字生效效力。
""",
    )
    _write_pdf(
        CORPUS / "papers" / "dual_carbon_zh_2025.pdf",
        [
            "“碳达峰与碳中和”实施路径中文评估\n发表时间：2025年2月\n学术期刊\n摘要：本文分析各省区碳达峰与碳中和阶段性指标安排。",
        ],
    )
    _write_text(
        CORPUS / "papers" / "dual_carbon_en_2025.md",
        """# Carbon Neutrality and Regional Energy Transition (English Edition)
Published online: February 2025
Academic Journal
Abstract: This English research note examines policy instruments for 碳达峰与碳中和 across industrial parks.
""",
    )


def build_v2_cases() -> list[dict]:
    v1_cases = json.loads((V1_BASE / "cases.json").read_text(encoding="utf-8"))
    cases = copy.deepcopy(v1_cases)

    # 受新增 north_west_formal_contract_2025 / north_west_pre_eval_report 影响的通用采购合同/预算/签字题，
    # 同步补入新增真值（不改筛选标准，真实文件本就满足原条件）；并针对严格身份限定 C19 做修订。
    for c in cases:
        cid = c["id"]
        if cid == "C03_large_pool_180plus":
            c["turns"][0]["expected_full_ids"] = sorted([
                *c["turns"][0]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
            ])
        elif cid == "C06_neg_scope_two_items":
            c["turns"][0]["expected_full_ids"] = sorted([
                *c["turns"][0]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
                "contracts/north_west_pre_eval_report.docx",
            ])
            c["turns"][0]["forbidden_ids"].extend([
                "contracts/north_west_contract_draft.md",
                "contracts/north_west_contract_template.md",
            ])
        elif cid == "C07_neg_no_spillover":
            c["turns"][0]["expected_full_ids"] = sorted([
                *c["turns"][0]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
                "contracts/north_west_pre_eval_report.docx",
                "contracts/north_west_contract_template.md",
            ])
            c["turns"][0]["forbidden_ids"].append("contracts/north_west_contract_draft.md")
        elif cid == "C08_or_plus_exclude":
            c["turns"][0]["expected_full_ids"] = sorted([
                *c["turns"][0]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
                "contracts/north_west_pre_eval_report.docx",
            ])
            c["turns"][0]["forbidden_ids"].extend([
                "contracts/north_west_contract_draft.md",
                "contracts/north_west_contract_template.md",
            ])
        elif cid == "C13_prefer_no_spillover_hard":
            c["turns"][0]["expected_full_ids"] = sorted([
                *c["turns"][0]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
                "office/computing_expansion_approval_2025.pdf",
                "office/cross_border_policy_memo.md",
            ])
            c["turns"][0]["forbidden_ids"].extend([
                "contracts/north_west_contract_draft.md",
                "contracts/north_west_contract_template.md",
            ])
        elif cid == "C19_colloquial_supplier_contract":
            # P0 校正：必须保留「正式采购合同」文件身份；原语料内华东/华南仅前置评估报告与网页公告，均不得判为 full
            c["turns"][0]["expected_conditions"] = [
                {"kind": "term", "terms": ["华东"]},
                {"kind": "term", "terms": ["华南"]},
                {"kind": "term", "terms": ["供应商报价"]},
                {"kind": "term", "terms": ["验收标准"]},
                {"kind": "term", "terms": ["正式采购合同"]},
            ]
            c["turns"][0]["expected_full_ids"] = []
            c["turns"][0]["forbidden_ids"] = [
                "contracts/supplier_eval_east_south.docx",
                "office/supplier_east_south_web.html",
                "contracts/formal_procurement_2025.docx",
            ]
            c["turns"][0]["evidence"] = []
        elif cid == "C21_followup_exclude_and_resume":
            c["turns"][0]["expected_full_ids"] = sorted([
                *c["turns"][0]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
                "contracts/north_west_pre_eval_report.docx",
                "contracts/north_west_contract_draft.md",
                "contracts/north_west_contract_template.md",
            ])
            for t in (1, 2):
                c["turns"][t]["expected_full_ids"] = sorted([
                    *c["turns"][t]["expected_full_ids"],
                    "contracts/north_west_formal_contract_2025.docx",
                    "contracts/north_west_pre_eval_report.docx",
                ])
                c["turns"][t]["forbidden_ids"].extend([
                    "contracts/north_west_contract_draft.md",
                    "contracts/north_west_contract_template.md",
                ])
        elif cid == "C25_followup_add_exclude_and_remove":
            c["turns"][0]["expected_full_ids"] = sorted([
                *c["turns"][0]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
                "contracts/north_west_pre_eval_report.docx",
                "contracts/north_west_contract_draft.md",
                "contracts/north_west_contract_template.md",
            ])
            c["turns"][1]["expected_full_ids"] = sorted([
                *c["turns"][1]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
                "contracts/north_west_pre_eval_report.docx",
            ])
            c["turns"][1]["forbidden_ids"].extend([
                "contracts/north_west_contract_draft.md",
                "contracts/north_west_contract_template.md",
            ])
            c["turns"][2]["expected_full_ids"] = sorted([
                *c["turns"][2]["expected_full_ids"],
                "contracts/north_west_formal_contract_2025.docx",
                "contracts/north_west_pre_eval_report.docx",
                "contracts/north_west_contract_template.md",
            ])
            c["turns"][2]["forbidden_ids"].append("contracts/north_west_contract_draft.md")

    # ======================== 新增 16 题全新盲测留出集 (`blind`) ========================
    blind_cases = [
        # --- 1. 办公文件身份 (B01 - B04) ---
        {
            "id": "B01_formal_north_west_contract",
            "split": "blind",
            "category": "office_identity",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找那份对比华北和西南供应商报价并含验收标准的正式采购合同",
                "expected_conditions": [
                    {"kind": "term", "terms": ["华北"]},
                    {"kind": "term", "terms": ["西南"]},
                    {"kind": "term", "terms": ["供应商报价"]},
                    {"kind": "term", "terms": ["验收标准"]},
                    {"kind": "term", "terms": ["正式采购合同"]},
                ],
                "expected_full_ids": ["contracts/north_west_formal_contract_2025.docx"],
                "forbidden_ids": [
                    "contracts/north_west_pre_eval_report.docx",
                    "contracts/north_west_contract_draft.md",
                    "contracts/north_west_contract_template.md",
                ],
                "evidence": [
                    {"file": "contracts/north_west_formal_contract_2025.docx", "kind": "term", "terms": ["正式采购合同"], "quote": "正式采购合同"},
                    {"file": "contracts/north_west_formal_contract_2025.docx", "kind": "term", "terms": ["华北"], "quote": "华北"},
                    {"file": "contracts/north_west_formal_contract_2025.docx", "kind": "term", "terms": ["供应商报价"], "quote": "供应商报价"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B02_north_west_eval_report",
            "split": "blind",
            "category": "office_identity",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找对比华北和西南供应商报价的评估报告",
                "expected_conditions": [
                    {"kind": "term", "terms": ["华北"]},
                    {"kind": "term", "terms": ["西南"]},
                    {"kind": "term", "terms": ["供应商报价"]},
                    {"kind": "term", "terms": ["评估报告"]},
                ],
                "expected_full_ids": ["contracts/north_west_pre_eval_report.docx"],
                "forbidden_ids": [
                    "contracts/north_west_formal_contract_2025.docx",
                    "contracts/north_west_contract_draft.md",
                ],
                "evidence": [
                    {"file": "contracts/north_west_pre_eval_report.docx", "kind": "term", "terms": ["评估报告"], "quote": "评估报告"},
                    {"file": "contracts/north_west_pre_eval_report.docx", "kind": "term", "terms": ["西南"], "quote": "西南"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B03_computing_approval_not_draft",
            "split": "blind",
            "category": "office_identity",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找算力中心扩容的正式立项批复，排除草稿",
                "expected_conditions": [
                    {"kind": "term", "terms": ["算力中心扩容"]},
                    {"kind": "term", "terms": ["正式立项批复"]},
                    {"kind": "exclude", "terms": ["草稿"]},
                ],
                "expected_full_ids": ["office/computing_expansion_approval_2025.pdf"],
                "forbidden_ids": [
                    "office/computing_expansion_draft_memo.md",
                    "office/computing_expansion_meeting_notes.md",
                ],
                "evidence": [
                    {"file": "office/computing_expansion_approval_2025.pdf", "kind": "term", "terms": ["正式立项批复"], "page": 1, "quote": "正式立项批复"},
                    {"file": "office/computing_expansion_approval_2025.pdf", "kind": "term", "terms": ["算力中心扩容"], "page": 1, "quote": "算力中心扩容"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B04_computing_meeting_notes",
            "split": "blind",
            "category": "office_identity",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找算力中心扩容的评审会议纪要，不要草稿",
                "expected_conditions": [
                    {"kind": "term", "terms": ["算力中心扩容"]},
                    {"kind": "term", "terms": ["评审会议纪要"]},
                    {"kind": "exclude", "terms": ["草稿"]},
                ],
                "expected_full_ids": ["office/computing_expansion_meeting_notes.md"],
                "forbidden_ids": [
                    "office/computing_expansion_draft_memo.md",
                    "office/computing_expansion_approval_2025.pdf",
                ],
                "evidence": [
                    {"file": "office/computing_expansion_meeting_notes.md", "kind": "term", "terms": ["评审会议纪要"], "quote": "评审会议纪要"},
                ],
                "ranking_pairs": [],
            }],
        },

        # --- 2. 科研方法与非采用 (B05 - B08) ---
        {
            "id": "B05_attributive_rdd_paper",
            "split": "blind",
            "category": "method_and_negation",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "帮我找评估延迟退休对劳动参与率影响的断点回归中文论文",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["延迟退休"]},
                    {"kind": "term", "terms": ["劳动参与率"]},
                    {"kind": "method", "terms": ["断点回归"]},
                ],
                "expected_full_ids": ["papers/rdd_retirement_age_2025.pdf"],
                "forbidden_ids": ["papers/rdd_limitation_note_2025.md"],
                "evidence": [
                    {"file": "papers/rdd_retirement_age_2025.pdf", "kind": "term", "terms": ["延迟退休"], "page": 1, "quote": "延迟退休"},
                    {"file": "papers/rdd_retirement_age_2025.pdf", "kind": "method", "terms": ["断点回归"], "page": 2, "quote": "断点回归"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B06_method_limitation_term",
            "split": "blind",
            "category": "method_and_negation",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找讨论断点回归的局限的文献",
                "expected_conditions": [
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["断点回归的局限"]},
                ],
                "expected_full_ids": ["papers/rdd_limitation_note_2025.md"],
                "forbidden_ids": ["papers/rdd_retirement_age_2025.pdf"],
                "evidence": [
                    {"file": "papers/rdd_limitation_note_2025.md", "kind": "term", "terms": ["断点回归的局限"], "quote": "断点回归的局限"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B07_policy_effect_not_method",
            "split": "blind",
            "category": "method_and_negation",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "帮我找分析新能源补贴政策效应的中文文件，不要固定效应",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "term", "terms": ["新能源补贴"]},
                    {"kind": "term", "terms": ["政策效应"]},
                    {"kind": "exclude", "terms": ["固定效应"]},
                ],
                "expected_full_ids": ["papers/policy_effect_subsidy_2025.md"],
                "forbidden_ids": ["papers/fe_limitation_discussion_2025.md", "papers/digital_productivity_fe_2024.md"],
                "evidence": [
                    {"file": "papers/policy_effect_subsidy_2025.md", "kind": "term", "terms": ["新能源补贴"], "quote": "新能源补贴"},
                    {"file": "papers/policy_effect_subsidy_2025.md", "kind": "term", "terms": ["政策效应"], "quote": "政策效应"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B08_avoid_method_iv",
            "split": "blind",
            "category": "method_and_negation",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找供应链融资的中文文件，排除使用工具变量法的",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "term", "terms": ["供应链融资"]},
                    {"kind": "avoid_method", "terms": ["工具变量法"]},
                ],
                "expected_full_ids": ["papers/iv_ref_only_2025.md", "papers/iv_unused_zh_2025.md"],
                "forbidden_ids": ["papers/iv_unused_en_2025.pdf"],
                "evidence": [
                    {"file": "papers/iv_ref_only_2025.md", "kind": "term", "terms": ["供应链融资"], "quote": "供应链融资"},
                    {"file": "papers/iv_unused_zh_2025.md", "kind": "avoid_method", "terms": ["工具变量法"], "quote": "工具变量法"},
                ],
                "ranking_pairs": [],
            }],
        },

        # --- 3. 连接词与作用范围 (B09 - B12) ---
        {
            "id": "B09_method_then_contains_term_pos",
            "split": "blind",
            "category": "conjunction_and_scope",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找采用随机森林并且包含区块链审计的信用评级报告",
                "expected_conditions": [
                    {"kind": "method", "terms": ["随机森林"]},
                    {"kind": "term", "terms": ["区块链审计"]},
                    {"kind": "term", "terms": ["信用评级报告"]},
                ],
                "expected_full_ids": ["office/credit_rating_rf_blockchain_2025.pdf"],
                "forbidden_ids": ["office/credit_rating_rf_unused_2025.md"],
                "evidence": [
                    {"file": "office/credit_rating_rf_blockchain_2025.pdf", "kind": "term", "terms": ["信用评级报告"], "page": 1, "quote": "信用评级报告"},
                    {"file": "office/credit_rating_rf_blockchain_2025.pdf", "kind": "term", "terms": ["区块链审计"], "page": 1, "quote": "区块链审计"},
                    {"file": "office/credit_rating_rf_blockchain_2025.pdf", "kind": "method", "terms": ["随机森林"], "page": 2, "quote": "随机森林"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B10_method_and_method_collab",
            "split": "blind",
            "category": "conjunction_and_scope",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找使用双重差分法并且采用固定效应模型的智能制造论文",
                "expected_conditions": [
                    {"kind": "paper"},
                    {"kind": "method", "terms": ["双重差分法"]},
                    {"kind": "method", "terms": ["固定效应模型"]},
                    {"kind": "term", "terms": ["智能制造"]},
                ],
                "expected_full_ids": ["papers/smart_mfg_did_fe_2025.pdf"],
                "forbidden_ids": ["papers/digital_productivity_fe_2024.md", "papers/eco_ref_only_2025.md"],
                "evidence": [
                    {"file": "papers/smart_mfg_did_fe_2025.pdf", "kind": "term", "terms": ["智能制造"], "page": 1, "quote": "智能制造"},
                    {"file": "papers/smart_mfg_did_fe_2025.pdf", "kind": "method", "terms": ["双重差分法"], "page": 2, "quote": "双重差分法"},
                    {"file": "papers/smart_mfg_did_fe_2025.pdf", "kind": "method", "terms": ["固定效应模型"], "page": 2, "quote": "固定效应模型"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B11_method_contains_two_terms",
            "split": "blind",
            "category": "conjunction_and_scope",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找使用随机森林且包含区块链审计和内控评估的报告",
                "expected_conditions": [
                    {"kind": "method", "terms": ["随机森林"]},
                    {"kind": "term", "terms": ["区块链审计"]},
                    {"kind": "term", "terms": ["内控评估"]},
                    {"kind": "term", "terms": ["报告"]},
                ],
                "expected_full_ids": ["office/supply_chain_audit_zh_2025.md"],
                "forbidden_ids": ["office/cross_validation_only_report.md", "office/credit_rating_rf_unused_2025.md"],
                "evidence": [
                    {"file": "office/supply_chain_audit_zh_2025.md", "kind": "method", "terms": ["随机森林"], "quote": "随机森林"},
                    {"file": "office/supply_chain_audit_zh_2025.md", "kind": "term", "terms": ["区块链审计"], "quote": "区块链审计"},
                    {"file": "office/supply_chain_audit_zh_2025.md", "kind": "term", "terms": ["内控评估"], "quote": "内控评估"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B12_followup_two_methods_and_year",
            "split": "blind",
            "category": "conjunction_and_scope",
            "pool_scale": "base",
            "turns": [
                {
                    "action": "query",
                    "text": "找使用随机森林并且采用交叉验证的报告",
                    "expected_conditions": [
                        {"kind": "method", "terms": ["随机森林"]},
                        {"kind": "method", "terms": ["交叉验证"]},
                        {"kind": "term", "terms": ["报告"]},
                    ],
                    "expected_full_ids": ["office/default_pred_rf_cv_2025.md"],
                    "forbidden_ids": ["office/cross_validation_only_report.md"],
                    "evidence": [
                        {"file": "office/default_pred_rf_cv_2025.md", "kind": "method", "terms": ["随机森林"], "quote": "随机森林"},
                        {"file": "office/default_pred_rf_cv_2025.md", "kind": "method", "terms": ["交叉验证"], "quote": "交叉验证"},
                    ],
                    "ranking_pairs": [],
                },
                {
                    "action": "query",
                    "text": "只要2025年发表的",
                    "expected_conditions": [
                        {"kind": "method", "terms": ["随机森林"]},
                        {"kind": "method", "terms": ["交叉验证"]},
                        {"kind": "term", "terms": ["报告"]},
                        {"kind": "year", "start": 2025, "end": 2025},
                    ],
                    "expected_full_ids": ["office/default_pred_rf_cv_2025.md"],
                    "forbidden_ids": ["office/cross_validation_only_report.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
                {
                    "action": "resume",
                    "expected_conditions": [
                        {"kind": "method", "terms": ["随机森林"]},
                        {"kind": "method", "terms": ["交叉验证"]},
                        {"kind": "term", "terms": ["报告"]},
                        {"kind": "year", "start": 2025, "end": 2025},
                    ],
                    "expected_full_ids": ["office/default_pred_rf_cv_2025.md"],
                    "forbidden_ids": ["office/cross_validation_only_report.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
            ],
        },

        # --- 4. 无答案近似反例 (B13 - B16) ---
        {
            "id": "B13_no_formal_contract_near_miss",
            "split": "blind",
            "category": "no_full_near_miss",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找包含跨境外包服务和SLA验收标准的正式合同，不要草稿",
                "expected_conditions": [
                    {"kind": "term", "terms": ["跨境外包服务"]},
                    {"kind": "term", "terms": ["SLA验收标准"]},
                    {"kind": "term", "terms": ["正式合同"]},
                    {"kind": "exclude", "terms": ["草稿"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": ["contracts/cross_border_service_draft.md", "office/cross_border_policy_memo.md"],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B14_split_north_west_delivery_no_full",
            "split": "blind",
            "category": "no_full_near_miss",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找同时包含华北、西南和供应商报价的交付确认单",
                "expected_conditions": [
                    {"kind": "term", "terms": ["华北"]},
                    {"kind": "term", "terms": ["西南"]},
                    {"kind": "term", "terms": ["供应商报价"]},
                    {"kind": "term", "terms": ["交付确认单"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": [
                    "contracts/north_split_only.md",
                    "contracts/west_split_only.md",
                    "contracts/north_west_formal_contract_2025.docx",
                ],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B15_negated_iv_method_no_full",
            "split": "blind",
            "category": "no_full_near_miss",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找使用工具变量法的供应链融资论文",
                "expected_conditions": [
                    {"kind": "paper"},
                    {"kind": "method", "terms": ["工具变量法"]},
                    {"kind": "term", "terms": ["供应链融资"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": ["papers/iv_ref_only_2025.md", "papers/iv_unused_zh_2025.md"],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "B16_dual_carbon_en_pdf_mismatch_no_full",
            "split": "blind",
            "category": "no_full_near_miss",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找“碳达峰与碳中和”的英文PDF论文",
                "expected_conditions": [
                    {"kind": "language", "terms": ["英文"]},
                    {"kind": "format", "terms": ["pdf"]},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["碳达峰与碳中和"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": ["papers/dual_carbon_zh_2025.pdf", "papers/dual_carbon_en_2025.md"],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
    ]
    return cases + blind_cases


def main() -> None:
    build_v2_corpus()
    cases = build_v2_cases()
    cases_path = BASE / "cases.json"
    cases_path.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    missing = set()
    for c in cases:
        for t in c["turns"]:
            for fid in t.get("expected_full_ids", []) + t.get("forbidden_ids", []):
                if not (CORPUS / fid).exists():
                    missing.add(fid)
            for ev in t.get("evidence", []):
                if not (CORPUS / ev["file"]).exists():
                    missing.add(ev["file"])
    if missing:
        raise RuntimeError(f"标注引用了不存在的文件: {sorted(missing)}")

    readme = """# Smart Search 评测集 `smart_search_v0_2`

本目录保留 `smart_search_v0_1` 全套基线不变，在此基础上完成以下两项建设：

1. **修订原 30 题（`dev` 18 题 + `holdout` 12 题）**：
   - `C19` 严格保留「正式采购合同」文件身份限制，`expected_full_ids` 置空，前置评估报告 `supplier_eval_east_south.docx` 与网页公告列入 `forbidden_ids`；
   - 新增 26 份多格式样本（共 54 份文件），并将新增合格文件同步计入通用「采购合同 / 签字」回归题真值。
2. **新增 16 题盲测留出集（`blind`，`B01`–`B16`）**：
   - 办公文件身份（4 题）、科研方法与非采用（4 题）、连接词作用范围（4 题）、无答案近似反例（4 题）。
   - 修复前冻结题面、语料和预期答案，修复定型后仅评测一次，禁止根据盲测调参。

生成命令：
```powershell
python core/benchmarks/datasets/smart_search_v0_2/build_corpus.py
```
"""
    (BASE / "README.md").write_text(readme, encoding="utf-8")
    print(f"Generated {len([p for p in CORPUS.rglob('*') if p.is_file()])} corpus files and {len(cases)} cases in {BASE}")


if __name__ == "__main__":
    main()
