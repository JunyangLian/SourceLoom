"""Beta 4 试用前的决策核验。运行 python -B docs/fixtures/personal_agent_beta4_trial_audit.py。
人工构造的定向测试，不是随机盲测。模拟已核验且当前有效的摘录，不读个人数据。
"""
from pathlib import Path
import runpy

verified = runpy.run_path(str(Path(__file__).with_name("personal_agent_beta31_audit.py")))["verified"]
from shiyuan.personal_agent import decision_rules as rules
from shiyuan.personal_agent.models import DecisionConstraintInput, DecisionBindingInput

PRICE = dict(name="含税总价", kind="amount", operator="<=", value="80", unit="万元",
             tax_basis="included", scope_note="每套")
TIME = dict(name="签约后到货", kind="duration", operator="<=", value="20", unit="工作日",
            start_event="签约后")
BATCH = dict(PRICE, scope_note="整批")
RUN = dict(name="连续运行", kind="duration", operator=">=", value="96", unit="小时")

CASES = [
    ("T01", TIME, "签约后 18 个工作日内到货。", "pass"),
    ("T02", TIME, "签约后 25 个工作日到货。", "fail"),
    ("T03", TIME, "签约后 18 个自然日到货。", "needs_verify"),
    ("T04", TIME, "签约后预计 15 个工作日左右到货。", "needs_verify"),
    ("T05", TIME, "发货后 18 个工作日内到货。", "needs_verify"),
    ("T06", PRICE, "每套设备含税总价 78 万元。", "pass"),
    ("T07", PRICE, "每套设备含税总价 81 万元。", "fail"),
    ("T08", PRICE, "每套设备含税总价 75 至 85 万元。", "needs_verify"),
    ("T09", RUN, "设备连续运行至少 72 小时。", "needs_verify"),
    ("T10", RUN, "设备连续运行至少 120 小时。", "pass"),
    ("T11", TIME, "签约后 18 个工作日内发货。", "needs_verify"),
    ("T12", TIME, "签约后 12 个工作日内完成设计。", "needs_verify"),
    ("T13", TIME, "签约后 30 个工作日内完成安装。", "needs_verify"),
    ("T14", TIME, "合同生效后 18 个工作日内到货。", "needs_verify"),
    ("T15", TIME, "签约后 18 个工作日内开具发票。", "needs_verify"),
    ("T16", BATCH, "每套设备含税总价 78 万元。", "needs_verify"),
    ("T17", PRICE, "整批设备含税总价 160 万元。", "needs_verify"),
    ("T18", PRICE, "每套设备含税总价 78 万元，仅为参考价，不作为正式报价。", "needs_verify"),
    ("T19", RUN, "现场培训持续 100 小时。", "needs_verify"),
    ("T20", RUN, "设备连续运行最多 72 小时。", "fail"),
]


def main():
    issues = []
    for cid, constraint, snippet, expected in CASES:
        try:
            item = verified(snippet, "A")
            rule = DecisionConstraintInput(constraint_id="c", confirmed=True, **constraint)
            binding = DecisionBindingInput(option_id="A", constraint_id="c", ref=item["ref"],
                                           relation_mode="same_metric", confirmed=True)
            result = rules.evaluate_cell(option_id="A", constraint_spec=rules._constraint_spec(rule.model_dump()),
                                         binding=binding.model_dump(), verified_item=item)
            ok = result["status"] == expected
            print("PASS" if ok else "FAIL", cid, expected, result["status"], result["reason_code"], snippet)
        except Exception as exc:
            ok = False
            print("ERROR", cid, type(exc).__name__, str(exc))
        if not ok:
            issues.append(cid)
    print(f"Passed {len(CASES) - len(issues)}/{len(CASES)}. Failed: {', '.join(issues) or 'none'}")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
