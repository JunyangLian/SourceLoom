"""合成证据核验数据生成器（Phase C）。

用途：为可能的 SourceLoom-KM 微调准备训练/开发数据，并提供可复现的清单。
本生成器只使用模板与随机数，不读取任何用户文件；标签由构造保证，类别可追溯。

边界：
- 合成数据不能替代真实语料或人工 Gold；
- 生成器按**文档**切分 train/dev/test，避免同一篇文档的陈述跨集合泄漏；
- 输出到 D 盘评测目录，不提交仓库。

用法：
    python -m benchmarks.synthetic_claims --out D:/ShiyuanData/evals/synthetic_v0_7
    python -m benchmarks.synthetic_claims --out ... --check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

DOMAINS = ("experiment", "equipment", "trial", "project")
PLACES = ("汕头", "湛江", "惠州", "肇庆", "梅州")
SPECIES = ("水稻", "小麦", "玉米", "大豆")
SPLIT_RULE = {"train": (0, 6), "dev": (7, 8), "test": (9, 9)}


def _split_for(index: int) -> str:
    remainder = index % 10
    for split, (low, high) in SPLIT_RULE.items():
        if low <= remainder <= high:
            return split
    return "train"


def _fresh_number(rng: random.Random, used: set[int], *,
                  low: int = 5, high: int = 999) -> int:
    for _ in range(100):
        value = rng.randint(low, high)
        if value not in used:
            used.add(value)
            return value
    used.add(high + 1)
    return high + 1


def _record(doc_id: str, premise: str, claim: str, label: int,
            category: str, split: str) -> dict:
    return {"id": f"{doc_id}_{category}", "doc_id": doc_id,
            "split": split, "premise": premise, "claim": claim,
            "label": label, "category": category}


def _experiment(rng: random.Random, doc_id: str, split: str) -> list[dict]:
    used: set[int] = set()
    year = rng.randint(2018, 2024)
    place = rng.choice(PLACES)
    species = rng.choice(SPECIES)
    female = _fresh_number(rng, used, low=20, high=90)
    male = _fresh_number(rng, used, low=20, high=90)
    total = female + male
    kept = _fresh_number(rng, used, low=10, high=total - 1)
    nitrogen = _fresh_number(rng, used, low=8, high=20)
    rain = _fresh_number(rng, used, low=200, high=800)
    premise = (
        f"{year} 年在{place}开展{species}品种比较试验。"
        f"雌性样本共采集 {female} 个，雄性样本共采集 {male} 个。"
        f"质控后保留 {kept} 个样本。施氮量为每亩 {nitrogen} 公斤。"
        f"试验期间降雨量 {rain} 毫米。所有样本均未发生倒伏。"
    )
    wrong = _fresh_number(rng, used, low=100, high=250)
    records = [
        _record(doc_id, premise, f"雌性样本共采集 {female} 个。", 1,
                "supported", split),
        _record(doc_id, premise, f"共采集雄性样本 {male} 个。", 1,
                "supported_paraphrase", split),
        _record(doc_id, premise, f"质控后保留 {kept} 个样本。", 1,
                "supported", split),
        _record(doc_id, premise, f"施氮量为每亩 {nitrogen} 公斤。", 1,
                "supported", split),
        _record(doc_id, premise, f"雌性与雄性样本合计 {total} 个。", 1,
                "supported_arithmetic", split),
        _record(doc_id, premise, f"雌性样本共采集 {wrong} 个。", 0,
                "wrong_value", split),
        _record(doc_id, premise, f"施氮量为每亩 {nitrogen} 吨。", 0,
                "wrong_unit", split),
        _record(doc_id, premise, f"雄性样本共采集 {female} 个。", 0,
                "qualifier_swap", split),
        _record(doc_id, premise, "所有样本均通过质控。", 0,
                "overgeneralization", split),
        _record(doc_id, premise, f"雌性样本共采集 {female} 个，且质控后全部保留。",
                0, "cross_clause", split),
        _record(doc_id, premise, "所有样本均发生了倒伏。", 0,
                "negation_inversion", split),
        _record(doc_id, premise, f"雌性与雄性样本合计 {total + 1} 个。", 0,
                "arithmetic_false", split),
    ]
    return records


def _equipment(rng: random.Random, doc_id: str, split: str) -> list[dict]:
    used: set[int] = set()
    device = rng.randint(1, 9)
    year = rng.randint(2019, 2024)
    month = rng.randint(1, 9)
    hours = _fresh_number(rng, used, low=300, high=9000)
    before = round(rng.uniform(3.0, 6.0), 1)
    after = round(before - rng.uniform(0.8, 2.0), 1)
    drop = round(before - after, 1)
    next_year = year + 1
    next_month = rng.randint(1, 12)
    premise = (
        f"{device} 号泵于 {year} 年 {month} 月完成大修，累计运行 {hours} 小时。"
        f"大修更换了轴承和密封件。大修后振动值由 {before} mm/s 降至 {after} mm/s。"
        f"下次计划检修时间为 {next_year} 年 {next_month} 月。"
    )
    wrong = _fresh_number(rng, used, low=100, high=999)
    records = [
        _record(doc_id, premise,
                f"{device} 号泵于 {year} 年 {month} 月完成大修。", 1,
                "supported", split),
        _record(doc_id, premise, "大修更换了轴承和密封件。", 1,
                "supported", split),
        _record(doc_id, premise, f"大修后振动值为 {after} mm/s。", 1,
                "supported", split),
        _record(doc_id, premise,
                f"下次计划检修时间为 {next_year} 年 {next_month} 月。", 1,
                "supported", split),
        _record(doc_id, premise,
                f"大修后振动值比大修前低约 {drop} mm/s。", 1,
                "supported_arithmetic", split),
        _record(doc_id, premise, "大修后振动值高于大修前。", 0,
                "comparison_inversion", split),
        _record(doc_id, premise,
                f"{device} 号泵于 {year} 年 {month} 月完成中修。", 0,
                "wrong_action", split),
        _record(doc_id, premise, "大修更换了叶轮和密封件。", 0,
                "entity_swap", split),
        _record(doc_id, premise,
                f"{device} 号泵累计运行 {hours} 小时，且从未检修。", 0,
                "contradiction", split),
        _record(doc_id, premise,
                f"下次检修已经在 {year} 年 {month} 月完成。", 0,
                "plan_vs_actual", split),
        _record(doc_id, premise,
                f"大修后振动值下降了 {round(drop + 1, 1)} mm/s。", 0,
                "arithmetic_false", split),
        _record(doc_id, premise,
                f"{device} 号泵累计运行 {wrong} 小时。", 0, "wrong_value",
                split),
    ]
    return records


def _trial(rng: random.Random, doc_id: str, split: str) -> list[dict]:
    used: set[int] = set()
    total = _fresh_number(rng, used, low=120, high=600)
    treatment = _fresh_number(rng, used, low=60, high=total - 60)
    control = total - treatment
    used.add(control)
    response = _fresh_number(rng, used, low=45, high=85)
    control_response = _fresh_number(rng, used, low=25, high=response - 5)
    diff = response - control_response
    premise = (
        f"该随机对照试验纳入 {total} 例受试者，其中试验组 {treatment} 例、"
        f"对照组 {control} 例。主要终点为 12 周时的缓解率。"
        f"试验组缓解率为 {response}%，对照组为 {control_response}%。"
        "试验期间未报告严重不良事件。"
    )
    records = [
        _record(doc_id, premise, f"该试验纳入 {total} 例受试者。", 1,
                "supported", split),
        _record(doc_id, premise, f"试验组缓解率为 {response}%。", 1,
                "supported", split),
        _record(doc_id, premise,
                f"试验组缓解率比对照组高 {diff} 个百分点。", 1,
                "supported_arithmetic", split),
        _record(doc_id, premise, "试验期间未报告严重不良事件。", 1,
                "supported", split),
        _record(doc_id, premise, "主要终点为 12 周时的缓解率。", 1,
                "supported", split),
        _record(doc_id, premise, "对照组缓解率高于试验组。", 0,
                "comparison_inversion", split),
        _record(doc_id, premise, "两组缓解率相同。", 0, "equality_false", split),
        _record(doc_id, premise, "试验期间报告了严重不良事件。", 0,
                "negation_inversion", split),
        _record(doc_id, premise, "该药对所有患者均有效。", 0,
                "overgeneralization", split),
        _record(doc_id, premise,
                f"试验组 {treatment} 例，且缓解率为 {control_response}%。", 0,
                "cross_clause", split),
        _record(doc_id, premise, f"试验组有 {total} 例受试者。", 0,
                "quantifier_swap", split),
        _record(doc_id, premise,
                f"试验组缓解率比对照组高 {diff + 1} 个百分点。", 0,
                "arithmetic_false", split),
    ]
    return records


def _project(rng: random.Random, doc_id: str, split: str) -> list[dict]:
    used: set[int] = set()
    year = rng.randint(2019, 2023)
    month = rng.randint(1, 9)
    amount = _fresh_number(rng, used, low=100, high=900)
    spent = _fresh_number(rng, used, low=20, high=amount - 20)
    remaining = amount - spent
    progress = rng.randint(30, 95)
    end_year = year + 1
    end_month = rng.randint(1, 12)
    premise = (
        f"项目于 {year} 年 {month} 月启动，合同金额 {amount} 万元。"
        f"截至 {end_year} 年 {end_month} 月，累计支出 {spent} 万元，"
        f"完成进度 {progress}%。剩余预算计划用于设备采购。项目未发生超支。"
    )
    wrong = _fresh_number(rng, used, low=amount + 10, high=amount + 300)
    records = [
        _record(doc_id, premise, f"合同金额为 {amount} 万元。", 1,
                "supported", split),
        _record(doc_id, premise,
                f"截至 {end_year} 年 {end_month} 月累计支出 {spent} 万元。", 1,
                "supported", split),
        _record(doc_id, premise, f"项目剩余预算为 {remaining} 万元。", 1,
                "supported_arithmetic", split),
        _record(doc_id, premise, "项目未发生超支。", 1, "supported", split),
        _record(doc_id, premise, "剩余预算计划用于设备采购。", 1,
                "supported", split),
        _record(doc_id, premise, f"项目于 {end_year} 年 {month} 月启动。", 0,
                "wrong_time", split),
        _record(doc_id, premise, f"项目剩余预算为 {wrong} 万元。", 0,
                "arithmetic_false", split),
        _record(doc_id, premise,
                f"项目完成进度为 {progress}%，且已超支。", 0,
                "cross_clause", split),
        _record(doc_id, premise, "剩余预算已全部用于设备采购。", 0,
                "plan_vs_actual", split),
        _record(doc_id, premise, f"合同金额为 {amount} 亿元。", 0,
                "wrong_unit", split),
        _record(doc_id, premise, f"项目累计支出 {wrong} 万元。", 0,
                "wrong_value", split),
        _record(doc_id, premise, "项目已发生超支。", 0, "negation_inversion",
                split),
    ]
    return records


def generate(docs: int = 100, *, seed: int = 20261130) -> dict[str, list[dict]]:
    """生成按文档切分的记录；返回 {split: records}。"""
    if docs < 10:
        raise ValueError("至少需要 10 篇文档才能切分 train/dev/test")
    rng = random.Random(seed)
    splits: dict[str, list[dict]] = {"train": [], "dev": [], "test": []}
    builders = {"experiment": _experiment, "equipment": _equipment,
                "trial": _trial, "project": _project}
    for index in range(docs):
        domain = DOMAINS[index % len(DOMAINS)]
        split = _split_for(index)
        doc_id = f"syn_{domain}_{index:03d}"
        records = builders[domain](rng, doc_id, split)
        for sequence, record in enumerate(records):
            record["id"] = f"{doc_id}_{sequence:02d}"
        splits[split].extend(records)
    return splits


def _sha256(records: list[dict]) -> str:
    payload = json.dumps(records, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def write_dataset(target: Path, splits: dict[str, list[dict]]) -> dict:
    target.mkdir(parents=True, exist_ok=True)
    manifest = {"splits": {}, "sha256": {}, "categories": {}}
    premises: dict[str, set[str]] = {}
    for split, records in splits.items():
        path = target / f"{split}.jsonl"
        path.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                                  for record in records) + "\n",
                        encoding="utf-8")
        manifest["splits"][split] = len(records)
        manifest["sha256"][split] = _sha256(records)
        manifest["categories"][split] = dict(Counter(
            record["category"] for record in records))
        premises[split] = {record["premise"] for record in records}
    overlaps = {}
    names = sorted(premises)
    for left in range(len(names)):
        for right in range(left + 1, len(names)):
            shared = premises[names[left]] & premises[names[right]]
            if shared:
                overlaps[f"{names[left]}-{names[right]}"] = len(shared)
    manifest["premise_overlap"] = overlaps
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def check_dataset(target: Path) -> dict:
    manifest_path = target / "manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"缺少清单：{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    problems = []
    for split, expected in manifest["splits"].items():
        path = target / f"{split}.jsonl"
        if not path.exists():
            problems.append(f"缺少 {split}.jsonl")
            continue
        records = [json.loads(line) for line in
                   path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(records) != expected:
            problems.append(f"{split} 条数 {len(records)} != {expected}")
        if _sha256(records) != manifest["sha256"].get(split):
            problems.append(f"{split} 哈希不一致")
    if manifest.get("premise_overlap"):
        problems.extend(f"文档泄漏：{key}" for key in manifest["premise_overlap"])
    return {"ok": not problems, "problems": problems}


def load_split(target: Path, split: str) -> list[dict]:
    path = target / f"{split}.jsonl"
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def evaluate(target: Path, models: Path, *, split: str = "test",
             threads: int = 6) -> dict:
    """在合成切分上跑确定性规则与零样本 ONNX NLI（只作诊断）。"""
    from benchmarks import embedded_models_eval as base

    records = load_split(target, split)
    docs = {record["doc_id"]: record["premise"] for record in records}
    pairs = [(record["doc_id"], record["claim"], record["label"],
              record["category"]) for record in records]
    det_rows = []
    for record in records:
        pred, reason = base.deterministic(record["premise"], record["claim"])
        det_rows.append({"claim": record["claim"], "label": record["label"],
                         "pred": pred, "reason": reason,
                         "category": record["category"]})
    result: dict = {"split": split, "pairs": len(records),
                    "deterministic": {**base._metrics(det_rows)},
                    "deterministic_rows": det_rows}
    model_path = models / "mdeberta_xnli.onnx"
    if not model_path.exists():
        result["onnx_fp32"] = {"status": "untested",
                               "reason": "缺少 mdeberta_xnli.onnx"}
        return result
    onnx = base.run_onnx(models, model_path, threads=threads,
                         pairs=pairs, docs=docs)
    result["onnx_fp32"] = {key: onnx.get(key) for key in
                           ("status", "accuracy", "precision", "recall", "f1",
                            "latency_p50_ms", "rows")}
    if onnx.get("status") == "ok":
        hybrid_rows = [
            {**row, "pred": int(bool(row["pred"]) and bool(det["pred"]))}
            for row, det in zip(onnx["rows"], det_rows)]
        result["hybrid_det_nli"] = {**base._metrics(hybrid_rows)}
        categories = sorted({row["category"] for row in det_rows})
        breakdown = {}
        for category in categories:
            det_items = [row for row in det_rows
                         if row["category"] == category]
            nli_items = [row for row in onnx["rows"]
                         if row["category"] == category]
            breakdown[category] = {
                "pairs": len(det_items),
                "positives": sum(1 for row in det_items if row["label"] == 1),
                "deterministic_errors": sum(
                    1 for row in det_items if row["pred"] != row["label"]),
                "nli_errors": sum(1 for row in nli_items
                                  if row["pred"] != row["label"]),
                "nli_false_support": sum(
                    1 for row in nli_items
                    if row["label"] == 0 and row["pred"] == 1),
                "nli_false_reject": sum(
                    1 for row in nli_items
                    if row["label"] == 1 and row["pred"] == 0),
            }
        result["by_category"] = breakdown
    return result


def _eval_report(path: Path, result: dict, manifest: dict) -> None:
    lines = [
        "# 合成证据核验数据与零样本诊断（Phase C）",
        "",
        f"- 切分：train {manifest['splits'].get('train')} / dev "
        f"{manifest['splits'].get('dev')} / test {manifest['splits'].get('test')}",
        "- 文档级切分，`premise_overlap` 为空；标签由模板构造保证；",
        "- 合成数据只用于训练/诊断，不替代真实语料或人工 Gold。",
        "",
        f"## 零样本诊断（{result['split']}，{result['pairs']} 条）",
        "",
        "| 方案 | Accuracy | Precision | Recall | F1 | 延迟 P50 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    onnx = result.get("onnx_fp32") or {}
    for name, data in (("逐字规则", result["deterministic"]),
                       ("mDeBERTa ONNX fp32", onnx),
                       ("确定性 + NLI", result.get("hybrid_det_nli") or {})):
        if not data or data.get("status") not in (None, "ok"):
            lines.append(f"| {name} | {data.get('status', '—')} | — | — | — | — |")
            continue
        lines.append(
            f"| {name} | {data.get('accuracy')} | {data.get('precision')} | "
            f"{data.get('recall')} | {data.get('f1')} | "
            f"{data.get('latency_p50_ms', '—')} |")
    breakdown = result.get("by_category") or {}
    if breakdown:
        lines.extend(["", "## 按类别（NLI）", "",
                      "| 类别 | 条数 | 正例 | 逐字错误 | NLI 错误 | 误支持 | 误拒 |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
        for category, data in breakdown.items():
            lines.append(
                f"| {category} | {data['pairs']} | {data['positives']} | "
                f"{data['deterministic_errors']} | {data['nli_errors']} | "
                f"{data['nli_false_support']} | {data['nli_false_reject']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 合成模板覆盖数值、单位、限定条件、否定、比较、算术、跨句与计划/实际；",
        "- 模板语言重复度高，零样本分数只用于发现系统性失败类别，",
        "  不能外推到真实语料；",
        "- 训练前仍需真实语料与独立/人工复核，避免只学会模板捷径。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="合成证据核验数据")
    parser.add_argument("--out", default="D:/ShiyuanData/evals/synthetic_v0_7")
    parser.add_argument("--docs", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--evaluate", action="store_true")
    parser.add_argument("--models", default="D:/ShiyuanData/models")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    target = Path(args.out)
    if args.check:
        result = check_dataset(target)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1
    if args.evaluate:
        manifest_path = target / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) \
            if manifest_path.exists() else {"splits": {}}
        result = evaluate(target, Path(args.models))
        if args.json:
            path = Path(args.json)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(
                {key: value for key, value in result.items()
                 if key != "deterministic_rows"},
                ensure_ascii=False, indent=2), encoding="utf-8")
        if args.report:
            _eval_report(Path(args.report), result, manifest)
        summary = {
            "pairs": result["pairs"],
            "deterministic": result["deterministic"],
            "onnx_fp32": {key: (result.get("onnx_fp32") or {}).get(key)
                          for key in ("status", "accuracy", "precision",
                                      "recall", "f1")},
            "hybrid_det_nli": result.get("hybrid_det_nli"),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    splits = generate(args.docs, seed=args.seed)
    manifest = write_dataset(target, splits)
    print(json.dumps({"out": str(target),
                      "splits": manifest["splits"],
                      "premise_overlap": manifest["premise_overlap"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
