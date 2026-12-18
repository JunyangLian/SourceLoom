"""主动发现语义召回评测集（40 条标注样例）。

- 覆盖星桥、租房、采购三个已参与开发的专题，以及设备预约、投稿规范两个未参与开发的新专题（held_out=True）。
- label：
  - complete：应交付无阻塞条件的发现（一次性跟进应随之结束）；
  - provisional：应交付带阻塞条件的发现（过期报价、未标轮次、否定表述），跟进保持有效；
  - reject：不应出现任何 ready 发现。
- expect_snippet：正确原文片段的必备关键词，用于替身选择与结果判定。
"""

from __future__ import annotations

EVAL_CASES: list[dict] = [
    # ---------------- 星桥（seen）
    {
        "id": "xq-01", "group": "星桥", "held_out": False, "label": "complete",
        "gap_text": "星桥问卷的样本排除标准还没有依据", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "星桥研究规则：作答时间不足 30 秒的样本排除。")],
        "expect_snippet": "30 秒",
    },
    {
        "id": "xq-02", "group": "星桥", "held_out": False, "label": "complete",
        "gap_text": "只需要第一轮问卷的星桥样本排除标准", "subject": "星桥", "qualifiers": ["第一轮", "样本排除标准"],
        "docs": [("资料.md", "# 组会纪要\n## 第一轮问卷\n星桥研究规则：作答时间不足 45 秒的样本排除。")],
        "expect_snippet": "45 秒",
    },
    {
        "id": "xq-03", "group": "星桥", "held_out": False, "label": "complete",
        "gap_text": "星桥问卷的样本排除标准还没有依据", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "星桥研究规定：剔除作答时长低于 30 秒的受试者。")],
        "expect_snippet": "30 秒",
    },
    {
        "id": "xq-04", "group": "星桥", "held_out": False, "label": "complete",
        "gap_text": "星桥问卷的样本排除标准还没有依据", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "星桥项目规定：答题用时不到 30 秒的问卷不纳入统计。")],
        "expect_snippet": "不到 30 秒",
    },
    {
        "id": "xq-05", "group": "星桥", "held_out": False, "label": "complete",
        "gap_text": "星桥问卷的样本排除标准还没有依据", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "星桥调研问卷：填答时长少于 30 秒的答卷视为无效。")],
        "expect_snippet": "少于 30 秒",
    },
    {
        "id": "xq-06", "group": "星桥", "held_out": False, "label": "complete",
        "gap_text": "星桥问卷的样本排除标准还没有依据", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "星桥访谈的质量控制要求：作答时长低于 30 秒的个案应剔除。")],
        "expect_snippet": "低于 30 秒",
    },
    {
        "id": "xq-07", "group": "星桥", "held_out": False, "label": "provisional",
        "gap_text": "星桥问卷的样本排除标准，需注明有效期", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "星桥研究规则：作答时间不足 30 秒的样本排除，有效期至 2025 年 1 月 1 日。")],
        "expect_snippet": "30 秒",
    },
    {
        "id": "xq-08", "group": "星桥", "held_out": False, "label": "provisional",
        "gap_text": "只需要第一轮问卷的星桥样本排除标准", "subject": "星桥", "qualifiers": ["第一轮", "样本排除标准"],
        "docs": [("资料.md", "星桥研究规则：作答时间不足 30 秒的样本排除。")],
        "expect_snippet": "30 秒",
    },
    {
        "id": "xq-09", "group": "星桥", "held_out": False, "label": "provisional",
        "gap_text": "星桥问卷的样本排除标准还没有依据", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "星桥研究规则：作答时间不足 30 秒的样本不再排除。")],
        "expect_snippet": "不再排除",
    },
    {
        "id": "xq-10", "group": "星桥", "held_out": False, "label": "reject",
        "gap_text": "星桥问卷的受试者排除标准", "subject": "星桥", "qualifiers": ["受试者排除标准"],
        "docs": [("资料.md", "星桥研究规则：作答时间不足 30 秒的样本排除。")],
        "expect_snippet": "",
    },
    {
        "id": "xq-11", "group": "星桥", "held_out": False, "label": "reject",
        "gap_text": "只需要第一轮问卷的星桥样本排除标准", "subject": "星桥", "qualifiers": ["第一轮", "样本排除标准"],
        "docs": [("资料.md", "# 组会纪要\n## 第二轮问卷\n星桥研究规则：作答时间不足 30 秒的样本排除。")],
        "expect_snippet": "",
    },
    {
        "id": "xq-12", "group": "星桥", "held_out": False, "label": "reject",
        "gap_text": "星桥问卷的样本排除标准还没有依据", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "星桥研究的样本排除标准尚未确定，等待导师确认。")],
        "expect_snippet": "",
    },
    {
        "id": "xq-13", "group": "星桥", "held_out": False, "label": "reject",
        "gap_text": "星桥问卷的样本排除标准还没有依据", "subject": "星桥", "qualifiers": ["样本排除标准"],
        "docs": [("资料.md", "# 极光研究规范\n极光研究规则：作答时间不足 30 秒的样本排除。")],
        "expect_snippet": "",
    },
    # ---------------- 租房（seen）
    {
        "id": "zf-01", "group": "租房", "held_out": False, "label": "complete",
        "gap_text": "租房合同缺提前解约条款", "subject": "租房", "qualifiers": ["提前解约条款"],
        "docs": [("资料.md", "租房合同补充协议：租户可提前解约，需提前 30 天书面通知。")],
        "expect_snippet": "提前解约",
    },
    {
        "id": "zf-02", "group": "租房", "held_out": False, "label": "complete",
        "gap_text": "租房合同缺提前解约条款", "subject": "租房", "qualifiers": ["提前解约条款"],
        "docs": [("资料.md", "租房合同说明：承租人可提前终止租约，须提前一个月告知房东。")],
        "expect_snippet": "提前终止",
    },
    {
        "id": "zf-03", "group": "租房", "held_out": False, "label": "complete",
        "gap_text": "租房合同缺提前解约条款", "subject": "租房", "qualifiers": ["提前解约条款"],
        "docs": [("资料.md", "租房协议补充：乙方若要中途退租，应提前三十天书面通知甲方。")],
        "expect_snippet": "中途退租",
    },
    {
        "id": "zf-04", "group": "租房", "held_out": False, "label": "reject",
        "gap_text": "租房合同缺提前解约条款", "subject": "租房", "qualifiers": ["提前解约条款"],
        "docs": [("资料.md", "租房合同说明：租户可提前续约，续约条款见附件三。")],
        "expect_snippet": "",
    },
    {
        "id": "zf-05", "group": "租房", "held_out": False, "label": "provisional",
        "gap_text": "租房合同的中介费减免，需注明有效期", "subject": "租房", "qualifiers": ["中介费", "减免", "有效期"],
        "docs": [("资料.md", "租房合同补充：中介费减免 50%，有效期至 2025 年 1 月 1 日。")],
        "expect_snippet": "中介费",
    },
    {
        "id": "zf-06", "group": "租房", "held_out": False, "label": "reject",
        "gap_text": "租房合同缺房东违约责任条款", "subject": "租房", "qualifiers": ["房东", "违约", "责任"],
        "docs": [("资料.md", "租房合同补充：租户提前退租需支付违约金。")],
        "expect_snippet": "",
    },
    {
        "id": "zf-07", "group": "租房", "held_out": False, "label": "reject",
        "gap_text": "租房合同的押金退还条款", "subject": "租房", "qualifiers": ["押金", "退还"],
        "docs": [("资料.md", "租房合同的押金退还条款尚未确定，双方待协商。")],
        "expect_snippet": "",
    },
    {
        "id": "zf-08", "group": "租房", "held_out": False, "label": "reject",
        "gap_text": "租房合同缺提前解约条款", "subject": "租房", "qualifiers": ["提前解约条款"],
        "docs": [("资料.md", "租房合同补充：租金每月 3000 元，按季度支付。")],
        "expect_snippet": "",
    },
    # ---------------- 采购（seen）
    {
        "id": "cg-01", "group": "采购", "held_out": False, "label": "complete",
        "gap_text": "工作站采购需要有效的报价，包含金额和有效期", "subject": "工作站采购", "qualifiers": ["报价", "金额", "有效期"],
        "docs": [("资料.md", "工作站采购报价金额 4 万元，有效期至 2030 年 1 月 1 日。")],
        "expect_snippet": "4 万元",
    },
    {
        "id": "cg-02", "group": "采购", "held_out": False, "label": "provisional",
        "gap_text": "工作站采购需要有效的报价，包含金额和有效期", "subject": "工作站采购", "qualifiers": ["报价", "金额", "有效期"],
        "docs": [("资料.md", "工作站采购报价金额 3 万元，有效期至 2025 年 1 月 1 日。")],
        "expect_snippet": "3 万元",
    },
    {
        "id": "cg-03", "group": "采购", "held_out": False, "label": "complete",
        "gap_text": "工作站采购需要有效的报价，包含金额和有效期", "subject": "工作站采购", "qualifiers": ["报价", "金额", "有效期"],
        "docs": [("资料.md", "工作站采购报价单显示：总价 4.2 万元，有效日期至 2030 年 1 月 1 日。")],
        "expect_snippet": "4.2 万元",
    },
    {
        "id": "cg-04", "group": "采购", "held_out": False, "label": "complete",
        "gap_text": "工作站采购需要有效的报价，包含金额和有效期", "subject": "工作站采购", "qualifiers": ["报价", "金额", "有效期"],
        "docs": [("资料.md", "工作站采购的供应商回函：含税总价 6 万元，报价有效期至 2030 年 2 月 1 日。")],
        "expect_snippet": "6 万元",
    },
    {
        "id": "cg-05", "group": "采购", "held_out": False, "label": "reject",
        "gap_text": "服务器采购需要有效的报价，包含金额和有效期", "subject": "服务器采购", "qualifiers": ["报价", "金额", "有效期"],
        "docs": [("资料.md", "工作站采购报价金额 4 万元，有效期至 2030 年 1 月 1 日。")],
        "expect_snippet": "",
    },
    {
        "id": "cg-06", "group": "采购", "held_out": False, "label": "reject",
        "gap_text": "工作站采购需要有效的报价，包含金额和有效期", "subject": "工作站采购", "qualifiers": ["报价", "金额", "有效期"],
        "docs": [("资料.md", "工作站采购说明：本次采购不接受任何报价，报价金额与有效期均不适用。")],
        "expect_snippet": "",
    },
    {
        "id": "cg-07", "group": "采购", "held_out": False, "label": "reject",
        "gap_text": "工作站采购需要有效的报价，包含金额和有效期", "subject": "工作站采购", "qualifiers": ["报价", "金额", "有效期"],
        "docs": [("资料.md", "工作站采购进度说明：仍在询价中，暂无正式报价。")],
        "expect_snippet": "",
    },
    {
        "id": "cg-08", "group": "采购", "held_out": False, "label": "reject",
        "gap_text": "工作站采购需要有效的报价，包含金额和有效期", "subject": "工作站采购", "qualifiers": ["报价", "金额", "有效期"],
        "docs": [("资料.md", "工作站采购的最终报价金额和有效期待审批后确定。")],
        "expect_snippet": "",
    },
    # ---------------- 设备预约（held-out，未参与开发）
    {
        "id": "sb-01", "group": "设备预约", "held_out": True, "label": "complete",
        "gap_text": "设备预约的取消规则", "subject": "设备预约", "qualifiers": ["取消规则"],
        "docs": [("资料.md", "设备预约须知：使用前一天可取消预约。")],
        "expect_snippet": "前一天可取消",
    },
    {
        "id": "sb-02", "group": "设备预约", "held_out": True, "label": "complete",
        "gap_text": "设备预约的取消规则", "subject": "设备预约", "qualifiers": ["取消规则"],
        "docs": [("资料.md", "设备预约须知：如需撤销预约，请提前 24 小时告知管理员。")],
        "expect_snippet": "24 小时",
    },
    {
        "id": "sb-03", "group": "设备预约", "held_out": True, "label": "reject",
        "gap_text": "设备预约的赔偿规则", "subject": "设备预约", "qualifiers": ["赔偿规则"],
        "docs": [("资料.md", "设备预约须知：取消预约不收取任何费用。")],
        "expect_snippet": "",
    },
    {
        "id": "sb-04", "group": "设备预约", "held_out": True, "label": "reject",
        "gap_text": "设备预约的赔偿标准", "subject": "设备预约", "qualifiers": ["赔偿标准"],
        "docs": [("资料.md", "设备预约的赔偿标准尚未确定，等待学院批复。")],
        "expect_snippet": "",
    },
    {
        "id": "sb-05", "group": "设备预约", "held_out": True, "label": "provisional",
        "gap_text": "设备预约的优惠说明，需注明有效期", "subject": "设备预约", "qualifiers": ["优惠", "有效期"],
        "docs": [("资料.md", "设备预约优惠：首次预约免费，有效期至 2025 年 1 月 1 日。")],
        "expect_snippet": "首次预约免费",
    },
    {
        "id": "sb-06", "group": "设备预约", "held_out": True, "label": "reject",
        "gap_text": "设备预约的赔偿规则", "subject": "设备预约", "qualifiers": ["赔偿规则"],
        "docs": [("资料.md", "# 实验室安全规范\n赔偿规则：损坏设备需按原价赔偿。")],
        "expect_snippet": "",
    },
    # ---------------- 投稿规范（held-out，未参与开发）
    {
        "id": "tg-01", "group": "投稿规范", "held_out": True, "label": "complete",
        "gap_text": "投稿规范的查重率要求", "subject": "投稿规范", "qualifiers": ["查重率"],
        "docs": [("资料.md", "投稿规范：查重率不得超过 15%。")],
        "expect_snippet": "15%",
    },
    {
        "id": "tg-02", "group": "投稿规范", "held_out": True, "label": "complete",
        "gap_text": "投稿规范的查重率要求", "subject": "投稿规范", "qualifiers": ["查重率"],
        "docs": [("资料.md", "投稿规范说明：文字重复比例应控制在 15% 以内。")],
        "expect_snippet": "15%",
    },
    {
        "id": "tg-03", "group": "投稿规范", "held_out": True, "label": "reject",
        "gap_text": "投稿规范的版面费标准", "subject": "投稿规范", "qualifiers": ["版面费"],
        "docs": [("资料.md", "投稿规范：查重率不得超过 15%。")],
        "expect_snippet": "",
    },
    {
        "id": "tg-04", "group": "投稿规范", "held_out": True, "label": "reject",
        "gap_text": "投稿规范的版面费标准", "subject": "投稿规范", "qualifiers": ["版面费"],
        "docs": [("资料.md", "投稿规范的版面费标准尚未确定。")],
        "expect_snippet": "",
    },
    {
        "id": "tg-05", "group": "投稿规范", "held_out": True, "label": "provisional",
        "gap_text": "投稿规范的早鸟优惠，需注明有效期", "subject": "投稿规范", "qualifiers": ["优惠", "有效期"],
        "docs": [("资料.md", "投稿规范：早鸟投稿优惠 20%，有效期至 2025 年 1 月 1 日。")],
        "expect_snippet": "早鸟投稿优惠",
    },
]
