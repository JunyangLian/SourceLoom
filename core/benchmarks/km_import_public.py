"""导入公开许可的 NLI 数据到 KM v0.1 schema（流式，不落全量）。

数据源与许可证（来自 HuggingFace dataset card）：
- nyu-mll/multi_nli：CC BY 3.0
- stanfordnlp/snli：CC BY-SA 4.0
只用于研究/训练；分发模型时仍需处理署名与相同方式共享义务。

标签映射：0 entailment→supported；1 neutral→insufficient；
2 contradiction→contradicted。来源标签为人工标注，记为 human_verified。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from itertools import islice
from pathlib import Path

LABELS = {0: "supported", 1: "insufficient", 2: "contradicted"}
LICENSES = {"multi_nli": "CC-BY-3.0", "snli": "CC-BY-SA-4.0"}


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def convert(row: dict, *, dataset: str, split: str, index: int) -> dict | None:
    try:
        label = int(row.get("label"))
    except (TypeError, ValueError):
        return None
    if label not in LABELS:
        return None
    premise = str(row.get("premise") or "").strip()
    hypothesis = str(row.get("hypothesis") or "").strip()
    if not premise or not hypothesis:
        return None
    if dataset == "multi_nli":
        doc_id = str(row.get("pairID") or f"mnli_{index}")
        family_id = str(row.get("promptID") or doc_id)
    else:
        doc_id = f"snli_{_hash(premise)}"
        family_id = doc_id
    return {
        "id": f"{dataset}_{split}_{index:06d}",
        "task": "verifier",
        "language": "en",
        "domain": dataset,
        "doc_id": doc_id,
        "family_id": family_id,
        "source": dataset,
        "license": LICENSES[dataset],
        "split": split,
        "premise": premise,
        "claim": hypothesis,
        "query": "",
        "label": LABELS[label],
        "provenance": "human_verified",
        "annotator": dataset,
        "notes": "original dataset label",
        "augmented": False,
        "parent_id": "",
    }


def import_rows(dataset: str, source_split: str, limit: int,
                out_split: str, out: Path) -> dict:
    from datasets import load_dataset

    stream = load_dataset(dataset, split=source_split, streaming=True)
    records = []
    for index, row in enumerate(islice(stream, limit * 2)):
        record = convert(row, dataset=dataset, split=out_split, index=index)
        if record is not None:
            records.append(record)
        if len(records) >= limit:
            break
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    return {"dataset": dataset, "source_split": source_split,
            "out_split": out_split, "rows": len(records), "out": str(out),
            "license": LICENSES[dataset]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导入公开 NLI 数据")
    parser.add_argument("--dataset", choices=("multi_nli", "snli"),
                        required=True)
    parser.add_argument("--source-split", required=True)
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--out-split", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    print(json.dumps(import_rows(args.dataset, args.source_split,
                                 args.limit, args.out_split,
                                 Path(args.output)),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
