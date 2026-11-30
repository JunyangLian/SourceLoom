"""mDeBERTa NLI 的受控 LoRA 微调探针（Phase C）。

目的：在**只用合成训练数据**的前提下，回答“微调是否值得继续”：
- 基线：未微调的 mDeBERTa，在合成 dev、受控 24 条、语义 17 条、独立 44 条上的指标；
- 探针：LoRA（query/value，r=8）训练固定步数后，同样四套集合上的指标；
- 结果写入报告；适配器只保存在 D 盘，不提交仓库。

限制：
- 训练集是模板合成数据，语言重复度高；探针分数不能当真实语料结论；
- 评测集是 AI 撰写/后补诊断集，不是人工 Gold；
- CPU 训练与用户训练任务共享资源，步数有意设小，只作方向判断。
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import embedded_models_eval as base  # noqa: E402
from benchmarks import independent_claims_eval as independent  # noqa: E402

MODEL_NAME = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
LABEL_MAP = {"entailment": 0, "neutral": 1, "contradiction": 2}


def load_synthetic(path: Path, split: str = "train") -> list[dict]:
    target = path / f"{split}.jsonl"
    return [json.loads(line) for line in
            target.read_text(encoding="utf-8").splitlines() if line.strip()]


def eval_sets() -> dict[str, tuple[dict, list[tuple]]]:
    controlled = [(doc, claim, label, category)
                  for doc, claim, label, category in base.PAIRS]
    semantic = [(doc, claim, label, category)
                for doc, claim, label, category in base.SEMANTIC_PAIRS]
    return {
        "controlled24": (base.DOCS, controlled),
        "semantic17": (base.DOCS, semantic),
        "independent44": (independent.DOCS, independent.PAIRS),
    }


def _norm_claim(claim: str) -> str:
    """去掉数字/标点，只比较句式，用于发现训练/评测的模板重合。"""
    return re.sub(r"[\d\s\.,%]", "", claim)


def overlap_groups(train_records: list[dict]) -> dict[str, tuple[dict, list[tuple]]]:
    seen = {_norm_claim(record["claim"]) for record in train_records}
    docs = independent.DOCS
    pairs = independent.PAIRS
    overlapping = [pair for pair in pairs
                   if _norm_claim(pair[1]) in seen]
    unseen = [pair for pair in pairs if _norm_claim(pair[1]) not in seen]
    return {"independent44_seen": (docs, overlapping),
            "independent44_unseen": (docs, unseen)}


def synthetic_groups(data_path: Path, split: str = "test") -> dict[str, tuple[dict, list[tuple]]]:
    records = load_synthetic(data_path, split)
    docs = {record["doc_id"]: record["premise"] for record in records}
    pairs = [(record["doc_id"], record["claim"], record["label"],
              record["category"]) for record in records]
    return {f"synthetic_{split}": (docs, pairs)}


def real_groups(atoms_path: Path) -> dict[str, tuple[dict, list[tuple]]]:
    """真实语料测试对（正例仍是引文复制，只重点看负例拒绝）。"""
    if not atoms_path.exists():
        return {}
    from benchmarks import evidence_verification_eval as evidence

    atoms = [json.loads(line) for line in
             atoms_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    _, test_pairs = evidence.build_pairs(atoms)
    docs = {}
    pairs = []
    for index, pair in enumerate(test_pairs):
        doc_id = f"real_{index}"
        docs[doc_id] = pair.quote
        pairs.append((doc_id, pair.statement, pair.label, pair.mutation))
    return {"real_test53": (docs, pairs)}


def score_groups(model, tokenizer, groups: dict, *,
                 max_length: int) -> dict:
    result = {}
    for name, (docs, pairs) in groups.items():
        rows, latency = predict(model, tokenizer, docs, pairs,
                                max_length=max_length)
        metrics = base._metrics(rows)
        metrics["pairs"] = len(pairs)
        metrics["latency_per_batch_ms"] = latency
        result[name] = metrics
    return result


def _batched(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def predict(model, tokenizer, docs: dict, pairs: list[tuple], *,
            batch_size: int = 8, max_length: int = 256) -> tuple[list[dict], float]:
    import torch

    model.eval()
    rows = []
    latencies = []
    with torch.inference_mode():
        for chunk in _batched(pairs, batch_size):
            premises = [docs[doc] for doc, *_ in chunk]
            claims = [claim for _, claim, *_ in chunk]
            encoded = tokenizer(premises, claims, truncation=True,
                                max_length=max_length, padding=True,
                                return_tensors="pt")
            begin = time.perf_counter()
            logits = model(**encoded).logits
            latencies.append((time.perf_counter() - begin) * 1000)
            probs = torch.softmax(logits, dim=-1)
            entail = probs[:, LABEL_MAP["entailment"]]
            contradiction = probs[:, LABEL_MAP["contradiction"]]
            for index, (_, claim, label, category) in enumerate(chunk):
                rows.append({
                    "claim": claim, "label": label, "category": category,
                    "pred": int(float(entail[index])
                                >= float(contradiction[index])),
                    "entail_prob": round(float(entail[index]), 4),
                })
    return rows, round(sum(latencies) / len(latencies), 1) if latencies else 0.0


def score(model, tokenizer, *, max_length: int) -> dict:
    result = {}
    for name, (docs, pairs) in eval_sets().items():
        rows, latency = predict(model, tokenizer, docs, pairs,
                                max_length=max_length)
        metrics = base._metrics(rows)
        metrics["latency_per_batch_ms"] = latency
        result[name] = metrics
    return result


def train_probe(train_path: Path, adapter_dir: Path, *, steps: int,
                batch_size: int, lr: float, threads: int,
                max_length: int, seed: int) -> dict:
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import (AutoModelForSequenceClassification,
                              AutoTokenizer)

    torch.manual_seed(seed)
    random.seed(seed)
    torch.set_num_threads(max(1, threads))
    records = load_synthetic(train_path, "train")
    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_NAME, cache_dir=str(adapter_dir.parent.parent),
        local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        MODEL_NAME, cache_dir=str(adapter_dir.parent.parent),
        local_files_only=True)
    config = LoraConfig(
        task_type="SEQ_CLS", r=8, lora_alpha=16, lora_dropout=0.05,
        target_modules=["query_proj", "value_proj"], bias="none")
    model = get_peft_model(model, config)
    model.train()
    trainable = [param for param in model.parameters() if param.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=lr, weight_decay=0.01)
    losses = []
    started = time.perf_counter()
    step = 0
    epoch = 0
    while step < steps:
        epoch += 1
        random.shuffle(records)
        for chunk in _batched(records, batch_size):
            if step >= steps:
                break
            premises = [record["premise"] for record in chunk]
            claims = [record["claim"] for record in chunk]
            labels = torch.tensor([
                LABEL_MAP["entailment"] if record["label"] == 1
                else LABEL_MAP["contradiction"] for record in chunk])
            encoded = tokenizer(premises, claims, truncation=True,
                                max_length=max_length, padding=True,
                                return_tensors="pt")
            outputs = model(**encoded)
            loss = torch.nn.functional.cross_entropy(outputs.logits, labels)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(trainable, 1.0)
            optimizer.step()
            optimizer.zero_grad()
            losses.append(round(float(loss), 4))
            step += 1
    adapter_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(adapter_dir))
    return {"steps": step, "epochs": epoch, "seconds": round(
        time.perf_counter() - started, 1), "loss_first": losses[:10],
        "loss_last": losses[-10:], "adapter_dir": str(adapter_dir),
        "trainable_params": sum(param.numel() for param in trainable)}


def _report(path: Path, result: dict) -> None:
    base_scores = result["baseline"]
    tuned = result.get("tuned") or {}
    lines = [
        "# mDeBERTa LoRA 探针（合成数据，Phase C）",
        "",
        f"- 训练集：合成 train（模板数据）；步数 {result['train']['steps']}，"
        f"batch {result['config']['batch_size']}，lr {result['config']['lr']}；",
        f"- 适配器：`{result['train']['adapter_dir']}`（仅本地，不提交）；",
        f"- 训练耗时：{result['train']['seconds']} s；可训练参数："
        f"{result['train']['trainable_params']}；",
        "- 评测集是 AI 撰写/后补诊断集，不是人工 Gold；",
        "",
        "## 结果",
        "",
        "| 集合 | 基线 Accuracy | 基线 F1 | 微调 Accuracy | 微调 F1 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name in ("controlled24", "semantic17", "independent44"):
        left = base_scores.get(name, {})
        right = tuned.get(name, {}) if tuned else {}
        lines.append(
            f"| {name} | {left.get('accuracy')} | {left.get('f1')} | "
            f"{right.get('accuracy', '—')} | {right.get('f1', '—')} |")
    overlap = result.get("overlap") or {}
    if overlap:
        seen = overlap["baseline"].get("independent44_seen", {})
        unseen = overlap["baseline"].get("independent44_unseen", {})
        lines.extend([
            "",
            "## 模板重合审计",
            "",
            f"- 独立 44 条中，与合成训练集**句式重合**（去数字/标点）"
            f"{seen.get('pairs', 0)} 条，未重合 {unseen.get('pairs', 0)} 条；",
            "- 只有未重合子集能反映跨模板泛化；重合子集可能被记忆抬高。",
            "",
            "| 子集 | 条数 | 基线 Acc | 基线 Precision | 微调 Acc | 微调 Precision |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ])
        for key, label in (("independent44_seen", "重合"),
                           ("independent44_unseen", "未重合")):
            left = overlap["baseline"].get(key, {})
            right = overlap["tuned"].get(key, {})
            lines.append(
                f"| {label} | {left.get('pairs')} | {left.get('accuracy')} | "
                f"{left.get('precision')} | {right.get('accuracy', '—')} | "
                f"{right.get('precision', '—')} |")
        synthetic_test = overlap["baseline"].get("synthetic_test")
        if synthetic_test:
            synthetic_tuned = overlap["tuned"].get("synthetic_test", {})
            lines.extend([
                "",
                "## 合成留出集（test，文档级隔离）",
                "",
                "| 方案 | 条数 | Accuracy | Precision | Recall | F1 |",
                "| --- | ---: | ---: | ---: | ---: | ---: |",
                f"| 基线 | {synthetic_test.get('pairs')} | "
                f"{synthetic_test.get('accuracy')} | "
                f"{synthetic_test.get('precision')} | "
                f"{synthetic_test.get('recall')} | {synthetic_test.get('f1')} |",
                f"| 微调 | {synthetic_tuned.get('pairs', '—')} | "
                f"{synthetic_tuned.get('accuracy', '—')} | "
                f"{synthetic_tuned.get('precision', '—')} | "
                f"{synthetic_tuned.get('recall', '—')} | "
                f"{synthetic_tuned.get('f1', '—')} |",
                "",
                "合成 test 与 train 共享模板、不同文档；提升只能说明学会了模板，"
                "不能替代真实语料的跨模板结论。",
            ])
        real = overlap["baseline"].get("real_test53")
        if real:
            real_tuned = overlap["tuned"].get("real_test53", {})
            lines.extend([
                "",
                "## 真实语料迁移（测试 53 对）",
                "",
                "正例仍是引文复制（构造偏差），因此只看负例误支持与整体方向。",
                "",
                "| 方案 | Accuracy | Precision | Recall | 误支持（FP） |",
                "| --- | ---: | ---: | ---: | ---: |",
                f"| 基线 | {real.get('accuracy')} | {real.get('precision')} | "
                f"{real.get('recall')} | {real.get('fp')} |",
                f"| 微调 | {real_tuned.get('accuracy', '—')} | "
                f"{real_tuned.get('precision', '—')} | "
                f"{real_tuned.get('recall', '—')} | {real_tuned.get('fp')} |",
            ])
    lines.extend([
        "",
        "## 说明",
        "",
        "- 探针只训练固定步数，目的是判断方向，不是完整训练；",
        "- 合成训练集语言重复，若未重合子集没有提升，说明模板微调不能替代真实数据；",
        "- 无论结果如何，生产接入仍需人工 Gold 与独立测试集。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NLI LoRA 探针")
    parser.add_argument("--data", default="D:/ShiyuanData/evals/synthetic_v0_7")
    parser.add_argument("--models", default="D:/ShiyuanData/models")
    parser.add_argument("--adapter",
                        default="D:/ShiyuanData/models/adapters/shiyuan_nli_synth_probe")
    parser.add_argument("--steps", type=int, default=100)
    parser.add_argument("--batch", type=int, default=4)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--eval-only", action="store_true",
                        help="不训练，直接用已有适配器做评测")
    parser.add_argument("--real-atoms",
                        default="D:/ShiyuanData/evals/gold_atoms_dev.jsonl")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)

    import torch
    from peft import PeftModel
    from transformers import (AutoModelForSequenceClassification,
                              AutoTokenizer)

    torch.set_num_threads(max(1, args.threads))
    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_NAME, cache_dir=args.models, local_files_only=True)
    baseline_model = AutoModelForSequenceClassification.from_pretrained(
        MODEL_NAME, cache_dir=args.models, local_files_only=True)
    baseline = score(baseline_model, tokenizer, max_length=args.max_length)
    groups = overlap_groups(load_synthetic(Path(args.data), "train"))
    groups.update(synthetic_groups(Path(args.data), "test"))
    groups.update(real_groups(Path(args.real_atoms)))
    baseline_overlap = score_groups(baseline_model, tokenizer, groups,
                                    max_length=args.max_length)
    del baseline_model

    if args.eval_only:
        previous = {}
        if args.json and Path(args.json).exists():
            previous = json.loads(Path(args.json).read_text(encoding="utf-8"))
        train_info = previous.get("train") or {
            "steps": 0, "epochs": 0, "seconds": 0, "loss_first": [],
            "loss_last": [], "adapter_dir": args.adapter,
            "trainable_params": 0}
    else:
        train_info = train_probe(Path(args.data), Path(args.adapter),
                                 steps=args.steps, batch_size=args.batch,
                                 lr=args.lr, threads=args.threads,
                                 max_length=args.max_length, seed=args.seed)

    tuned_model = AutoModelForSequenceClassification.from_pretrained(
        MODEL_NAME, cache_dir=args.models, local_files_only=True)
    tuned_model = PeftModel.from_pretrained(tuned_model, args.adapter)
    tuned = score(tuned_model, tokenizer, max_length=args.max_length)
    tuned_overlap = score_groups(tuned_model, tokenizer, groups,
                                 max_length=args.max_length)

    result = {
        "config": {"steps": args.steps, "batch_size": args.batch,
                   "lr": args.lr, "threads": args.threads,
                   "max_length": args.max_length, "seed": args.seed},
        "train": train_info,
        "baseline": baseline,
        "tuned": tuned,
        "overlap": {"baseline": baseline_overlap, "tuned": tuned_overlap},
    }
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _report(Path(args.report), result)
    print(json.dumps({
        "train": {key: train_info[key] for key in
                  ("steps", "epochs", "seconds", "trainable_params")},
        "baseline": baseline,
        "tuned": tuned,
        "overlap": {"baseline": baseline_overlap, "tuned": tuned_overlap},
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
