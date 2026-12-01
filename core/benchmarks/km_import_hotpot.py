"""从 HotpotQA（CC BY-SA 4.0）构造 Aligner 的 partial_support 样本。

多跳 Bridge 问题有两条 supporting fact。只包含桥接实体、不含最终答案的那一条，
视为“部分支持”：它只满足问题约束的一部分。标签来源是 HotpotQA 的人工
supporting_facts 加确定性规则，记为 `rule_verified`，不冒充人工 Gold。

- 只使用 `type == "bridge"` 且至少两条 supporting fact 的样本；
- 答案必须只出现在其中一条 fact 句子里；取另一条不含答案的句子作为 claim；
- claim 超长（默认 320 字符）则丢弃；
- 按问题 id 的哈希切 80% train / 20% development，同一问题不会跨 split；
- 可选用 `--base` 过滤：与 base 的 dev/frozen/out_of_domain 文本重叠的 train
  样本会被丢弃，避免新数据把泄漏带进训练集。

本地只读，不上传数据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset, km_leak_check  # noqa: E402

LICENSE = "CC-BY-SA-4.0"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _facts(row: dict) -> list[tuple[str, str]] | None:
    supporting = row.get("supporting_facts") or {}
    titles = supporting.get("title") or []
    sent_ids = supporting.get("sent_id") or []
    context = row.get("context") or {}
    ctx_titles = context.get("title") or []
    ctx_sents = context.get("sentences") or []
    if len(titles) < 2 or len(titles) != len(sent_ids):
        return None
    facts = []
    for title, sent_id in zip(titles, sent_ids):
        try:
            index = ctx_titles.index(title)
            sentence = ctx_sents[index][int(sent_id)]
        except (ValueError, IndexError, TypeError):
            return None
        facts.append((str(title), str(sentence)))
    return facts


def convert(row: dict, *, max_claim: int = 320,
            split: str | None = None) -> dict | None:
    if str(row.get("type")) != "bridge":
        return None
    facts = _facts(row)
    if not facts or len({title for title, _ in facts}) < 2:
        return None
    answer = _norm(row.get("answer"))
    if not answer:
        return None
    hits = [index for index, (_, sentence) in enumerate(facts)
            if answer in _norm(sentence)]
    if len(hits) != 1:
        return None
    claim = next((sentence for index, (_, sentence) in enumerate(facts)
                  if index != hits[0] and 0 < len(sentence) <= max_claim), None)
    if not claim:
        return None
    question = str(row.get("question") or "").strip()
    qid = str(row.get("id") or "")
    if not question or not qid:
        return None
    premise = " ".join(sentence for _, sentence in facts)
    return {
        "id": f"hotpot_{qid}",
        "task": "aligner",
        "language": "en",
        "domain": "hotpot",
        "doc_id": f"hotpot_{qid}",
        "family_id": f"hotpot_{qid}",
        "source": "hotpot",
        "license": LICENSE,
        "split": split or split_of(qid),
        "premise": premise,
        "claim": claim,
        "query": question,
        "label": "partial_support",
        "provenance": "rule_verified",
        "annotator": "hotpot_rules",
        "notes": "bridge_supporting_fact_without_answer",
        "augmented": False,
        "parent_id": "",
    }


def split_of(qid: str, *, mod: int = 5) -> str:
    digest = hashlib.sha1(str(qid).encode("utf-8")).hexdigest()
    return "development" if int(digest[:8], 16) % mod == 0 else "train"


def component_roots(rows: list[dict]) -> dict[str, str]:
    """按共享 supporting 段落标题把问题合并成连通分量，返回 qid→根。"""
    eligible = {}
    by_title: dict[str, list[str]] = {}
    for row in rows:
        if str(row.get("type")) != "bridge":
            continue
        facts = _facts(row)
        if not facts or len({title for title, _ in facts}) < 2:
            continue
        qid = str(row.get("id") or "")
        if not qid:
            continue
        eligible[qid] = qid
        for title in {title for title, _ in facts}:
            by_title.setdefault(title, []).append(qid)

    def find(value: str) -> str:
        while eligible[value] != value:
            eligible[value] = eligible[eligible[value]]
            value = eligible[value]
        return value

    for ids in by_title.values():
        for other in ids[1:]:
            left, right = find(ids[0]), find(other)
            if left != right:
                eligible[right] = left
    return {qid: find(qid) for qid in eligible}


def build(rows: list[dict], *, max_claim: int = 320) -> tuple[list[dict], dict]:
    roots = component_roots(rows)
    records = []
    stats = Counter()
    for row in rows:
        stats["rows"] += 1
        if str(row.get("type")) != "bridge":
            stats["skip_not_bridge"] += 1
            continue
        facts = _facts(row)
        if not facts:
            stats["skip_bad_facts"] += 1
            continue
        answer = _norm(row.get("answer"))
        hits = sum(1 for _, sentence in facts if answer and answer in _norm(sentence))
        if hits != 1:
            stats[f"skip_answer_hits_{hits}"] += 1
            continue
        qid = str(row.get("id") or "")
        split = split_of(roots.get(qid, qid))
        record = convert(row, max_claim=max_claim, split=split)
        if record is None:
            stats["skip_claim"] += 1
            continue
        records.append(record)
        stats[f"split_{record['split']}"] += 1
    return records, dict(stats)


def _pool(records: list[dict], size: int) -> set[bytes]:
    pool: set[bytes] = set()
    for record in records:
        if record.get("split") in {"development", "frozen_test",
                                   "out_of_domain_test"}:
            pool |= km_leak_check.row_shingles(record, size)
    return pool


def filter_overlap(records: list[dict], base: list[dict], *,
                   size: int = 40) -> tuple[list[dict], list[dict]]:
    """丢弃与 base 的 dev/frozen/out_of_domain 文本重叠的 train 样本。"""
    pool = _pool(base, size)
    kept, dropped = [], []
    for record in records:
        shared = km_leak_check.row_shingles(record, size) & pool
        if shared:
            dropped.append({"id": record["id"],
                            "shared_shingles": len(shared)})
        else:
            kept.append(record)
    return kept, dropped


def filter_train_dev_overlap(train: list[dict], dev: list[dict], *,
                             size: int = 40) -> tuple[list[dict], list[dict]]:
    """丢弃与 Hotpot dev 文本重叠的 train 样本，避免同段落跨 split 泄漏。"""
    pool: set[bytes] = set()
    for record in dev:
        pool |= km_leak_check.row_shingles(record, size)
    kept, dropped = [], []
    for record in train:
        shared = km_leak_check.row_shingles(record, size) & pool
        if shared:
            dropped.append({"id": record["id"],
                            "shared_shingles": len(shared)})
        else:
            kept.append(record)
    return kept, dropped


def sample_train(records: list[dict], limit: int) -> list[dict]:
    """按 id 哈希确定性抽取 limit 条训练样本（0 表示不限制）。"""
    if limit <= 0 or limit >= len(records):
        return records
    ordered = sorted(records, key=lambda item: hashlib.sha1(
        str(item["id"]).encode("utf-8")).hexdigest())
    return ordered[:limit]


def import_rows(source: Path, *, train_out: Path, dev_out: Path,
                base: Path | None = None, merged_out: Path | None = None,
                max_claim: int = 320, size: int = 40,
                sample_train_limit: int = 0) -> dict:
    rows = [json.loads(line) for line in
            source.read_text(encoding="utf-8").splitlines() if line.strip()]
    records, stats = build(rows, max_claim=max_claim)
    base_records = km_dataset.load(base) if base else []
    if base_records:
        records, dropped = filter_overlap(records, base_records, size=size)
        stats["dropped_overlap"] = len(dropped)
        stats["dropped_ids"] = [item["id"] for item in dropped[:20]]
    train = [record for record in records if record["split"] == "train"]
    dev = [record for record in records if record["split"] == "development"]
    train, dropped = filter_train_dev_overlap(train, dev, size=size)
    stats["dropped_train_dev_overlap"] = len(dropped)
    stats["dropped_train_dev_ids"] = [item["id"] for item in dropped[:20]]
    if sample_train_limit:
        train = sample_train(train, sample_train_limit)
        stats["sampled_train"] = len(train)
    for record in train + dev:
        errors = km_dataset.validate_record(record)
        if errors:
            raise SystemExit(f"{record['id']}: {errors}")
    for path, items in ((train_out, train), (dev_out, dev)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                                  for record in items) + "\n",
                        encoding="utf-8")
    summary = {"rows": len(train) + len(dev), "built": len(records),
               "train": len(train), "dev": len(dev),
               "stats": stats, "license": LICENSE,
               "train_out": str(train_out), "dev_out": str(dev_out)}
    if base_records and merged_out:
        merged = base_records + train
        merged_out.parent.mkdir(parents=True, exist_ok=True)
        merged_out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                                        for record in merged) + "\n",
                              encoding="utf-8")
        summary["merged"] = {"path": str(merged_out), "rows": len(merged)}
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HotpotQA → partial_support")
    parser.add_argument("--source", required=True,
                        help="hotpot_dev_distractor.jsonl")
    parser.add_argument("--train-out", required=True)
    parser.add_argument("--dev-out", required=True)
    parser.add_argument("--max-claim", type=int, default=320)
    parser.add_argument("--size", type=int, default=40)
    parser.add_argument("--base", default="")
    parser.add_argument("--merged-out", default="")
    parser.add_argument("--sample-train", type=int, default=0,
                        help="只保留 N 条 train 样本；0 表示全部")
    args = parser.parse_args(argv)
    print(json.dumps(import_rows(
        Path(args.source), train_out=Path(args.train_out),
        dev_out=Path(args.dev_out),
        base=Path(args.base) if args.base else None,
        merged_out=Path(args.merged_out) if args.merged_out else None,
        max_claim=args.max_claim, size=args.size,
        sample_train_limit=args.sample_train),
        ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
