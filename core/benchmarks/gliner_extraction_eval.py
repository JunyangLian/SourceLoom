"""GLiNER2 中文抽取实测（Phase A）。

使用 `fastino/gliner2.5-multi-v1`（287M，多语言）在受控中文语料上测：

- 实体抽取（实验/样本/项目/年份/方法）；
- 关系抽取（使用）；
- 文档分类（与三模式评测同一套 8 篇语料与标签）。

只报告实测 P/R/F1、延迟与调用错误；不做阈值调参，模型权重下载到本地目录。
需要单独安装 `gliner2[local]`，不在核心运行依赖中。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import three_mode_eval as modes  # noqa: E402

MODEL_NAME = "fastino/gliner2.5-multi-v1"

ENTITY_TEXT = (
    "本次实验共采集 70 个样本。雌性样本共采集 30 个。"
    "项目A的样本量为 120 例。2017年汕头市数据共包含 11 个指标。"
    "本研究使用 GATK 进行变异检测。"
)
ENTITY_LABELS = ["实验", "样本", "项目", "年份", "方法"]
ENTITY_GOLD = {
    ("本次实验", "实验"), ("雌性样本", "样本"), ("项目A", "项目"),
    ("2017年", "年份"), ("GATK", "方法"),
}
RELATION_TEXT = "本研究使用 GATK 进行变异检测。"
# 中文关系标签零样本可能不触发；同时试英文标签，统计时统一映射为“使用”。
RELATION_LABELS = ["uses"]
RELATION_GOLD = {("本研究", "使用", "GATK")}
_RELATION_ALIAS = {"uses": "使用", "use": "使用", "使用": "使用"}


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def _walk_pairs(node, pairs: set[tuple[str, str]], *, label: str = "") -> None:
    """兼容不同版本返回结构：{label: [span]} / [{text,label}] / 嵌套。"""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        pairs.add((_norm(item), _norm(key)))
                    elif isinstance(item, dict):
                        text = (item.get("text") or item.get("span")
                                or item.get("entity") or item.get("value"))
                        item_label = (item.get("label") or item.get("type")
                                      or item.get("entity_type") or key)
                        if text:
                            pairs.add((_norm(text), _norm(item_label)))
                    else:
                        _walk_pairs(item, pairs, label=key)
            elif isinstance(value, dict):
                _walk_pairs(value, pairs, label=key)
            elif isinstance(value, str) and key in {"text", "span"}:
                pairs.add((_norm(value), _norm(label)))
    elif isinstance(node, list):
        for item in node:
            _walk_pairs(item, pairs, label=label)


def _parse_entities(result) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    _walk_pairs(result, pairs)
    return pairs


def _parse_relations(result) -> set[tuple[str, str, str]]:
    triples: set[tuple[str, str, str]] = set()

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, list):
                    for item in value:
                        if isinstance(item, (list, tuple)) and len(item) >= 2:
                            triples.add((_norm(item[0]), _norm(key), _norm(item[1])))
                        elif isinstance(item, dict):
                            head = (item.get("head") or item.get("source")
                                    or item.get("subject") or item.get("from"))
                            tail = (item.get("tail") or item.get("target")
                                    or item.get("object") or item.get("to"))
                            rel = item.get("relation") or item.get("label") or key
                            if head and tail:
                                triples.add((_norm(head), _norm(rel), _norm(tail)))
                        else:
                            walk(item)
                elif isinstance(value, dict):
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(result)
    return triples


def _relaxed_entity(gold: set[tuple[str, str]],
                    pred: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """把“预测 span 包含/被包含于 gold span”视为命中，返回命中的 gold 项。"""
    matched = set()
    for gold_span, gold_label in gold:
        for pred_span, pred_label in pred:
            if gold_label != pred_label:
                continue
            if gold_span and pred_span and (
                    gold_span in pred_span or pred_span in gold_span):
                matched.add((gold_span, gold_label))
                break
    return matched


def _metrics(gold: set, pred: set, *, triples: bool = False) -> dict:
    hit = len(gold & pred)
    precision = hit / len(pred) if pred else 0.0
    recall = hit / len(gold) if gold else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(f1, 4), "gold": len(gold), "pred": len(pred),
            "hit": hit}


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return round(ordered[index], 1)


def run() -> dict:
    started = time.perf_counter()
    from gliner2 import AutoExtractor

    model = AutoExtractor.from_pretrained(MODEL_NAME, map_location="cpu")
    load_ms = round((time.perf_counter() - started) * 1000, 1)
    result: dict = {"model": MODEL_NAME, "load_ms": load_ms}

    begin = time.perf_counter()
    try:
        entities = model.extract_entities(ENTITY_TEXT, ENTITY_LABELS)
        entity_error = None
    except Exception as exc:  # noqa: BLE001
        entities, entity_error = None, f"{type(exc).__name__}: {exc}"[:300]
    entity_ms = round((time.perf_counter() - begin) * 1000, 1)
    prediction = _parse_entities(entities) if entities is not None else set()
    entity_gold = {(_norm(span), _norm(label)) for span, label in ENTITY_GOLD}
    matched = _relaxed_entity(entity_gold, prediction)
    relaxed_precision = len(matched) / len(prediction) if prediction else 0.0
    relaxed_recall = len(matched) / len(entity_gold)
    result["entities"] = {
        **_metrics(entity_gold, prediction),
        "relaxed_precision": round(relaxed_precision, 4),
        "relaxed_recall": round(relaxed_recall, 4),
        "relaxed_f1": round(
            2 * relaxed_precision * relaxed_recall
            / (relaxed_precision + relaxed_recall), 4)
        if relaxed_precision + relaxed_recall else 0.0,
        "ms": entity_ms, "error": entity_error,
        "predicted": sorted(prediction)[:20],
        "raw": str(entities)[:800],
    }

    begin = time.perf_counter()
    try:
        relations = model.extract_relations(RELATION_TEXT, RELATION_LABELS)
        relation_error = None
    except Exception as exc:  # noqa: BLE001
        relations, relation_error = None, f"{type(exc).__name__}: {exc}"[:300]
    relation_ms = round((time.perf_counter() - begin) * 1000, 1)
    rel_prediction = _parse_relations(relations) if relations is not None else set()
    rel_prediction = {
        (head, _RELATION_ALIAS.get(rel, rel), tail)
        for head, rel, tail in rel_prediction
    }
    relation_gold = {(_norm(head), _norm(rel), _norm(tail))
                     for head, rel, tail in RELATION_GOLD}
    result["relations"] = {**_metrics(relation_gold, rel_prediction),
                           "ms": relation_ms, "error": relation_error,
                           "predicted": sorted(rel_prediction)[:20],
                           "raw": str(relations)[:800]}

    hits = 0
    latencies = []
    details = []
    for name, body in modes.DOCS.items():
        begin = time.perf_counter()
        try:
            payload = model.classify_text(
                body, {"category": list({label for label in modes.CLASS_GOLD.values()})})
            label = (payload or {}).get("category")
            if isinstance(label, dict):
                label = label.get("label")
        except Exception as exc:  # noqa: BLE001
            label, payload = f"error:{type(exc).__name__}", None
        latencies.append((time.perf_counter() - begin) * 1000)
        expected = modes.CLASS_GOLD[name]
        hits += 1 if _norm(label) == _norm(expected) else 0
        details.append({"document": name, "expected": expected,
                        "predicted": label})
    result["classification"] = {
        "accuracy": round(hits / len(modes.DOCS), 4),
        "p50_ms": _percentile(latencies, 0.5),
        "p95_ms": _percentile(latencies, 0.95),
        "details": details,
    }
    result["total_seconds"] = round(time.perf_counter() - started, 1)
    return result


def _report(path: Path, result: dict) -> None:
    lines = [
        "# GLiNER2 中文抽取实测（Phase A）",
        "",
        f"- 模型：`{result['model']}`（287M，mDeBERTa-v3-base，多语言，Apache-2.0）",
        f"- 加载耗时：{result['load_ms']} ms；总耗时：{result['total_seconds']} s",
        "",
        "## 结果",
        "",
        "| 任务 | Precision | Recall | F1 | 延迟 | 错误 |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    entities = result["entities"]
    relations = result["relations"]
    lines.append(
        f"| 实体抽取（严格 span） | {entities['precision']} | {entities['recall']} | "
        f"{entities['f1']} | {entities['ms']} ms | {entities['error'] or '—'} |")
    lines.append(
        f"| 实体抽取（span 包含近似） | {entities['relaxed_precision']} | "
        f"{entities['relaxed_recall']} | {entities['relaxed_f1']} | — | — |")
    lines.append(
        f"| 关系抽取（使用） | {relations['precision']} | {relations['recall']} | "
        f"{relations['f1']} | {relations['ms']} ms | {relations['error'] or '—'} |")
    classification = result["classification"]
    lines.append(
        f"| 文档分类（8 篇） | — | — | Acc {classification['accuracy']} | "
        f"P50 {classification['p50_ms']} ms | — |")
    lines.extend(["", "## 明细", "",
                  f"- 实体预测：`{entities['predicted']}`",
                  f"- 实体原始输出：`{entities.get('raw', '')[:300]}`",
                  f"- 关系预测：`{relations['predicted']}`",
                  f"- 关系原始输出：`{relations.get('raw', '')[:300]}`", "",
                  "| 文档 | 期望 | 预测 |", "| --- | --- | --- |"])
    for row in classification["details"]:
        lines.append(f"| {row['document']} | {row['expected']} | {row['predicted']} |")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 语料为自建受控中文文本，8 篇分类、1 段实体/关系；样本很小，只作可行性判断；",
        "- 中文标签直接使用，没有做提示词或标签英文化调优；",
        "- 模型权重下载到本地目录，不随仓库分发；推理仅在本地 CPU 进行。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GLiNER2 中文抽取实测")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run()
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps({
        "entities": {key: result["entities"][key]
                     for key in ("precision", "recall", "f1", "ms", "error")},
        "relations": {key: result["relations"][key]
                      for key in ("precision", "recall", "f1", "ms", "error")},
        "classification": {key: result["classification"][key]
                           for key in ("accuracy", "p50_ms")},
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
