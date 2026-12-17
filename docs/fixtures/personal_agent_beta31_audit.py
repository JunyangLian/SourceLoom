"""离线对照回归。根目录运行 python -B docs/fixtures/personal_agent_beta31_audit.py。

只调生产的纯文本判定函数。输入模拟已核验原文，不连接数据库、模型或剪贴板。
退出 0 表示这些断言通过，1 表示存在行为差异。不能将本组定向案例外推为产品准确率。
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core"))

from shiyuan.personal_agent.compare import analyze_excerpts
from shiyuan.personal_agent.models import TextSpanInput

# 编号、说明、核对事项、左、右、可接受状态（空格分隔）
CASES = [
    ("D01", "指标错配", "连续运行时间",
     "2025 年设备 A 连续运行至少 96 小时。",
     "2025 年设备 A 响应时间最多 2 小时。",
     "scope_different insufficient_data"),
    ("D02", "同值异指标", "准确率",
     "2025 年系统 A 准确率为 95%。",
     "2025 年系统 A 合格率为 95%。",
     "scope_different insufficient_data"),
    ("D03", "无关主题", "验收时长",
     "2025 年设备 A 项目预算 80 万元。",
     "2025 年设备 A 项目预算 90 万元。",
     "insufficient_data needs_selection"),
    ("D04", "负数等值", "增长率",
     "2025 年产品 A 增长率为 -5%。",
     "2025 年产品 A 增长率为 5%。",
     "numeric_different possible_conflict insufficient_data"),
    ("D05", "负温度", "温度",
     "2025 年设备 A 温度为 -20 ℃。",
     "2025 年设备 A 温度为 20 ℃。",
     "numeric_different possible_conflict insufficient_data"),
    ("D06", "非版本替代", "连续运行",
     "2025 年设备 A 连续运行至少 72 小时。",
     "2025 年设备 A 连续运行至少 96 小时，现场需准备替代方案。",
     "numeric_different"),
    ("D07", "否定替代", "连续运行",
     "2025 年设备 A 连续运行至少 72 小时。",
     "本说明不取代旧版。2025 年设备 A 连续运行至少 96 小时。",
     "numeric_different"),
    ("D08", "单侧生效", "连续运行",
     "2025 年设备 A 连续运行至少 72 小时。",
     "自 2025 年 6 月起生效，设备 B 连续运行至少 96 小时。",
     "scope_different"),
    ("D09", "合同编号", "连续运行",
     "合同编号 2025，设备 A 连续运行至少 72 小时。",
     "设备 A 连续运行至少 96 小时。",
     "numeric_different"),
    ("D10", "小数", "连续运行",
     "2025 年设备 A 连续运行至少 1.5 小时。",
     "2025 年设备 A 连续运行至少 90 分钟。",
     "numeric_consistent"),
    ("D11", "多期数值", "连续运行",
     "2024 年设备 A 连续运行 48 小时；2025 年设备 A 连续运行 72 小时。",
     "2025 年设备 A 连续运行 72 小时。",
     "needs_selection"),
    ("D12", "同年不同验收", "连续运行",
     "2025 年初验，设备 A 连续运行至少 96 小时。",
     "2025 年终验，设备 A 连续运行最多 72 小时。",
     "scope_different insufficient_data"),
    ("D13", "区间上界", "连续运行",
     "2025 年设备 A 连续运行 72 至 96 小时。",
     "2025 年设备 A 连续运行至少 96 小时。",
     "numeric_different"),
    ("D14", "已被否定", "连续运行",
     "2025 年设备 A 不必连续运行 96 小时。",
     "2025 年设备 A 连续运行最多 72 小时。",
     "insufficient_data"),
    ("D15", "统计口径", "响应时间",
     "2025 年设备 A 平均响应时间 96 分钟。",
     "2025 年设备 A 响应时间 72 分钟。",
     "insufficient_data scope_different"),
    ("D16", "未知单位", "存储容量",
     "2025 年设备 A 存储容量为 1 TB。",
     "2025 年设备 A 存储容量为 1 GB。",
     "insufficient_data scope_different numeric_different possible_conflict"),
    ("D17", "可兼容", "连续运行",
     "2025 年设备 A 连续运行至少 72 小时。",
     "2025 年设备 A 连续运行至少 96 小时。",
     "numeric_different"),
    ("D18", "真冲突", "连续运行",
     "2025 年设备 A 连续运行至少 96 小时。",
     "2025 年设备 A 连续运行最多 72 小时。",
     "possible_conflict"),
    ("D19", "多期手选", "连续运行",
     "2024 年设备 A 连续运行 48 小时；2025 年设备 A 连续运行 72 小时。",
     "2025 年设备 A 连续运行 72 小时。",
     "numeric_consistent"),
    ("D20", "正式替代", "连续运行",
     "旧版设备 A 连续运行至少 72 小时。",
     "新版自 2025 年 6 月起生效并取代旧版，设备 A 连续运行至少 96 小时。",
     "version_evolution"),
    ("D21", "对象不同", "连续运行",
     "2025 年设备 A 连续运行至少 96 小时。",
     "2025 年设备 B 连续运行最多 72 小时。",
     "scope_different"),
    ("D22", "明示免除", "连续运行",
     "设备 A 并未规定连续运行 72 小时。",
     "设备 A 连续运行至少 96 小时。",
     "insufficient_data"),
    ("D23", "等值边界", "连续运行",
     "2025 年设备 A 连续运行至少 72 小时。",
     "2025 年设备 A 连续运行最多 72 小时。",
     "numeric_different"),
    ("D24", "严格边界", "连续运行",
     "2025 年设备 A 连续运行严格大于 72 小时。",
     "2025 年设备 A 连续运行最多 72 小时。",
     "possible_conflict"),
]


def verified(text, side):
    ref = dict(source_id="mock-source", location_id="loc-" + side, asset_id="asset-" + side,
               version_id="ver-" + side, chunk_id="chunk-" + side, start=0, end=len(text),
               normalization="ws-v1", quote_hash=hashlib.sha256(text.encode("utf-8")).hexdigest())
    return dict(ref=ref, source_id=ref["source_id"], name=side + ".md", current_name=side + ".md",
                ext="md", path=None, state="current", reason=None, saved_version_id=ref["version_id"],
                current_version_id=ref["version_id"], page=1, sheet=None, snippet=text)


def check(case):
    cid, label, focus, left, right, acceptable = case
    a, b = verified(left, "left"), verified(right, "right")
    result = analyze_excerpts(a, b, focus=focus)
    if cid == "D19":
        assert result["assessment"]["status"] == "needs_selection", "first ask which period to compare"
        options = [c for c in result["left"]["candidates"] if "72" in c["quote"]]
        assert len(options) == 1, "expected one selectable 72-hour candidate"
        chosen = options[0]
        result = analyze_excerpts(a, b, focus=focus, left_span=TextSpanInput(
            start=chosen["start"], end=chosen["end"]))
    status = result["assessment"]["status"]
    for key, original in (("left", left), ("right", right)):
        side = result[key]
        assert side["snippet"] == original, key + " source text changed"
        fields = [side.get(n) for n in ("entity", "metric", "time_scope", "sample_scope",
                                        "version_relation", "selected_span")]
        for span in fields + list((side.get("qualifiers") or {}).values()) + side["candidates"]:
            if span is not None:
                assert 0 <= span["start"] < span["end"] <= len(original)
                assert original[span["start"]:span["end"]] == span["quote"], key + " evidence drift"
    assert status in acceptable.split(), f"got {status}, expected {acceptable}"
    if cid in ("D04", "D05") and status != "insufficient_data":
        span = result["left"]["selected_span"]
        assert "-" in span["quote"], "lost negative sign"
    if cid == "D16" and status in ("numeric_different", "possible_conflict"):
        assert result["left"]["unit"] and result["right"]["unit"], "both storage units required"
    if cid == "D19":
        assert "2025" in result["left"]["time_scope"]["quote"], "wrong period for selected number"
    return status


def main():
    failed = []
    for case in CASES:
        cid, label = case[:2]
        try:
            print("PASS", cid, label, check(case))
        except Exception as exc:
            failed.append(cid)
            print("FAIL", cid, label, type(exc).__name__, str(exc))
    print(f"Passed {len(CASES) - len(failed)}/{len(CASES)}. Failed: {', '.join(failed) or 'none'}")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
