"""决策前语义边界测试。项目根目录运行 python -B docs/fixtures/personal_agent_decision_readiness.py。
定向构造，非盲测。复用原离线审计的输入适配器，直接调用当前生产分析函数。
前 10 项要求区分细粒度口径或明确拒绝自动比较，后 10 项防止一律拒判。"""
from pathlib import Path
import runpy

base = runpy.run_path(str(Path(__file__).with_name("personal_agent_beta31_audit.py")))
analyze = base["analyze_excerpts"]
verified = base["verified"]
DIFFERENT = ("scope_different", "insufficient_data")
CASES = [
    ("Q01", "错误率定义", "误报率",
     "2025 年系统 A 误报率不得高于 2%。", "2025 年系统 A 漏报率不得低于 5%。", DIFFERENT),
    ("Q02", "不同分母", "准确率",
     "2025 年系统 A 准确率为 95%。", "2025 年系统 A 精确率为 95%。", DIFFERENT),
    ("Q03", "同比和环比", "增长率",
     "2025 年产品 A 同比增长率为 8%。", "2025 年产品 A 环比增长率为 8%。", DIFFERENT),
    ("Q04", "不同利润口径", "利润",
     "2025 年产品 A 净利润为 300 万元。", "2025 年产品 A 毛利润为 300 万元。", DIFFERENT),
    ("Q05", "不同容量口径", "存储容量",
     "2025 年设备 A 剩余存储容量为 1 TB。", "2025 年设备 A 存储容量为 1 TB。", DIFFERENT),
    ("Q06", "内存和磁盘", "容量",
     "2025 年设备 A 内存容量为 128 GB。", "2025 年设备 A 磁盘容量为 128 GB。", DIFFERENT),
    ("Q07", "不同温度", "温度",
     "2025 年设备 A 工作温度不得低于 25 ℃。", "2025 年设备 A 存储温度不得超过 10 ℃。", DIFFERENT),
    ("Q08", "预算与报价", "预算",
     "2025 年项目 A 采购预算为 80 万元。", "2025 年项目 A 报价为 80 万元。", DIFFERENT),
    ("Q09", "交货与联调", "交付周期",
     "2025 年设备 A 交货周期最多 7 工作日。", "2025 年设备 A 联调周期至少 10 工作日。", DIFFERENT),
    ("Q10", "出厂与现场", "连续运行",
     "2025 年设备 A 出厂验收阶段连续运行至少 96 小时。", "2025 年设备 A 现场验收阶段连续运行最多 72 小时。", DIFFERENT),
    ("Q11", "同口径误报率", "误报率",
     "2025 年系统 A 误报率不得高于 2%。", "2025 年系统 A 误报率不得低于 5%。", ("possible_conflict",)),
    ("Q12", "同口径精确率", "精确率",
     "2025 年系统 A 精确率为 95%。", "2025 年系统 A 精确率为 95%。", ("numeric_consistent",)),
    ("Q13", "同口径同比", "增长率",
     "2025 年产品 A 同比增长率为 8%。", "2025 年产品 A 同比增长率为 8%。", ("numeric_consistent",)),
    ("Q14", "同口径净利润", "净利润",
     "2025 年产品 A 净利润为 300 万元。", "2025 年产品 A 净利润为 3000000 元。", ("numeric_consistent",)),
    ("Q15", "同口径内存", "内存容量",
     "2025 年设备 A 内存容量为 1024 MiB。", "2025 年设备 A 内存容量为 1 GiB。", ("numeric_consistent",)),
    ("Q16", "同口径温度", "工作温度",
     "2025 年设备 A 工作温度不得低于 25 ℃。", "2025 年设备 A 工作温度不得超过 10 ℃。", ("possible_conflict",)),
    ("Q17", "同口径采购预算", "采购预算",
     "2025 年项目 A 采购预算为 80 万元。", "2025 年项目 A 采购预算为 800000 元。", ("numeric_consistent",)),
    ("Q18", "同口径交货", "交货周期",
     "2025 年设备 A 交货周期最多 7 工作日。", "2025 年设备 A 交货周期至少 10 工作日。", ("possible_conflict",)),
    ("Q19", "兼容的两个下限", "连续运行",
     "2025 年设备 A 连续运行至少 72 小时。", "2025 年设备 A 连续运行至少 96 小时。", ("numeric_different",)),
    ("Q20", "同一指标换算", "连续运行时间",
     "2025 年设备 A 连续运行 72 小时。", "2025 年设备 A 连续运行时间为 4320 分钟。", ("numeric_consistent",)),
]


def run(left, right, focus):
    out = analyze(verified(left, "left"), verified(right, "right"), focus=focus)
    for key, raw in (("left", left), ("right", right)):
        side = out[key]
        for field in ("metric", "selected_span", "time_scope", "entity"):
            span = side.get(field)
            if span and raw[span["start"]:span["end"]] != span["quote"]:
                raise ValueError(f"bad citation {key}.{field}")
    a = out["assessment"]
    return a["status"], a.get("reason_code")


def main():
    issues = []
    for cid, name, focus, left, right, expected in CASES:
        try:
            first, why = run(left, right, focus)
            swapped, _ = run(right, left, focus)
            ok = first in expected and first == swapped
            print("PASS" if ok else "FAIL", cid, name, first, swapped, why)
        except Exception as exc:
            ok = False
            print("ERROR", cid, name, type(exc).__name__, str(exc))
        if not ok:
            issues.append(cid)
    print(f"Passed {len(CASES) - len(issues)}/{len(CASES)}. Failed: {', '.join(issues) or 'none'}")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
