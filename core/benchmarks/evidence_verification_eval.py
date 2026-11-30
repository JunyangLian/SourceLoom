"""真实语料上的证据核验评测（v0.7 Phase A，P0）。

用已冻结的 `rule_verified` Gold Atom 构造证据对：

- 正例：问题集的原文引文 + 该引文中的陈述；
- 负例：对陈述做**受控确定性变异**（数值、单位、主体、年份、限定条件、否定），
  变异后的陈述不再被原文支持；
- 按文档家族切分，避免同源引文同时出现在开发与测试统计中；
- 真实语料只在本地推理，不上传；系数与逐题结果保存在本地评测目录。

注意：负例是规则构造，不是人工 Gold；结论只用于模型筛选。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import freeze_splits  # noqa: E402

MODEL_NAME = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
_YEAR = re.compile(r"(?:19|20)\d{2}")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_QUALIFIER_SWAPS = (
    ("雌性", "雄性"), ("雄性", "雌性"), ("质控后", "质控前"),
    ("质控前", "质控后"), ("实验组", "对照组"), ("对照组", "实验组"),
)


@dataclass
class Pair:
    quote: str
    statement: str
    label: int
    mutation: str
    family: str
    positive_kind: str = ""

    @property
    def tautological(self) -> bool:
        """正例陈述是否只是原文引文的复制/包含片断。

        Gold Atom 的 `source_excerpt` 直接取自引文，因此这类正例不能证明
        模型具备“核验独立陈述”的能力；单独统计，避免高估质量。
        """
        if self.label != 1:
            return False
        return self.statement == self.quote or self.statement in self.quote \
            or self.quote in self.statement


def _positive_kind(quote: str, statement: str) -> str:
    if statement == quote:
        return "quote_identical"
    if statement in quote or quote in statement:
        return "quote_contained"
    return "independent"


def _replace_number(statement: str, value: str, delta: int) -> str | None:
    pattern = re.compile(re.escape(value))
    if not pattern.search(statement):
        return None
    try:
        number = float(value.replace(",", ""))
    except ValueError:
        return None
    replacement = str(int(number + delta)) if number.is_integer() \
        else str(round(number + delta, 4))
    return pattern.sub(replacement, statement, count=1)


def mutations(statement: str, *, other_subject: str = "") -> list[tuple[str, str]]:
    """返回 (mutation, mutated_statement)；只保留真正改变陈述的变异。"""
    results: list[tuple[str, str]] = []
    numbers = _NUMBER.findall(statement)
    if numbers:
        shifted = _replace_number(statement, numbers[0], 1)
        if shifted and shifted != statement:
            results.append(("wrong_value", shifted))
    for old, new in _QUALIFIER_SWAPS:
        if old in statement:
            results.append(("wrong_qualifier", statement.replace(old, new, 1)))
            break
    years = _YEAR.findall(statement)
    if years:
        year = years[0]
        swapped = statement.replace(year, str(int(year) + 1), 1)
        results.append(("wrong_time", swapped))
    if other_subject and other_subject not in statement:
        # 用另一个真实主体替换本句主语（取首个子句前 2–12 字）
        head = re.match(r"^(?:本次|本研究|该|项目)?[^，。；：\s]{2,12}", statement)
        if head and head.group(0) and head.group(0) != other_subject:
            results.append(("wrong_subject",
                            statement.replace(head.group(0), other_subject, 1)))
    if not re.search(r"(?:未|没有|并非|不是)", statement):
        negated = re.sub(r"(?:为|是|有|包含|保留|采集|使用)", "未使用", statement, count=1)
        if negated != statement:
            results.append(("negation", negated))
    return [(name, text) for name, text in results if text != statement]


def build_pairs(atoms: list[dict], *, test_only: bool = False) -> tuple[list[Pair], list[Pair]]:
    dev: list[Pair] = []
    test: list[Pair] = []
    subjects = [
        str(atom.get("subject") or "") for atom in atoms
        if atom.get("subject")
    ]
    for index, atom in enumerate(atoms):
        quote = ""
        family = ""
        for ref in atom.get("evidence_refs") or []:
            if ref.get("quote"):
                quote = str(ref["quote"])
                family = freeze_splits.family_key(str(ref.get("asset") or ""))
                break
        statement = str(atom.get("source_excerpt") or "").strip()
        if not quote or not statement:
            continue
        bucket = test if freeze_splits._is_test_family(family) else dev
        bucket.append(Pair(quote, statement, 1, "supported", family,
                           _positive_kind(quote, statement)))
        other = next((subject for subject in subjects
                      if subject and subject not in statement), "")
        for name, mutated in mutations(statement, other_subject=other):
            bucket.append(Pair(quote, mutated, 0, name, family))
    return dev, test


def _metric(rows: list[dict]) -> dict:
    tp = sum(1 for row in rows if row["label"] == 1 and row["pred"] == 1)
    fp = sum(1 for row in rows if row["label"] == 0 and row["pred"] == 1)
    fn = sum(1 for row in rows if row["label"] == 1 and row["pred"] == 0)
    tn = sum(1 for row in rows if row["label"] == 0 and row["pred"] == 0)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "pairs": len(rows), "accuracy": round((tp + tn) / len(rows), 4),
        "precision": round(precision, 4), "recall": round(recall, 4),
        "f1": round(f1, 4), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
    }


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return round(ordered[index], 1)


def _load_onnx(models: Path):
    import onnxruntime as ort
    from transformers import AutoTokenizer

    onnx_path = models / "mdeberta_xnli.onnx"
    if not onnx_path.exists():
        return None
    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_NAME, cache_dir=str(models), local_files_only=True)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    session = ort.InferenceSession(str(onnx_path), options,
                                   providers=["CPUExecutionProvider"])
    label_map = json.loads((models / "nli_label_map.json").read_text(encoding="utf-8"))
    return (tokenizer, session,
            [item.name for item in session.get_inputs()],
            [item.name for item in session.get_outputs()],
            int(label_map.get("entailment_index", 0)))


def _predict_onnx(bundle, pairs: list[Pair]) -> list[dict]:
    import numpy as np

    tokenizer, session, input_names, outputs, entail = bundle
    rows = []
    latencies = []
    for pair in pairs:
        import time
        begin = time.perf_counter()
        encoded = tokenizer(pair.quote, pair.statement, truncation=True,
                            max_length=512, return_tensors="np")
        feed = {}
        for name in input_names:
            if name == "input_ids":
                feed[name] = encoded["input_ids"].astype("int64")
            elif name == "attention_mask":
                feed[name] = encoded["attention_mask"].astype("int64")
            elif name == "token_type_ids":
                feed[name] = encoded.get(
                    "token_type_ids", np.zeros_like(encoded["input_ids"])
                ).astype("int64")
        logits = session.run(outputs, feed)[0][0]
        probabilities = np.exp(logits) / np.exp(logits).sum()
        latencies.append((time.perf_counter() - begin) * 1000)
        rows.append({"label": pair.label, "mutation": pair.mutation,
                     "pred": 1 if float(probabilities[entail]) >= 0.5 else 0,
                     "prob": round(float(probabilities[entail]), 4),
                     "statement": pair.statement[:80]})
    return rows, latencies


def deterministic(pairs: list[Pair]) -> list[dict]:
    rows = []
    for pair in pairs:
        numbers = set(_NUMBER.findall(pair.statement))
        missing = {value for value in numbers if value not in pair.quote}
        negated = re.search(r"(?:未|没有|并非|不是)", pair.statement)
        doc_negated = re.search(r"(?:未|没有|并非|不是)", pair.quote)
        pred = 0 if (missing or (negated and not doc_negated)) else 1
        rows.append({"label": pair.label, "mutation": pair.mutation,
                     "pred": pred, "statement": pair.statement[:80]})
    return rows


def _report(path: Path, result: dict) -> None:
    lines = [
        "# 真实语料证据核验评测（Phase A / P0）",
        "",
        f"- Gold Atom：{result['atoms']} 条（rule_verified，非人工 Gold）",
        f"- 证据对：开发 {result['dev']['pairs']} / 测试 {result['test']['pairs']}",
        f"- 负例构造：{', '.join(f'{name}×{count}' for name, count in result['mutations'].items())}",
        "",
        "## 构造审计（先看这一节）",
        "",
        "| 数据 | 正例 | 与引文完全相同 | 引文包含陈述 | 独立陈述 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for split in ("dev", "test"):
        audit = result["audit"][split]
        lines.append(f"| {split} | {audit['positives']} | {audit['quote_identical']} | "
                     f"{audit['quote_contained']} | {audit['independent']} |")
    lines.extend([
        "",
        "Gold Atom 的 `source_excerpt` 直接取自引文，正例并非独立撰写的陈述。",
        "因此下面的 recall/F1 被构造抬高：模型只需识别“同一段文字”，",
        "不能证明它具备核验独立陈述的能力。当前测试集独立陈述正例为 0。",
        "",
        "## 测试集（按文档家族隔离，含复制型正例）",
        "",
        "| 方案 | Accuracy | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for name, data in result["test_scores"].items():
        lines.append(f"| {name} | {data['accuracy']} | {data['precision']} | "
                     f"{data['recall']} | {data['f1']} |")
    if result["test_scores"].get("mdeberta_onnx"):
        lines.extend([
            "",
            f"- mDeBERTa ONNX：P50 {result['test_scores']['mdeberta_onnx'].get('p50')} ms、"
            f"P95 {result['test_scores']['mdeberta_onnx'].get('p95')} ms；",
        ])
    if result.get("thresholds"):
        lines.extend(["", "## mDeBERTa 阈值敏感性（测试集）", "",
                      "| 阈值 | Accuracy | Precision | Recall | F1 |",
                      "| --- | ---: | ---: | ---: | ---: |"])
        for threshold, data in result["thresholds"].items():
            lines.append(f"| {threshold} | {data['accuracy']} | {data['precision']} | "
                         f"{data['recall']} | {data['f1']} |")
    if result.get("independent_test"):
        lines.extend([
            "", "## 去掉复制型正例后的测试集（全部负例 + 独立正例）", "",
            "| 方案 | 对数 | Accuracy | Precision | Recall | F1 |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ])
        for name, data in result["independent_test"].items():
            lines.append(f"| {name} | {data['pairs']} | {data['accuracy']} | "
                         f"{data['precision']} | {data['recall']} | {data['f1']} |")
        lines.append("")
        lines.append("独立正例为 0 时 Recall 必然为 0；该表只能看“负例拒绝能力”，"
                     "不能当作完整的证据核验指标。")
    lines.extend(["", "## 各类变异的误判（mDeBERTa，阈值 0.5）", "",
                  "| 变异 | 条数 | 判为支持（应为 0） |", "| --- | ---: | ---: |"])
    for mutation, count in result["test_mutation_errors"].items():
        lines.append(f"| {mutation} | {count['total']} | {count['false_support']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 正例的陈述与引文相同或互为子串（见构造审计），不是独立撰写的 claim；",
        "  负例由确定性规则改写生成，不是人工标注，也不是模型生成的“真实错误”；",
        "- 因此本报告只能说明“模型能否在原文中拒绝明显改写的数字/年份/否定”，",
        "  不能说明“模型能核验独立陈述”；95% 精度目标仍未验证；",
        "- 交叉验证的是“引文能否支持陈述”，不判断陈述是否回答了用户问题；",
        "- 真实语料仅在本地 CPU 推理，未上传任何外部服务；",
        "- 测试集按文档家族隔离，避免同一文件的引文同时出现在开发与测试；",
        "- **组合策略 1.0 是构造偏差**：负例由数值/年份改写生成，恰好落在逐字规则"
        "能识别的类型上；不能据此宣称生产可用。",
        "- 下一步需要人工或独立标注的语义型负例（限定条件、跨句指代、同义改写、"
        "计划与实际混淆），再重新比较模型与组合策略。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _audit(pairs: list[Pair]) -> dict:
    positives = [pair for pair in pairs if pair.label == 1]
    kinds = Counter(pair.positive_kind for pair in positives)
    return {
        "pairs": len(pairs),
        "positives": len(positives),
        "negatives": len(pairs) - len(positives),
        "quote_identical": kinds.get("quote_identical", 0),
        "quote_contained": kinds.get("quote_contained", 0),
        "independent": kinds.get("independent", 0),
    }


def _independent_rows(pairs: list[Pair], rows: list[dict]) -> list[dict]:
    """只保留“陈述不是引文复制”的正例与全部负例。"""
    return [row for pair, row in zip(pairs, rows) if not pair.tautological]


def run(atoms_path: Path, *, models: Path) -> dict:
    atoms = [json.loads(line) for line in
             atoms_path.open(encoding="utf-8") if line.strip()]
    dev, test = build_pairs(atoms)
    mutations = Counter(pair.mutation for pair in dev + test
                        if pair.label == 0)
    det_dev = deterministic(dev)
    det_test = deterministic(test)
    result: dict = {
        "atoms": len(atoms),
        "audit": {"dev": _audit(dev), "test": _audit(test)},
        "dev": _metric(det_dev),
        "test": _metric(det_test),
        "mutations": dict(mutations),
        "test_scores": {"deterministic": _metric(det_test)},
        "independent_test": {"deterministic": _metric(
            _independent_rows(test, det_test))},
        "test_mutation_errors": {},
    }
    bundle = _load_onnx(models)
    if bundle is not None:
        rows, latencies = _predict_onnx(bundle, test)
        metrics = _metric(rows)
        metrics["p50"] = _percentile(latencies, 0.5)
        metrics["p95"] = _percentile(latencies, 0.95)
        result["test_scores"]["mdeberta_onnx"] = metrics
        # 组合策略：确定性规则先拒（逐字反证），其余再交给 NLI。
        # 这是集成时的保守方向，避免单靠模型阈值牺牲召回。
        det_rows = det_test
        hybrid = [{**row, "pred": int(bool(row["pred"]) and bool(det["pred"]))}
                  for row, det in zip(rows, det_rows)]
        result["test_scores"]["hybrid_det_nli"] = _metric(hybrid)
        result["independent_test"]["mdeberta_onnx"] = _metric(
            _independent_rows(test, rows))
        result["independent_test"]["hybrid_det_nli"] = _metric(
            _independent_rows(test, hybrid))
        # 阈值敏感性：模型默认 0.5 时一个负例都没拒，需要看更高阈值能否
        # 在保住召回的同时把误支持压下去（不做自动调参，只报告）。
        sweep = {}
        for threshold in (0.5, 0.7, 0.8, 0.9, 0.95):
            swept = [{**row, "pred": 1 if row["prob"] >= threshold else 0}
                     for row in rows]
            sweep[str(threshold)] = _metric(swept)
        result["thresholds"] = sweep
        errors: dict[str, dict] = {}
        for row in rows:
            if row["label"] == 0:
                item = errors.setdefault(row["mutation"],
                                         {"total": 0, "false_support": 0})
                item["total"] += 1
                item["false_support"] += 1 if row["pred"] == 1 else 0
        result["test_mutation_errors"] = errors
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="真实语料证据核验评测")
    parser.add_argument("--atoms", default="D:/ShiyuanData/evals/gold_atoms_dev.jsonl")
    parser.add_argument("--models", default="D:/ShiyuanData/models")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    if not Path(args.models, "mdeberta_xnli.onnx").exists():
        raise SystemExit("缺少 ONNX 模型：先运行 benchmarks.embedded_models_eval")
    result = run(Path(args.atoms), models=Path(args.models))
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps({
        "test": result["test_scores"],
        "thresholds": result.get("thresholds"),
        "mutations": result["mutations"],
        "errors": result["test_mutation_errors"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
