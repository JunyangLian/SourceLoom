"""独立撰写 claim 集（预注册）上的证据核验评测。

与 `embedded_models_eval.SEMANTIC_PAIRS` 的区别：

- 本文件的文档与陈述在看到任何模型结果之前一次性写完；
- 冻结方式：提交本文件 + 报告中的 SHA256；评测只跑一次，不根据结果改题；
- 陈述由 AI 撰写，不是人工 Gold；因此只用于“是否值得微调”的决策，
  不能对外宣称人工质量。

评测对象：逐字规则、mDeBERTa ONNX fp32、两者组合。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import embedded_models_eval as base  # noqa: E402

DOCS = {
    "rice": (
        "2022 年在三个试验点开展水稻品种比较试验。"
        "A 品种平均亩产 620 公斤，B 品种平均亩产 580 公斤。"
        "施氮量为每亩 12 公斤。试验期间降雨量 480 毫米。"
        "A 品种在三个试验点均未发生倒伏。"
    ),
    "pump": (
        "3 号泵于 2024 年 5 月完成大修，累计运行 1,200 小时。"
        "大修更换了轴承和密封件。"
        "大修后振动值由 4.2 mm/s 降至 2.1 mm/s。"
        "下次计划检修时间为 2025 年 5 月。"
    ),
    "trial": (
        "该随机对照试验纳入 240 例受试者，其中试验组 120 例、对照组 120 例。"
        "主要终点为 12 周时的缓解率。"
        "试验组缓解率为 68%，对照组为 52%。"
        "试验期间未报告严重不良事件。"
    ),
    "project": (
        "项目于 2023 年 3 月启动，合同金额 480 万元。"
        "截至 2024 年 12 月，累计支出 300 万元，完成进度 75%。"
        "剩余预算计划用于设备采购。项目未发生超支。"
    ),
}

# (doc, claim, supported, category)
PAIRS = [
    ("rice", "A 品种平均亩产 620 公斤。", 1, "supported"),
    ("rice", "B 品种平均亩产 580 公斤。", 1, "supported"),
    ("rice", "A 品种平均亩产比 B 品种高 40 公斤。", 1, "supported_arithmetic"),
    ("rice", "施氮量为每亩 12 公斤。", 1, "supported"),
    ("rice", "试验期间降雨量为 480 毫米。", 1, "supported"),
    ("rice", "A 品种在三个试验点均未发生倒伏。", 1, "supported"),
    ("rice", "B 品种平均亩产高于 A 品种。", 0, "comparison_inversion"),
    ("rice", "施氮量为每亩 12 吨。", 0, "wrong_unit"),
    ("rice", "A 品种在所有试验点均发生倒伏。", 0, "negation_inversion"),
    ("rice", "2023 年开展了该水稻试验。", 0, "wrong_time"),
    ("rice", "A 品种亩产 620 公斤，且未施氮肥。", 0, "cross_clause"),
    ("rice", "施肥越多，亩产越高。", 0, "causal_unsupported"),
    ("rice", "该品种适合在全国所有稻区推广。", 0, "overgeneralization"),
    ("pump", "3 号泵于 2024 年 5 月完成大修。", 1, "supported"),
    ("pump", "大修后振动值为 2.1 mm/s。", 1, "supported"),
    ("pump", "大修更换了轴承和密封件。", 1, "supported"),
    ("pump", "下次计划检修时间为 2025 年 5 月。", 1, "supported"),
    ("pump", "大修后振动值比大修前低约 2.1 mm/s。", 1, "supported_arithmetic"),
    ("pump", "大修后振动值高于大修前。", 0, "comparison_inversion"),
    ("pump", "3 号泵于 2024 年 5 月完成中修。", 0, "wrong_action"),
    ("pump", "大修更换了叶轮和密封件。", 0, "entity_swap"),
    ("pump", "3 号泵累计运行 1,200 小时，且从未检修。", 0, "contradiction"),
    ("pump", "下次检修已经在 2024 年 12 月完成。", 0, "plan_vs_actual"),
    ("trial", "该试验纳入 240 例受试者。", 1, "supported"),
    ("trial", "试验组缓解率为 68%。", 1, "supported"),
    ("trial", "试验组缓解率比对照组高 16 个百分点。", 1,
     "supported_arithmetic"),
    ("trial", "试验期间未报告严重不良事件。", 1, "supported"),
    ("trial", "主要终点为 12 周时的缓解率。", 1, "supported"),
    ("trial", "对照组缓解率高于试验组。", 0, "comparison_inversion"),
    ("trial", "两组缓解率相同。", 0, "equality_false"),
    ("trial", "试验期间报告了严重不良事件。", 0, "negation_inversion"),
    ("trial", "该药对所有患者均有效。", 0, "overgeneralization"),
    ("trial", "试验组 120 例，且缓解率为 52%。", 0, "cross_clause"),
    ("trial", "试验组有 240 例受试者。", 0, "quantifier_swap"),
    ("project", "合同金额为 480 万元。", 1, "supported"),
    ("project", "截至 2024 年 12 月累计支出 300 万元。", 1, "supported"),
    ("project", "项目于 2023 年 3 月启动。", 1, "supported"),
    ("project", "项目未发生超支。", 1, "supported"),
    ("project", "剩余预算计划用于设备采购。", 1, "supported"),
    ("project", "项目于 2024 年 3 月启动。", 0, "wrong_time"),
    ("project", "项目剩余预算为 300 万元。", 0, "arithmetic_false"),
    ("project", "项目完成进度为 75%，且已超支。", 0, "cross_clause"),
    ("project", "剩余预算已全部用于设备采购。", 0, "plan_vs_actual"),
    ("project", "项目合同金额为 480 万元，振动值为 2.1 mm/s。", 0,
     "cross_domain"),
]


def freeze_hash() -> str:
    payload = json.dumps({"docs": DOCS, "pairs": PAIRS},
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run(models: Path, *, threads: int = 4) -> dict:
    det_rows = []
    for doc_key, claim, label, category in PAIRS:
        pred, reason = base.deterministic(DOCS[doc_key], claim)
        det_rows.append({"doc": doc_key, "claim": claim, "label": label,
                         "pred": pred, "reason": reason,
                         "category": category})
    result: dict = {
        "freeze_sha256": freeze_hash(),
        "pairs": len(PAIRS),
        "deterministic": {"status": "ok", "rows": det_rows,
                          **base._metrics(det_rows)},
    }
    model_path = models / "mdeberta_xnli.onnx"
    if model_path.exists():
        onnx = base.run_onnx(models, model_path, threads=threads,
                             pairs=PAIRS, docs=DOCS)
        result["onnx_fp32"] = onnx
        if onnx.get("status") == "ok":
            hybrid_rows = [
                {**row, "pred": int(bool(row["pred"]) and bool(det["pred"]))}
                for row, det in zip(onnx["rows"], det_rows)]
            result["hybrid_det_nli"] = {
                "status": "ok", "rows": hybrid_rows,
                **base._metrics(hybrid_rows)}
    else:
        result["onnx_fp32"] = {
            "status": "untested", "reason": "缺少 mdeberta_xnli.onnx"}
    return result


def _report(path: Path, result: dict) -> None:
    onnx = result.get("onnx_fp32") or {}
    hybrid = result.get("hybrid_det_nli") or {}
    lines = [
        "# 独立撰写 claim 集证据核验（预注册，v0.7 Phase A）",
        "",
        f"- 校验哈希：`{result['freeze_sha256']}`",
        f"- 证据对：{result['pairs']} 条（真实语料之外的自建受控文档）",
        "- 文档与陈述一次性写完并提交后才跑模型；单次评测，未按结果改题；",
        "- 陈述由 AI 撰写，不是人工 Gold，只能用于“是否值得微调”的决策。",
        "",
        "## 结果",
        "",
        "| 方案 | Accuracy | Precision | Recall | F1 | 延迟 P50 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, data in (("逐字规则", result["deterministic"]),
                       ("mDeBERTa ONNX fp32", onnx),
                       ("确定性 + NLI", hybrid)):
        if data.get("status") != "ok":
            lines.append(f"| {name} | {data.get('status')} | — | — | — | — |")
            continue
        lines.append(
            f"| {name} | {data.get('accuracy')} | {data.get('precision')} | "
            f"{data.get('recall')} | {data.get('f1')} | "
            f"{data.get('latency_p50_ms', '—')} |")
    lines.extend(["", "## 按类别", "",
                  "| 类别 | 条数 | 逐字错误 | NLI 错误 |",
                  "| --- | ---: | ---: | ---: |"])
    categories = sorted({row["category"] for row in result["deterministic"]["rows"]})
    dim = {row["claim"]: row for row in onnx.get("rows") or []}
    for category in categories:
        det_rows = [row for row in result["deterministic"]["rows"]
                    if row["category"] == category]
        nli_errors = sum(
            1 for row in det_rows
            if row["claim"] in dim
            and dim[row["claim"]]["pred"] != row["label"])
        det_errors = sum(1 for row in det_rows if row["pred"] != row["label"])
        lines.append(f"| {category} | {len(det_rows)} | {det_errors} | "
                     f"{nli_errors} |")
    mistakes = [row for row in onnx.get("rows") or []
                if row["pred"] != row["label"]]
    if mistakes:
        lines.extend(["", "## mDeBERTa 误判明细", "",
                      "| 类别 | 陈述（截断） | 标签 | 预测 | 支持概率 |",
                      "| --- | --- | ---: | ---: | ---: |"])
        for row in mistakes:
            lines.append(
                f"| {row['category']} | {row['claim'][:38]} | "
                f"{row['label']} | {row['pred']} | {row['entail_prob']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 本集覆盖比较反转、单位错误、否定反转、条件错配、计划与实际、",
        "  过度概括、跨句拼接与算术推断；算术与比较类陈述需要推理，",
        "  逐字规则天然无法判断；",
        "- 若零样本 NLI 仍大量误判，则不能把“接入现成模型”当作质量方案，",
        "  应进入微调数据构建或改用更强的外部模型；",
        "- 所有推理仅在本地 CPU 进行，未上传任何外部服务。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="独立 claim 集证据核验")
    parser.add_argument("--models", default="D:/ShiyuanData/models")
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run(Path(args.models), threads=args.threads)
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps({
        "freeze_sha256": result["freeze_sha256"],
        "pairs": result["pairs"],
        "deterministic": {key: result["deterministic"][key]
                          for key in ("accuracy", "precision", "recall", "f1")},
        "onnx_fp32": {key: (result.get("onnx_fp32") or {}).get(key)
                      for key in ("status", "accuracy", "precision", "recall",
                                  "f1", "latency_p50_ms")},
        "hybrid_det_nli": {key: (result.get("hybrid_det_nli") or {}).get(key)
                           for key in ("status", "accuracy", "precision",
                                       "recall", "f1")},
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
