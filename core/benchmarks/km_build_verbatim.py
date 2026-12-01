"""从公开 QA 对齐数据构造“逐字支持”的 Verifier 训练样本（只进 train）。

动机：现有 zhwiki claim 里，supported 全是改写、contradicted 是“保留原句只改一个事实”的
近复制。模型因此可能学到“高相似 = contradicted”的捷径，导致真实证据里的逐字陈述
（claim 是 passage 的子串）被判为 contradicted。

做法：取 CMRC2018 / SQuAD2 的 direct_support 训练记录，把 `premise`（上下文窗口）
作为证据、`claim`（包含答案的原句）作为陈述，标签 supported；claim 必须是 premise 的
归一化子串，否则丢弃。样本记为 `rule_verified`、`augmented=True`，只用于训练。

用法：
    python -m benchmarks.km_build_verbatim --merged-out D:/.../km_v0_1_verb.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset  # noqa: E402

PUNCT = re.compile(r"[\s，。；：、！？,.;:!?·—…\"'“”‘’（）()《》【】]")


def _norm(text: str) -> str:
    return PUNCT.sub("", text or "")


def _sort_key(record: dict) -> str:
    return hashlib.sha1(str(record["id"]).encode("utf-8")).hexdigest()


def convert(records: list[dict], limits: dict[str, int]) -> tuple[list[dict], dict]:
    """按语言限量抽取 direct_support，转成 verifier 逐字支持样本。"""
    buckets: dict[str, list[dict]] = {}
    for record in records:
        if (record.get("task") != "aligner" or record.get("split") != "train"
                or record.get("label") != "direct_support"):
            continue
        if not _norm(record.get("claim")) or _norm(record["claim"]) not in _norm(
                record.get("premise")):
            continue
        buckets.setdefault(record.get("language", ""), []).append(record)
    output: list[dict] = []
    stats: dict[str, dict[str, int]] = {}
    for language, rows in buckets.items():
        rows.sort(key=_sort_key)
        picked = rows[:limits.get(language, 0)]
        stats[language] = {"available": len(rows), "picked": len(picked)}
        for record in picked:
            output.append({
                "id": "verb_" + str(record["id"]),
                "task": "verifier",
                "language": record.get("language", ""),
                "domain": record.get("domain", ""),
                "doc_id": record.get("doc_id", ""),
                "family_id": record.get("family_id", ""),
                "source": "qa_verbatim",
                "license": record.get("license", ""),
                "split": "train",
                "premise": record["premise"],
                "claim": record["claim"],
                "query": "",
                "label": "supported",
                "provenance": "rule_verified",
                "annotator": "rule_verbatim_v0_1",
                "notes": "claim_is_substring",
                "augmented": True,
                "parent_id": record["id"],
            })
    return output, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构造逐字支持的 Verifier 训练样本")
    parser.add_argument("--aligner",
                        default="D:/ShiyuanData/evals/km_v0_1/aligner_qa.jsonl")
    parser.add_argument("--base",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--limit-zh", type=int, default=1000)
    parser.add_argument("--limit-en", type=int, default=400)
    parser.add_argument("--out",
                        default="D:/ShiyuanData/evals/km_v0_1/verbatim_support.jsonl")
    parser.add_argument("--merged-out", default="")
    args = parser.parse_args(argv)
    rows = [json.loads(line) for line in
            Path(args.aligner).read_text(encoding="utf-8").splitlines()
            if line.strip()]
    records, stats = convert(rows, {"zh": args.limit_zh, "en": args.limit_en})
    for record in records:
        errors = km_dataset.validate_record(record)
        if errors:
            raise SystemExit(f"{record['id']}: {errors}")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    summary = {"rows": len(records), "languages": stats, "out": str(out)}
    if args.merged_out:
        base = km_dataset.load(Path(args.base))
        merged = base + records
        target = Path(args.merged_out)
        target.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                                    for record in merged) + "\n",
                          encoding="utf-8")
        summary["merged"] = {"path": str(target), "rows": len(merged)}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
