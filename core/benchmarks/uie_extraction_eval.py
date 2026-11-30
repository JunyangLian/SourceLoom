"""UIE 中文抽取实测（Phase A）。

PaddleNLP `uie-base`（约 118M，Apache-2.0）在受控中文语料上测实体与关系。
UIE 需要 PaddlePaddle 2.6.x（Paddle 3.x 的 PIR 静态图与 Taskflow 不兼容，
本轮实测遇到该错误后降级到 2.6.2）。依赖不进入核心运行环境。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODEL_NAME = "uie-base"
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
RELATION_SCHEMAS = [
    [{"研究": ["使用"]}],
    [{"实验": ["使用"]}],
]
RELATION_GOLD = {("本研究", "使用", "GATK")}


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def _parse_entities(payload) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for item in payload or []:
        if not isinstance(item, dict):
            continue
        for label, values in item.items():
            for value in values or []:
                text = value.get("text") if isinstance(value, dict) else value
                if text:
                    pairs.add((_norm(text), _norm(label)))
    return pairs


def _relaxed(gold: set[tuple[str, str]], pred: set[tuple[str, str]]) -> int:
    hits = 0
    for gold_span, gold_label in gold:
        for pred_span, pred_label in pred:
            if gold_label == pred_label and gold_span and pred_span and (
                    gold_span in pred_span or pred_span in gold_span):
                hits += 1
                break
    return hits


def _parse_relations(payload):
    triples = set()
    for item in payload or []:
        if not isinstance(item, dict):
            continue
        for subject_type, relations in item.items():
            for relation in relations or []:
                if not isinstance(relation, dict):
                    continue
                for rel, values in relation.items():
                    for value in values or []:
                        if not isinstance(value, dict):
                            continue
                        head = value.get("text")
                        for child in value.get("relations") or []:
                            for child_rel, child_values in child.items():
                                for child_value in child_values or []:
                                    tail = child_value.get("text") if isinstance(
                                        child_value, dict) else child_value
                                    if head and tail:
                                        triples.add((_norm(head), _norm(rel),
                                                     _norm(tail)))
    return triples


def run() -> dict:
    os.environ.setdefault("PPNLP_HOME", "D:/ShiyuanData/models/paddlenlp")
    from paddlenlp import Taskflow

    result: dict = {"model": MODEL_NAME}
    started = time.perf_counter()
    ie = Taskflow("information_extraction", schema=ENTITY_LABELS,
                  model=MODEL_NAME)
    result["load_ms"] = round((time.perf_counter() - started) * 1000, 1)
    begin = time.perf_counter()
    raw = ie(ENTITY_TEXT)
    entity_ms = round((time.perf_counter() - begin) * 1000, 1)
    prediction = _parse_entities(raw)
    gold = {(_norm(span), _norm(label)) for span, label in ENTITY_GOLD}
    hit = len(gold & prediction)
    precision = hit / len(prediction) if prediction else 0.0
    recall = hit / len(gold) if gold else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    relaxed_hits = _relaxed(gold, prediction)
    relaxed_precision = relaxed_hits / len(prediction) if prediction else 0.0
    relaxed_recall = relaxed_hits / len(gold)
    result["entities"] = {
        "precision": round(precision, 4), "recall": round(recall, 4),
        "f1": round(f1, 4), "relaxed_precision": round(relaxed_precision, 4),
        "relaxed_recall": round(relaxed_recall, 4),
        "relaxed_f1": round(
            2 * relaxed_precision * relaxed_recall
            / (relaxed_precision + relaxed_recall), 4)
        if relaxed_precision + relaxed_recall else 0.0,
        "ms": entity_ms, "predicted": sorted(prediction), "raw": str(raw)[:600],
    }
    attempts = []
    triples: set[tuple[str, str, str]] = set()
    for schema in RELATION_SCHEMAS:
        begin = time.perf_counter()
        try:
            extractor = Taskflow("information_extraction", schema=schema,
                                 model=MODEL_NAME)
            payload = extractor(ENTITY_TEXT)
            parsed = _parse_relations(payload)
            attempts.append({"schema": str(schema), "parsed": sorted(parsed),
                             "ms": round((time.perf_counter() - begin) * 1000, 1)})
            triples |= parsed
        except Exception as exc:  # noqa: BLE001
            attempts.append({"schema": str(schema),
                             "error": f"{type(exc).__name__}: {exc}"[:200]})
    rel_hit = len(RELATION_GOLD & triples)
    result["relations"] = {
        "hit": rel_hit, "predicted": sorted(triples),
        "attempts": attempts,
    }
    result["total_seconds"] = round(time.perf_counter() - started, 1)
    return result


def _report(path: Path, result: dict) -> None:
    entities = result["entities"]
    relations = result["relations"]
    lines = [
        "# UIE 中文抽取实测（Phase A）",
        "",
        f"- 模型：`{result['model']}`（PaddleNLP，约 118M，中文，Apache-2.0）",
        f"- 依赖：PaddlePaddle 2.6.2（3.3.1 的 PIR 静态图与 Taskflow 不兼容）",
        f"- 加载：{result['load_ms']} ms；总耗时：{result['total_seconds']} s",
        "",
        "## 结果",
        "",
        "| 任务 | Precision | Recall | F1 | 延迟 |",
        "| --- | ---: | ---: | ---: | ---: |",
        f"| 实体（严格 span） | {entities['precision']} | {entities['recall']} | "
        f"{entities['f1']} | {entities['ms']} ms |",
        f"| 实体（包含近似） | {entities['relaxed_precision']} | "
        f"{entities['relaxed_recall']} | {entities['relaxed_f1']} | — |",
        f"| 关系（使用） | — | — | 命中 {relations['hit']}/1 | — |",
        "",
        "## 明细",
        "",
        f"- 实体：`{entities['predicted']}`",
        f"- 实体原始输出：`{entities['raw'][:300]}`",
    ]
    for attempt in relations["attempts"]:
        lines.append(f"- 关系 schema `{attempt['schema']}`："
                     f"{attempt.get('parsed') or attempt.get('error')}")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 与 GLiNER2 使用同一段受控中文文本与同一套 gold，可直接对比；",
        "- 实体 span 仍偏短/偏长，零样本不等于可生产；关系 schema 需要按领域改写；",
        "- PaddlePaddle 依赖较重，若集成需评估安装包体积与离线分发。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UIE 中文抽取实测")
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
                     for key in ("precision", "recall", "f1",
                                 "relaxed_f1", "ms")},
        "relations": result["relations"]["hit"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
