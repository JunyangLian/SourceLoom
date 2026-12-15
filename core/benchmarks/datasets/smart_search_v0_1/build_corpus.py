"""生成可复现智能检索评测集 `smart_search_v0_1`（多格式小型语料 + 30 案例 dev/holdout）。

用法：
    python core/benchmarks/datasets/smart_search_v0_1/build_corpus.py
"""
from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
CORPUS = BASE / "corpus"


def _write_pdf(path: Path, pages: list[str]) -> None:
    import fitz

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    for body in pages:
        page = doc.new_page()
        y = 64
        for line in body.splitlines():
            font = "china-s" if any(ord(ch) > 127 for ch in line) else "helv"
            page.insert_text((56, y), line, fontname=font, fontsize=11)
            y += 18
    doc.save(str(path))
    doc.close()


def _write_docx(path: Path, paragraphs: list[str], tables: list[list[list[str]]] | None = None) -> None:
    import docx

    path.parent.mkdir(parents=True, exist_ok=True)
    document = docx.Document()
    for p in paragraphs:
        document.add_paragraph(p)
    for rows in tables or []:
        tbl = document.add_table(rows=len(rows), cols=len(rows[0]))
        for r_idx, row in enumerate(rows):
            for c_idx, val in enumerate(row):
                tbl.cell(r_idx, c_idx).text = val
    document.save(str(path))


def _write_xlsx(path: Path, sheets: dict[str, list[list[str | int | float]]]) -> None:
    import openpyxl

    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        for row in rows:
            ws.append(list(row))
    wb.save(str(path))
    wb.close()


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.strip() + "\n", encoding="utf-8")


def build_corpus() -> None:
    if CORPUS.exists():
        import shutil
        shutil.rmtree(CORPUS)
    CORPUS.mkdir(parents=True, exist_ok=True)

    # 1. 多页中英文科研论文（PDF + MD）
    _write_pdf(
        CORPUS / "papers" / "digital_economy_2024.pdf",
        [
            "中国算力产业测度与低碳转型研究\n发表时间：2024年3月\n学术期刊\n摘要：本文系统测度碳排放强度的区域差异与变化趋势。",
            "第二章 理论机制与变量说明\n随着算力基础设施普及，数字经济通过优化要素配置促进产业减排，推动绿色技术溢出。",
            "第三章 实证设计与地区样本\n本文使用双重差分法（DID）识别政策冲击效果，并开展稳健性检验，样本覆盖中国地级市数据。",
        ],
    )
    _write_pdf(
        CORPUS / "papers" / "eco_single_pref_2024.pdf",
        [
            "城市群数字经济演进分析\n发表时间：2024年6月\n学术期刊\n摘要：本文分析数字经济对制造企业碳排放的影响机制。",
            "第二章 数据来源与基准回归\n实证研究采用中国地级市数据，引入双向固定效应并报告基准回归结果。",
        ],
    )
    _write_text(
        CORPUS / "papers" / "eco_no_pref_2024.md",
        """# 数字经济与宏观增长专题研究
发表时间：2024年8月
摘要：本文围绕数字经济与区域碳排放开展宏观分解讨论。
正文：文章采用省级面板数据进行初步描述统计，讨论数字经济如何重塑产业碳排放轨迹。
""",
    )
    _write_text(
        CORPUS / "papers" / "eco_review_2024.md",
        """# 数字经济与碳排放研究综述
发表时间：2024年9月
学术期刊
摘要：本综述梳理了近年来数字经济和碳排放领域的国内外文献脉络与研究展望。
""",
    )
    _write_text(
        CORPUS / "papers" / "eco_old_2021.md",
        """# 早期数字经济与碳排放测度
发表时间：2021年11月
学术期刊
摘要：本文测算早期数字经济对碳排放的阶段性影响。
实证部分本文使用双重差分法分析试点政策。
""",
    )
    _write_text(
        CORPUS / "papers" / "eco_ref_only_2025.md",
        """# 数字经济与绿色增长关系研究
发表时间：2025年2月
学术期刊
摘要：本文研究数字经济指数与碳排放效率之间的非线性关系。
本文采用面板回归，未采用双重差分法或固定效应模型。
参考文献：[1] 张三. DID 模型在区域评估中的应用, 2023.
""",
    )
    _write_text(
        CORPUS / "papers" / "eco_negated_did_2025.md",
        """# 数字经济治理机制研究（无需DID版）
发表时间：2025年4月
学术期刊
摘要：本文研究数字经济平台治理框架，重点考察碳排放核算标准。
方法说明：由于缺乏外生准自然实验，本文未使用DID。
""",
    )
    _write_pdf(
        CORPUS / "papers" / "green_finance_en_2025.pdf",
        [
            "Green Finance and Urban Pollution Reduction in China\nPublished online: January 2025\nAbstract: We evaluate how green finance instruments curb industrial pollution reduction targets across cities.",
            "Section 2 Empirical Strategy\nTo establish causality, we use difference-in-differences (DID) across pilot green finance reform zones.",
            "Section 3 Robustness Checks\nAdditional tests confirm that green finance lowers sulfur and particulate pollution emissions.",
        ],
    )
    _write_text(
        CORPUS / "papers" / "green_finance_cn_2025.md",
        """# 绿色金融对污染减排影响的实证研究
发表时间：2025年3月
学术期刊
摘要：本文系统评估绿色金融政策对地区污染减排的长期作用。
研究设计：本文采用双重差分法构建准自然实验，验证绿色金融与污染减排的因果效应。
""",
    )
    _write_text(
        CORPUS / "papers" / "digital_productivity_fe_2024.md",
        """# 数字化转型与制造业企业生产率提升路径
发表时间：2024年5月
学术期刊
摘要：本文聚焦数字化转型如何赋能企业生产率与全要素生产率增长。
实证方法：本文使用固定效应模型控制企业与年份个体异质性，检验数字化转型对企业生产率的净效应。
""",
    )
    _write_text(
        CORPUS / "papers" / "ai_split_only.md",
        """# 生成式人工智能辅助科研综述
发表时间：2024年7月
摘要：本文讨论人工智能大模型在文献整理与假设生成中的应用进展。
""",
    )
    _write_text(
        CORPUS / "papers" / "hydrogen_split_only.md",
        """# 氢能冶炼工艺能耗评估
发表时间：2024年7月
摘要：本文分析绿氢直接还原铁技术中的氢能冶炼热效率参数。
""",
    )
    _write_text(
        CORPUS / "papers" / "synth_ref_only_2025.md",
        """# 区域政策与数字经济评估
发表时间：2025年1月
摘要：本文评估区域算力网络下数字经济的发展规模。
参考文献：[2] Abadie. 合成控制法在宏观反事实分析中的应用.
""",
    )
    _write_text(
        CORPUS / "papers" / "synth_negated_2025.md",
        """# 数字经济试点评估方法对比
发表时间：2025年2月
摘要：本文研究数字经济试点的就业溢出效应，由于控制组数量有限，本文未采用合成控制法。
""",
    )

    # 2. 办公合同、预算、供应商方案与研发材料（DOCX / PDF / XLSX / HTML / MD / TXT）
    _write_docx(
        CORPUS / "contracts" / "formal_procurement_2025.docx",
        [
            "正式采购合同（2025年度设备采购）",
            "第一条 合同标的：本采购合同约定了核心服务器及配套存储设备的供货清单。",
            "第二条 验收标准：设备到货后须依据国家标准与附件验收标准完成连续 72 小时联调测试。",
            "第三条 签署生效：本合同一式四份，自甲乙双方授权代表签字并加盖公章之日起生效。",
        ],
    )
    _write_text(
        CORPUS / "contracts" / "procurement_draft.md",
        """# 采购合同（草稿）
状态：草稿，仅供内部法务讨论。
本采购合同草案包含初步交付条款与验收标准建议，尚未最终签字。
""",
    )
    _write_text(
        CORPUS / "contracts" / "procurement_template.md",
        """# 标准设备采购合同模板
用途：通用模板文本，签署时请替换括号字段。
本采购合同包含验收标准框架及签字栏位示例。
""",
    )
    _write_docx(
        CORPUS / "contracts" / "supplier_eval_east_south.docx",
        [
            "2025年度供应链采购专项评估报告",
            "一、背景：本采购合同前置阶段重点对比了华东和华南两地核心供应商报价及交期稳定性。",
        ],
        tables=[[
            ["区域", "供应商报价基准", "验收条款"],
            ["华东", "硬件包 120 万元", "严格执行三级验收标准"],
            ["华南", "硬件包 116 万元", "执行联合验收标准及驻场签字"],
        ]],
    )
    _write_html(
        CORPUS / "office" / "supplier_east_south_web.html",
        """<!DOCTYPE html>
<html><head><title>供应商评审公告</title><style>.h{color:red}</style></head>
<body>
<h1>华东和华南供应商报价初筛说明</h1>
<p>本文为公告网页，汇总华东地区与华南地区候选厂商的供应商报价区间，尚不是正式采购合同，不含验收标准明细。</p>
</body></html>
""",
    )
    _write_pdf(
        CORPUS / "budgets" / "budget_en_2025.pdf",
        [
            "Annual Project Budget Plan 2025 (English Edition)\nSection 1: Overview of project budget allocations across R&D and cloud infrastructure.",
            "Section 2: Quarterly Breakdown\nQ1-Q4 budget disbursements require finance controller sign-off and audit logs.",
        ],
    )
    _write_text(
        CORPUS / "budgets" / "budget_en_2025.md",
        """# Project Budget Allocation 2025 (English)
This English summary covers quarterly project budget tracks and departmental spending ceilings.
All cost centers report variance monthly.
""",
    )
    _write_pdf(
        CORPUS / "budgets" / "project_budget_zh.pdf",
        [
            "2025年度项目预算执行说明书\n第一部分：年度总项目预算规模与科目分类说明。",
            "第二部分：各部门项目预算分配与季度核算口径。",
        ],
    )
    _write_text(
        CORPUS / "budgets" / "project_budget_zh.md",
        """# 中文项目预算汇编
本文件整理研发与运维条线的年度项目预算指标，以及资金核对口径。
""",
    )
    _write_text(
        CORPUS / "contracts" / "budget_signed_memo.md",
        """# 年度专项实施备忘录
内容：本备忘录确认项目资金预算科目已核定，经项目负责人与财务总监签字归档。
""",
    )
    _write_text(
        CORPUS / "contracts" / "execution_signed_only.md",
        """# 现场交付确认单
内容：硬件设备已完成现场开箱清点并完成甲方工程代表签字，不涉及财务费用或开支测算。
""",
    )
    _write_xlsx(
        CORPUS / "office" / "q3_procurement_ledger.xlsx",
        {
            "采购台账": [
                ["编号", "类别", "摘要", "状态"],
                ["PO-2025-01", "采购合同", "华东节点服务器采购台账", "已签字"],
            ],
            "预算执行": [
                ["科目", "项目预算(万元)", "已核对(万元)"],
                ["算力平台", 320, 280],
            ],
            "验收标准": [
                ["条款", "指标", "说明"],
                ["AC-01", "验收标准", "整机满载拷机 72 小时零故障"],
            ],
        },
    )
    _write_text(
        CORPUS / "rd" / "rd_innovation_budget.md",
        """# “研发与创新”专项经费及预算核对
本文件登记国家“研发与创新”重点专项资金使用明细，并已完成季度预算核对与科目审计。
""",
    )
    _write_text(
        CORPUS / "rd" / "rd_split_control.md",
        """# 研发立项与创新激励拆分管理办法
第一章 说明基础研发考核指标。
第二章 说明科技成果转化与创新团队激励机制，两者独立核算。
""",
    )


def _write_html(path: Path, html: str) -> None:
    _write_text(path, html)


def build_cases() -> list[dict]:
    cases: list[dict] = [
        # ======================== 1. cross_and_multipage (3 dev + 2 holdout) ========================
        {
            "id": "C01_multipage_pdf",
            "split": "dev",
            "category": "cross_and_multipage",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找2023年以后发表的，同时研究碳排放和数字经济，并且使用双重差分法的论文",
                "expected_conditions": [
                    {"kind": "year", "start": 2024, "end": None},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["碳排放"]},
                    {"kind": "term", "terms": ["数字经济"]},
                    {"kind": "method", "terms": ["双重差分法"]},
                ],
                "expected_full_ids": ["papers/digital_economy_2024.pdf"],
                "forbidden_ids": ["papers/eco_old_2021.md", "papers/eco_ref_only_2025.md", "papers/eco_negated_did_2025.md"],
                "evidence": [
                    {"file": "papers/digital_economy_2024.pdf", "kind": "year", "page": 1, "quote": "2024"},
                    {"file": "papers/digital_economy_2024.pdf", "kind": "term", "terms": ["碳排放"], "page": 1, "quote": "碳排放"},
                    {"file": "papers/digital_economy_2024.pdf", "kind": "term", "terms": ["数字经济"], "page": 2, "quote": "数字经济"},
                    {"file": "papers/digital_economy_2024.pdf", "kind": "method", "terms": ["双重差分法"], "page": 3, "quote": "双重差分法"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C02_xlsx_multisheet",
            "split": "dev",
            "category": "cross_and_multipage",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找同时包含采购合同、项目预算和验收标准的xlsx文件",
                "expected_conditions": [
                    {"kind": "format", "terms": ["xlsx"]},
                    {"kind": "term", "terms": ["采购合同"]},
                    {"kind": "term", "terms": ["项目预算"]},
                    {"kind": "term", "terms": ["验收标准"]},
                ],
                "expected_full_ids": ["office/q3_procurement_ledger.xlsx"],
                "forbidden_ids": ["contracts/formal_procurement_2025.docx"],
                "evidence": [
                    {"file": "office/q3_procurement_ledger.xlsx", "kind": "term", "terms": ["采购合同"], "sheet": "采购台账", "quote": "采购合同"},
                    {"file": "office/q3_procurement_ledger.xlsx", "kind": "term", "terms": ["项目预算"], "sheet": "预算执行", "quote": "项目预算"},
                    {"file": "office/q3_procurement_ledger.xlsx", "kind": "term", "terms": ["验收标准"], "sheet": "验收标准", "quote": "验收标准"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C03_large_pool_180plus",
            "split": "dev",
            "category": "cross_and_multipage",
            "pool_scale": "large_180",
            "turns": [{
                "action": "query",
                "text": "找包含采购合同和验收标准，且有签字的文件，不要草稿和模板",
                "expected_conditions": [
                    {"kind": "term", "terms": ["采购合同"]},
                    {"kind": "term", "terms": ["验收标准"]},
                    {"kind": "term", "terms": ["签字"]},
                    {"kind": "exclude", "terms": ["草稿"]},
                    {"kind": "exclude", "terms": ["模板"]},
                ],
                "expected_full_ids": [
                    "contracts/formal_procurement_2025.docx",
                    "contracts/supplier_eval_east_south.docx",
                    "office/q3_procurement_ledger.xlsx",
                ],
                "forbidden_ids": ["contracts/procurement_draft.md", "contracts/procurement_template.md"],
                "evidence": [
                    {"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["采购合同"], "quote": "采购合同"},
                    {"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["验收标准"], "quote": "验收标准"},
                    {"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["签字"], "quote": "签字"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C04_multipage_en_pdf",
            "split": "holdout",
            "category": "cross_and_multipage",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找2025年发表的，研究green finance和pollution reduction，并且使用difference-in-differences的英文PDF论文",
                "expected_conditions": [
                    {"kind": "year", "start": 2025, "end": 2025},
                    {"kind": "language", "terms": ["英文"]},
                    {"kind": "format", "terms": ["pdf"]},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["green finance"]},
                    {"kind": "term", "terms": ["pollution reduction"]},
                    {"kind": "method", "terms": ["difference-in-differences"]},
                ],
                "expected_full_ids": ["papers/green_finance_en_2025.pdf"],
                "forbidden_ids": ["papers/green_finance_cn_2025.md"],
                "evidence": [
                    {"file": "papers/green_finance_en_2025.pdf", "kind": "year", "page": 1, "quote": "2025"},
                    {"file": "papers/green_finance_en_2025.pdf", "kind": "term", "terms": ["green finance"], "page": 1, "quote": "green finance"},
                    {"file": "papers/green_finance_en_2025.pdf", "kind": "term", "terms": ["pollution reduction"], "page": 1, "quote": "pollution reduction"},
                    {"file": "papers/green_finance_en_2025.pdf", "kind": "method", "terms": ["difference-in-differences"], "page": 2, "quote": "difference-in-differences"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C05_docx_table_cross_section",
            "split": "holdout",
            "category": "cross_and_multipage",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找同时涉及采购合同、华东、华南和供应商报价的docx文件",
                "expected_conditions": [
                    {"kind": "format", "terms": ["docx"]},
                    {"kind": "term", "terms": ["采购合同"]},
                    {"kind": "term", "terms": ["华东"]},
                    {"kind": "term", "terms": ["华南"]},
                    {"kind": "term", "terms": ["供应商报价"]},
                ],
                "expected_full_ids": ["contracts/supplier_eval_east_south.docx"],
                "forbidden_ids": ["office/supplier_east_south_web.html"],
                "evidence": [
                    {"file": "contracts/supplier_eval_east_south.docx", "kind": "term", "terms": ["采购合同"], "quote": "采购合同"},
                    {"file": "contracts/supplier_eval_east_south.docx", "kind": "term", "terms": ["华东"], "quote": "华东"},
                    {"file": "contracts/supplier_eval_east_south.docx", "kind": "term", "terms": ["供应商报价"], "quote": "供应商报价"},
                ],
                "ranking_pairs": [],
            }],
        },

        # ======================== 2. negation_and_or (3 dev + 2 holdout) ========================
        {
            "id": "C06_neg_scope_two_items",
            "split": "dev",
            "category": "negation_and_or",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找采购合同，不要草稿和模板",
                "expected_conditions": [
                    {"kind": "term", "terms": ["采购合同"]},
                    {"kind": "exclude", "terms": ["草稿"]},
                    {"kind": "exclude", "terms": ["模板"]},
                ],
                "expected_full_ids": [
                    "contracts/formal_procurement_2025.docx",
                    "contracts/supplier_eval_east_south.docx",
                    "office/q3_procurement_ledger.xlsx",
                ],
                "forbidden_ids": ["contracts/procurement_draft.md", "contracts/procurement_template.md", "office/supplier_east_south_web.html"],
                "evidence": [
                    {"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["采购合同"], "quote": "采购合同"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C07_neg_no_spillover",
            "split": "dev",
            "category": "negation_and_or",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找采购合同，不要草稿，必须包含验收标准",
                "expected_conditions": [
                    {"kind": "term", "terms": ["采购合同"]},
                    {"kind": "exclude", "terms": ["草稿"]},
                    {"kind": "term", "terms": ["验收标准"]},
                ],
                "expected_full_ids": [
                    "contracts/formal_procurement_2025.docx",
                    "contracts/supplier_eval_east_south.docx",
                    "contracts/procurement_template.md",
                    "office/q3_procurement_ledger.xlsx",
                ],
                "forbidden_ids": ["contracts/procurement_draft.md"],
                "evidence": [
                    {"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["验收标准"], "quote": "验收标准"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C08_or_plus_exclude",
            "split": "dev",
            "category": "negation_and_or",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "预算或合同，排除草稿，排除模板",
                "expected_conditions": [
                    {"kind": "term", "terms": ["预算", "合同"]},
                    {"kind": "exclude", "terms": ["草稿"]},
                    {"kind": "exclude", "terms": ["模板"]},
                ],
                "expected_full_ids": [
                    "budgets/budget_en_2025.pdf",
                    "budgets/budget_en_2025.md",
                    "budgets/project_budget_zh.pdf",
                    "budgets/project_budget_zh.md",
                    "contracts/budget_signed_memo.md",
                    "contracts/formal_procurement_2025.docx",
                    "contracts/supplier_eval_east_south.docx",
                    "office/q3_procurement_ledger.xlsx",
                    "rd/rd_innovation_budget.md",
                ],
                "forbidden_ids": ["contracts/procurement_draft.md", "contracts/procurement_template.md"],
                "evidence": [
                    {"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["预算", "合同"], "quote": "合同"},
                    {"file": "budgets/project_budget_zh.pdf", "kind": "term", "terms": ["预算", "合同"], "page": 1, "quote": "预算"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C09_avoid_method_did",
            "split": "holdout",
            "category": "negation_and_or",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找数字经济的论文，排除使用DID的",
                "expected_conditions": [
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["数字经济"]},
                    {"kind": "avoid_method", "terms": ["DID"]},
                ],
                "expected_full_ids": ["papers/eco_ref_only_2025.md", "papers/eco_negated_did_2025.md"],
                "forbidden_ids": ["papers/digital_economy_2024.pdf", "papers/eco_old_2021.md"],
                "evidence": [
                    {"file": "papers/eco_negated_did_2025.md", "kind": "term", "terms": ["数字经济"], "quote": "数字经济"},
                    {"file": "papers/eco_negated_did_2025.md", "kind": "avoid_method", "terms": ["DID"], "quote": "未使用DID"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C10_exclude_pdf_format",
            "split": "holdout",
            "category": "negation_and_or",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找关于碳排放和数字经济的论文，不要PDF",
                "expected_conditions": [
                    {"kind": "exclude_format", "terms": ["pdf"]},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["碳排放"]},
                    {"kind": "term", "terms": ["数字经济"]},
                ],
                "expected_full_ids": [
                    "papers/eco_negated_did_2025.md",
                    "papers/eco_no_pref_2024.md",
                    "papers/eco_old_2021.md",
                    "papers/eco_ref_only_2025.md",
                    "papers/eco_review_2024.md",
                ],
                "forbidden_ids": ["papers/digital_economy_2024.pdf", "papers/eco_single_pref_2024.pdf"],
                "evidence": [
                    {"file": "papers/eco_no_pref_2024.md", "kind": "term", "terms": ["碳排放"], "quote": "碳排放"},
                    {"file": "papers/eco_no_pref_2024.md", "kind": "term", "terms": ["数字经济"], "quote": "数字经济"},
                ],
                "ranking_pairs": [],
            }],
        },

        # ======================== 3. preference (3 dev + 2 holdout) ========================
        {
            "id": "C11_two_prefs_scope",
            "split": "dev",
            "category": "preference",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找数字经济，最好包含地级市数据和稳健性检验，不要综述",
                "expected_conditions": [
                    {"kind": "term", "terms": ["数字经济"]},
                    {"kind": "prefer", "terms": ["地级市数据"]},
                    {"kind": "prefer", "terms": ["稳健性检验"]},
                    {"kind": "exclude", "terms": ["综述"]},
                ],
                "expected_full_ids": [
                    "papers/digital_economy_2024.pdf",
                    "papers/eco_single_pref_2024.pdf",
                    "papers/eco_no_pref_2024.md",
                    "papers/eco_old_2021.md",
                    "papers/eco_ref_only_2025.md",
                    "papers/eco_negated_did_2025.md",
                    "papers/synth_ref_only_2025.md",
                    "papers/synth_negated_2025.md",
                ],
                "forbidden_ids": ["papers/eco_review_2024.md"],
                "evidence": [
                    {"file": "papers/digital_economy_2024.pdf", "kind": "term", "terms": ["数字经济"], "page": 2, "quote": "数字经济"},
                    {"file": "papers/eco_no_pref_2024.md", "kind": "term", "terms": ["数字经济"], "quote": "数字经济"},
                ],
                "ranking_pairs": [
                    ["papers/digital_economy_2024.pdf", "papers/eco_single_pref_2024.pdf"],
                    ["papers/eco_single_pref_2024.pdf", "papers/eco_no_pref_2024.md"],
                ],
            }],
        },
        {
            "id": "C12_prefer_en_pdf",
            "split": "dev",
            "category": "preference",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找项目预算，最好是英文PDF",
                "expected_conditions": [
                    {"kind": "prefer", "mode": "language", "terms": ["英文"]},
                    {"kind": "prefer", "mode": "format", "terms": ["pdf"]},
                    {"kind": "term", "terms": ["项目预算"]},
                ],
                "expected_full_ids": [
                    "budgets/budget_en_2025.pdf",
                    "budgets/budget_en_2025.md",
                    "budgets/project_budget_zh.pdf",
                    "budgets/project_budget_zh.md",
                    "office/q3_procurement_ledger.xlsx",
                ],
                "forbidden_ids": [],
                "evidence": [
                    {"file": "budgets/budget_en_2025.pdf", "kind": "term", "terms": ["项目预算"], "page": 1, "quote": "Project Budget"},
                    {"file": "budgets/project_budget_zh.pdf", "kind": "term", "terms": ["项目预算"], "page": 1, "quote": "项目预算"},
                ],
                "ranking_pairs": [
                    ["budgets/budget_en_2025.pdf", "budgets/budget_en_2025.md"],
                    ["budgets/budget_en_2025.pdf", "budgets/project_budget_zh.md"],
                    ["budgets/project_budget_zh.pdf", "budgets/project_budget_zh.md"],
                ],
            }],
        },
        {
            "id": "C13_prefer_no_spillover_hard",
            "split": "dev",
            "category": "preference",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "最好包含预算，但必须有签字，不要草稿和模板",
                "expected_conditions": [
                    {"kind": "prefer", "terms": ["预算"]},
                    {"kind": "term", "terms": ["签字"]},
                    {"kind": "exclude", "terms": ["草稿"]},
                    {"kind": "exclude", "terms": ["模板"]},
                ],
                "expected_full_ids": [
                    "contracts/budget_signed_memo.md",
                    "contracts/formal_procurement_2025.docx",
                    "contracts/supplier_eval_east_south.docx",
                    "contracts/execution_signed_only.md",
                    "office/q3_procurement_ledger.xlsx",
                ],
                "forbidden_ids": ["contracts/procurement_draft.md", "contracts/procurement_template.md"],
                "evidence": [
                    {"file": "contracts/budget_signed_memo.md", "kind": "term", "terms": ["签字"], "quote": "签字"},
                    {"file": "contracts/execution_signed_only.md", "kind": "term", "terms": ["签字"], "quote": "签字"},
                ],
                "ranking_pairs": [
                    ["contracts/budget_signed_memo.md", "contracts/execution_signed_only.md"],
                    ["office/q3_procurement_ledger.xlsx", "contracts/formal_procurement_2025.docx"],
                ],
            }],
        },
        {
            "id": "C14_prefer_method_did",
            "split": "holdout",
            "category": "preference",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找数字经济和碳排放，优先使用DID，不要综述",
                "expected_conditions": [
                    {"kind": "term", "terms": ["数字经济"]},
                    {"kind": "term", "terms": ["碳排放"]},
                    {"kind": "prefer", "mode": "method", "terms": ["DID"]},
                    {"kind": "exclude", "terms": ["综述"]},
                ],
                "expected_full_ids": [
                    "papers/digital_economy_2024.pdf",
                    "papers/eco_old_2021.md",
                    "papers/eco_negated_did_2025.md",
                    "papers/eco_no_pref_2024.md",
                    "papers/eco_ref_only_2025.md",
                    "papers/eco_single_pref_2024.pdf",
                ],
                "forbidden_ids": ["papers/eco_review_2024.md"],
                "evidence": [
                    {"file": "papers/digital_economy_2024.pdf", "kind": "prefer", "terms": ["DID"], "page": 3, "quote": "双重差分法"},
                ],
                "ranking_pairs": [
                    ["papers/digital_economy_2024.pdf", "papers/eco_ref_only_2025.md"],
                    ["papers/eco_old_2021.md", "papers/eco_negated_did_2025.md"],
                ],
            }],
        },
        {
            "id": "C15_hard_only_en_pdf",
            "split": "holdout",
            "category": "preference",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找项目预算，只要英文PDF",
                "expected_conditions": [
                    {"kind": "language", "terms": ["英文"]},
                    {"kind": "format", "terms": ["pdf"]},
                    {"kind": "term", "terms": ["项目预算"]},
                ],
                "expected_full_ids": ["budgets/budget_en_2025.pdf"],
                "forbidden_ids": ["budgets/budget_en_2025.md", "budgets/project_budget_zh.md"],
                "evidence": [
                    {"file": "budgets/budget_en_2025.pdf", "kind": "term", "terms": ["项目预算"], "page": 1, "quote": "Project Budget"},
                ],
                "ranking_pairs": [],
            }],
        },

        # ======================== 4. colloquial_and_bilingual (3 dev + 2 holdout) ========================
        {
            "id": "C16_colloquial_digital_carbon",
            "split": "dev",
            "category": "colloquial_and_bilingual",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找2023年以后发表的，聊聊数字经济如何影响碳排放的论文，排除综述",
                "expected_conditions": [
                    {"kind": "year", "start": 2024, "end": None},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["数字经济"]},
                    {"kind": "term", "terms": ["碳排放"]},
                    {"kind": "exclude", "terms": ["综述"]},
                ],
                "expected_full_ids": [
                    "papers/digital_economy_2024.pdf",
                    "papers/eco_single_pref_2024.pdf",
                    "papers/eco_no_pref_2024.md",
                    "papers/eco_ref_only_2025.md",
                    "papers/eco_negated_did_2025.md",
                ],
                "forbidden_ids": ["papers/eco_review_2024.md", "papers/eco_old_2021.md"],
                "evidence": [
                    {"file": "papers/digital_economy_2024.pdf", "kind": "term", "terms": ["数字经济"], "page": 2, "quote": "数字经济"},
                    {"file": "papers/digital_economy_2024.pdf", "kind": "term", "terms": ["碳排放"], "page": 1, "quote": "碳排放"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C17_colloquial_green_finance_en",
            "split": "dev",
            "category": "colloquial_and_bilingual",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "之前看过一篇用双重差分法分析green finance对pollution reduction影响的英文论文",
                "expected_conditions": [
                    {"kind": "language", "terms": ["英文"]},
                    {"kind": "paper"},
                    {"kind": "method", "terms": ["双重差分法"]},
                    {"kind": "term", "terms": ["green finance"]},
                    {"kind": "term", "terms": ["pollution reduction"]},
                ],
                "expected_full_ids": ["papers/green_finance_en_2025.pdf"],
                "forbidden_ids": ["papers/green_finance_cn_2025.md"],
                "evidence": [
                    {"file": "papers/green_finance_en_2025.pdf", "kind": "method", "terms": ["双重差分法"], "page": 2, "quote": "difference-in-differences"},
                    {"file": "papers/green_finance_en_2025.pdf", "kind": "term", "terms": ["green finance"], "page": 1, "quote": "green finance"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C18_quoted_phrase_preserved",
            "split": "dev",
            "category": "colloquial_and_bilingual",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找“研发与创新”和预算核对的文件",
                "expected_conditions": [
                    {"kind": "term", "terms": ["研发与创新"]},
                    {"kind": "term", "terms": ["预算核对"]},
                ],
                "expected_full_ids": ["rd/rd_innovation_budget.md"],
                "forbidden_ids": ["rd/rd_split_control.md"],
                "evidence": [
                    {"file": "rd/rd_innovation_budget.md", "kind": "term", "terms": ["研发与创新"], "quote": "研发与创新"},
                    {"file": "rd/rd_innovation_budget.md", "kind": "term", "terms": ["预算核对"], "quote": "预算核对"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C19_colloquial_supplier_contract",
            "split": "holdout",
            "category": "colloquial_and_bilingual",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找那份对比华东和华南供应商报价并含验收标准的正式采购合同",
                "expected_conditions": [
                    {"kind": "term", "terms": ["华东"]},
                    {"kind": "term", "terms": ["华南"]},
                    {"kind": "term", "terms": ["供应商报价"]},
                    {"kind": "term", "terms": ["验收标准"]},
                    {"kind": "term", "terms": ["采购合同"]},
                ],
                "expected_full_ids": ["contracts/supplier_eval_east_south.docx"],
                "forbidden_ids": ["office/supplier_east_south_web.html", "contracts/formal_procurement_2025.docx"],
                "evidence": [
                    {"file": "contracts/supplier_eval_east_south.docx", "kind": "term", "terms": ["供应商报价"], "quote": "供应商报价"},
                    {"file": "contracts/supplier_eval_east_south.docx", "kind": "term", "terms": ["验收标准"], "quote": "验收标准"},
                ],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C20_colloquial_fe_productivity",
            "split": "holdout",
            "category": "colloquial_and_bilingual",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "帮我找评估数字化转型对企业生产率影响的固定效应中文研究",
                "expected_conditions": [
                    {"kind": "language", "terms": ["中文"]},
                    {"kind": "term", "terms": ["数字化转型"]},
                    {"kind": "term", "terms": ["企业生产率"]},
                    {"kind": "method", "terms": ["固定效应"]},
                ],
                "expected_full_ids": ["papers/digital_productivity_fe_2024.md"],
                "forbidden_ids": ["papers/green_finance_en_2025.pdf"],
                "evidence": [
                    {"file": "papers/digital_productivity_fe_2024.md", "kind": "term", "terms": ["数字化转型"], "quote": "数字化转型"},
                    {"file": "papers/digital_productivity_fe_2024.md", "kind": "term", "terms": ["企业生产率"], "quote": "企业生产率"},
                    {"file": "papers/digital_productivity_fe_2024.md", "kind": "method", "terms": ["固定效应"], "quote": "固定效应"},
                ],
                "ranking_pairs": [],
            }],
        },

        # ======================== 5. followup_and_resume (3 dev + 2 holdout) ========================
        {
            "id": "C21_followup_exclude_and_resume",
            "split": "dev",
            "category": "followup_and_resume",
            "pool_scale": "base",
            "turns": [
                {
                    "action": "query",
                    "text": "找采购合同",
                    "expected_conditions": [{"kind": "term", "terms": ["采购合同"]}],
                    "expected_full_ids": [
                        "contracts/formal_procurement_2025.docx",
                        "contracts/procurement_draft.md",
                        "contracts/procurement_template.md",
                        "contracts/supplier_eval_east_south.docx",
                        "office/q3_procurement_ledger.xlsx",
                    ],
                    "forbidden_ids": [],
                    "evidence": [{"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["采购合同"], "quote": "采购合同"}],
                    "ranking_pairs": [],
                },
                {
                    "action": "query",
                    "text": "不要草稿和模板",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["采购合同"]},
                        {"kind": "exclude", "terms": ["草稿"]},
                        {"kind": "exclude", "terms": ["模板"]},
                    ],
                    "expected_full_ids": [
                        "contracts/formal_procurement_2025.docx",
                        "contracts/supplier_eval_east_south.docx",
                        "office/q3_procurement_ledger.xlsx",
                    ],
                    "forbidden_ids": ["contracts/procurement_draft.md", "contracts/procurement_template.md"],
                    "evidence": [{"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["采购合同"], "quote": "采购合同"}],
                    "ranking_pairs": [],
                },
                {
                    "action": "resume",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["采购合同"]},
                        {"kind": "exclude", "terms": ["草稿"]},
                        {"kind": "exclude", "terms": ["模板"]},
                    ],
                    "expected_full_ids": [
                        "contracts/formal_procurement_2025.docx",
                        "contracts/supplier_eval_east_south.docx",
                        "office/q3_procurement_ledger.xlsx",
                    ],
                    "forbidden_ids": ["contracts/procurement_draft.md", "contracts/procurement_template.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
            ],
        },
        {
            "id": "C22_followup_method_and_remove",
            "split": "dev",
            "category": "followup_and_resume",
            "pool_scale": "base",
            "turns": [
                {
                    "action": "query",
                    "text": "找2023年以后发表的数字经济和碳排放论文，排除综述",
                    "expected_conditions": [
                        {"kind": "year", "start": 2024, "end": None},
                        {"kind": "paper"},
                        {"kind": "term", "terms": ["数字经济"]},
                        {"kind": "term", "terms": ["碳排放"]},
                        {"kind": "exclude", "terms": ["综述"]},
                    ],
                    "expected_full_ids": [
                        "papers/digital_economy_2024.pdf",
                        "papers/eco_single_pref_2024.pdf",
                        "papers/eco_no_pref_2024.md",
                        "papers/eco_ref_only_2025.md",
                        "papers/eco_negated_did_2025.md",
                    ],
                    "forbidden_ids": ["papers/eco_review_2024.md", "papers/eco_old_2021.md"],
                    "evidence": [{"file": "papers/digital_economy_2024.pdf", "kind": "term", "terms": ["数字经济"], "page": 2, "quote": "数字经济"}],
                    "ranking_pairs": [],
                },
                {
                    "action": "query",
                    "text": "只保留使用双重差分法的",
                    "expected_conditions": [
                        {"kind": "year", "start": 2024, "end": None},
                        {"kind": "paper"},
                        {"kind": "term", "terms": ["数字经济"]},
                        {"kind": "term", "terms": ["碳排放"]},
                        {"kind": "exclude", "terms": ["综述"]},
                        {"kind": "method", "terms": ["双重差分法"]},
                    ],
                    "expected_full_ids": ["papers/digital_economy_2024.pdf"],
                    "forbidden_ids": ["papers/eco_ref_only_2025.md", "papers/eco_negated_did_2025.md"],
                    "evidence": [{"file": "papers/digital_economy_2024.pdf", "kind": "method", "terms": ["双重差分法"], "page": 3, "quote": "双重差分法"}],
                    "ranking_pairs": [],
                },
                {
                    "action": "remove",
                    "remove_kind": "method",
                    "expected_conditions": [
                        {"kind": "year", "start": 2024, "end": None},
                        {"kind": "paper"},
                        {"kind": "term", "terms": ["数字经济"]},
                        {"kind": "term", "terms": ["碳排放"]},
                        {"kind": "exclude", "terms": ["综述"]},
                    ],
                    "expected_full_ids": [
                        "papers/digital_economy_2024.pdf",
                        "papers/eco_single_pref_2024.pdf",
                        "papers/eco_no_pref_2024.md",
                        "papers/eco_ref_only_2025.md",
                        "papers/eco_negated_did_2025.md",
                    ],
                    "forbidden_ids": ["papers/eco_review_2024.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
            ],
        },
        {
            "id": "C23_followup_soft_to_hard",
            "split": "dev",
            "category": "followup_and_resume",
            "pool_scale": "base",
            "turns": [
                {
                    "action": "query",
                    "text": "找项目预算",
                    "expected_conditions": [{"kind": "term", "terms": ["项目预算"]}],
                    "expected_full_ids": [
                        "budgets/budget_en_2025.pdf",
                        "budgets/budget_en_2025.md",
                        "budgets/project_budget_zh.pdf",
                        "budgets/project_budget_zh.md",
                        "office/q3_procurement_ledger.xlsx",
                    ],
                    "forbidden_ids": [],
                    "evidence": [{"file": "budgets/project_budget_zh.pdf", "kind": "term", "terms": ["项目预算"], "page": 1, "quote": "项目预算"}],
                    "ranking_pairs": [],
                },
                {
                    "action": "query",
                    "text": "最好是英文PDF",
                    "expected_conditions": [
                        {"kind": "prefer", "mode": "language", "terms": ["英文"]},
                        {"kind": "prefer", "mode": "format", "terms": ["pdf"]},
                        {"kind": "term", "terms": ["项目预算"]},
                    ],
                    "expected_full_ids": [
                        "budgets/budget_en_2025.pdf",
                        "budgets/budget_en_2025.md",
                        "budgets/project_budget_zh.pdf",
                        "budgets/project_budget_zh.md",
                        "office/q3_procurement_ledger.xlsx",
                    ],
                    "forbidden_ids": [],
                    "evidence": [],
                    "ranking_pairs": [["budgets/budget_en_2025.pdf", "budgets/project_budget_zh.md"]],
                },
                {
                    "action": "query",
                    "text": "只要英文PDF",
                    "expected_conditions": [
                        {"kind": "language", "terms": ["英文"]},
                        {"kind": "format", "terms": ["pdf"]},
                        {"kind": "term", "terms": ["项目预算"]},
                    ],
                    "expected_full_ids": ["budgets/budget_en_2025.pdf"],
                    "forbidden_ids": ["budgets/budget_en_2025.md", "budgets/project_budget_zh.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
            ],
        },
        {
            "id": "C24_followup_recent_years_resume",
            "split": "holdout",
            "category": "followup_and_resume",
            "pool_scale": "base",
            "turns": [
                {
                    "action": "query",
                    "text": "找数字经济和碳排放的论文，不要综述",
                    "expected_conditions": [
                        {"kind": "paper"},
                        {"kind": "term", "terms": ["数字经济"]},
                        {"kind": "term", "terms": ["碳排放"]},
                        {"kind": "exclude", "terms": ["综述"]},
                    ],
                    "expected_full_ids": [
                        "papers/digital_economy_2024.pdf",
                        "papers/eco_single_pref_2024.pdf",
                        "papers/eco_no_pref_2024.md",
                        "papers/eco_old_2021.md",
                        "papers/eco_ref_only_2025.md",
                        "papers/eco_negated_did_2025.md",
                    ],
                    "forbidden_ids": ["papers/eco_review_2024.md"],
                    "evidence": [{"file": "papers/eco_old_2021.md", "kind": "term", "terms": ["数字经济"], "quote": "数字经济"}],
                    "ranking_pairs": [],
                },
                {
                    "action": "query",
                    "text": "只保留2023年以后的",
                    "expected_conditions": [
                        {"kind": "year", "start": 2024, "end": None},
                        {"kind": "paper"},
                        {"kind": "term", "terms": ["数字经济"]},
                        {"kind": "term", "terms": ["碳排放"]},
                        {"kind": "exclude", "terms": ["综述"]},
                    ],
                    "expected_full_ids": [
                        "papers/digital_economy_2024.pdf",
                        "papers/eco_single_pref_2024.pdf",
                        "papers/eco_no_pref_2024.md",
                        "papers/eco_ref_only_2025.md",
                        "papers/eco_negated_did_2025.md",
                    ],
                    "forbidden_ids": ["papers/eco_old_2021.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
                {
                    "action": "resume",
                    "expected_conditions": [
                        {"kind": "year", "start": 2024, "end": None},
                        {"kind": "paper"},
                        {"kind": "term", "terms": ["数字经济"]},
                        {"kind": "term", "terms": ["碳排放"]},
                        {"kind": "exclude", "terms": ["综述"]},
                    ],
                    "expected_full_ids": [
                        "papers/digital_economy_2024.pdf",
                        "papers/eco_single_pref_2024.pdf",
                        "papers/eco_no_pref_2024.md",
                        "papers/eco_ref_only_2025.md",
                        "papers/eco_negated_did_2025.md",
                    ],
                    "forbidden_ids": ["papers/eco_old_2021.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
            ],
        },
        {
            "id": "C25_followup_add_exclude_and_remove",
            "split": "holdout",
            "category": "followup_and_resume",
            "pool_scale": "base",
            "turns": [
                {
                    "action": "query",
                    "text": "找采购合同，必须包含验收标准",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["采购合同"]},
                        {"kind": "term", "terms": ["验收标准"]},
                    ],
                    "expected_full_ids": [
                        "contracts/formal_procurement_2025.docx",
                        "contracts/supplier_eval_east_south.docx",
                        "contracts/procurement_draft.md",
                        "contracts/procurement_template.md",
                        "office/q3_procurement_ledger.xlsx",
                    ],
                    "forbidden_ids": [],
                    "evidence": [{"file": "contracts/formal_procurement_2025.docx", "kind": "term", "terms": ["验收标准"], "quote": "验收标准"}],
                    "ranking_pairs": [],
                },
                {
                    "action": "query",
                    "text": "排除草稿，排除模板",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["采购合同"]},
                        {"kind": "term", "terms": ["验收标准"]},
                        {"kind": "exclude", "terms": ["草稿"]},
                        {"kind": "exclude", "terms": ["模板"]},
                    ],
                    "expected_full_ids": [
                        "contracts/formal_procurement_2025.docx",
                        "contracts/supplier_eval_east_south.docx",
                        "office/q3_procurement_ledger.xlsx",
                    ],
                    "forbidden_ids": ["contracts/procurement_draft.md", "contracts/procurement_template.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
                {
                    "action": "remove",
                    "remove_kind": "exclude",
                    "remove_term": "模板",
                    "expected_conditions": [
                        {"kind": "term", "terms": ["采购合同"]},
                        {"kind": "term", "terms": ["验收标准"]},
                        {"kind": "exclude", "terms": ["草稿"]},
                    ],
                    "expected_full_ids": [
                        "contracts/formal_procurement_2025.docx",
                        "contracts/supplier_eval_east_south.docx",
                        "contracts/procurement_template.md",
                        "office/q3_procurement_ledger.xlsx",
                    ],
                    "forbidden_ids": ["contracts/procurement_draft.md"],
                    "evidence": [],
                    "ranking_pairs": [],
                },
            ],
        },

        # ======================== 6. no_full_match (3 dev + 2 holdout) ========================
        {
            "id": "C26_split_two_files_no_full",
            "split": "dev",
            "category": "no_full_match",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找同时研究人工智能和氢能冶炼的文件",
                "expected_conditions": [
                    {"kind": "term", "terms": ["人工智能"]},
                    {"kind": "term", "terms": ["氢能冶炼"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": ["papers/ai_split_only.md", "papers/hydrogen_split_only.md"],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C27_ref_and_negated_method_no_full",
            "split": "dev",
            "category": "no_full_match",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找2024年以后发表，使用合成控制法的数字经济文件",
                "expected_conditions": [
                    {"kind": "year", "start": 2025, "end": None},
                    {"kind": "term", "terms": ["数字经济"]},
                    {"kind": "method", "terms": ["合成控制法"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": ["papers/synth_ref_only_2025.md", "papers/synth_negated_2025.md"],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C28_year_mismatch_no_full",
            "split": "dev",
            "category": "no_full_match",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找2025年发表的数字经济和稳健性检验论文",
                "expected_conditions": [
                    {"kind": "year", "start": 2025, "end": 2025},
                    {"kind": "paper"},
                    {"kind": "term", "terms": ["数字经济"]},
                    {"kind": "term", "terms": ["稳健性检验"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": ["papers/digital_economy_2024.pdf"],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C29_absent_method_combo_no_full",
            "split": "holdout",
            "category": "no_full_match",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找使用量子退火算法的采购合同",
                "expected_conditions": [
                    {"kind": "method", "terms": ["量子退火算法"]},
                    {"kind": "term", "terms": ["采购合同"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": ["contracts/formal_procurement_2025.docx"],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
        {
            "id": "C30_absent_blockchain_audit_no_full",
            "split": "holdout",
            "category": "no_full_match",
            "pool_scale": "base",
            "turns": [{
                "action": "query",
                "text": "找采用随机森林并且包含区块链审计的财务报告",
                "expected_conditions": [
                    {"kind": "method", "terms": ["随机森林"]},
                    {"kind": "term", "terms": ["区块链审计"]},
                    {"kind": "term", "terms": ["财务报告"]},
                ],
                "expected_full_ids": [],
                "forbidden_ids": [],
                "evidence": [],
                "ranking_pairs": [],
            }],
        },
    ]
    return cases


def main() -> None:
    build_corpus()
    cases = build_cases()
    cases_path = BASE / "cases.json"
    cases_path.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 校验所有标注文件 ID 均真实存在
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

    readme = """# Smart Search 评测集 `smart_search_v0_1`

本目录为可完全脱离个人资料库复现的智能检索评测集（用于对比 `rules`、`mock` 与 `live` 外部模型净收益）：

- 生成器：`python core/benchmarks/datasets/smart_search_v0_1/build_corpus.py`
- 语料规模：28 份真实多格式文件（`.pdf`、`.docx`、`.xlsx`、`.html`、`.md`），覆盖多页论文、多工作表台账、草稿/模板干扰项、参考文献仅提及、明确未采用及半条件拆分反例；`C03_large_pool_180plus` 运行时在隔离临时副本中额外生成 180 份干扰文件以触发 `_pool` 候选截断逻辑（>160 份）。
- 案例数量：**30 个案例**（6 类 × 5 题），固定划分为 **18 个开发案例（`dev`）** 与 **12 个留出案例（`holdout`）**：
  1. `cross_and_multipage`：跨页与多条件合并（含 >160 候选池）
  2. `negation_and_or`：否定作用范围、备选组、排除方法与格式
  3. `preference`：多偏好排序与硬条件边界
  4. `colloquial_and_bilingual`：自然口语、长因果问法、引号与中英文
  5. `followup_and_resume`：多轮追加、移除与重开（验证 0 额外模型调用）
  6. `no_full_match`：无完全匹配反例（验证零误报率）
"""
    (BASE / "README.md").write_text(readme, encoding="utf-8")
    print(f"Generated {len(list(CORPUS.rglob('*.*')))} corpus files and {len(cases)} cases in {BASE}")


if __name__ == "__main__":
    main()
