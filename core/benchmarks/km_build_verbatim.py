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
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _norm(text: str) -> str:
    return PUNCT.sub("", text or "")


def _mutate_number(claim: str) -> str | None:
    """把 claim 中第一个数字 +1，用于构造“同句近复制”的 contradicted 对照。"""
    match = NUMBER.search(claim)
    if match is None:
        return None
    try:
        number = float(match.group(0).replace(",", ""))
    except ValueError:
        return None
    replacement = (str(int(number + 1)) if number.is_integer()
                   else str(round(number + 1, 4)))
    changed = claim[:match.start()] + replacement + claim[match.end():]
    return changed if changed != claim else None


def _sort_key(record: dict) -> str:
    return hashlib.sha1(str(record["id"]).encode("utf-8")).hexdigest()


def convert(records: list[dict], limits: dict[str, int],
            paired_contradicted: bool = False, require_pair: bool = False
            ) -> tuple[list[dict], dict]:
    """按语言限量抽取 direct_support，转成 verifier 逐字支持样本。

    `paired_contradicted=True` 时，对每个含数字的正例再生成一条“只改一个数字”的
    contradicted 对照，避免单向增加 supported 造成先验偏移。
    """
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
        stats[language] = {"available": len(rows), "picked": len(picked),
                           "supported": 0, "contradicted": 0}
        for record in picked:
            base = {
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
            }
            changed = (_mutate_number(record["claim"])
                       if paired_contradicted else None)
            if require_pair and changed is None:
                continue
            output.append({"id": "verb_" + str(record["id"]), **base})
            stats[language]["supported"] += 1
            if changed is None:
                continue
            output.append({
                "id": "verbc_" + str(record["id"]),
                **{**base, "claim": changed, "label": "contradicted",
                   "notes": "verbatim_mutation:number"},
            })
            stats[language]["contradicted"] += 1
    return output, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构造逐字支持的 Verifier 训练样本")
    parser.add_argument("--aligner",
                        default="D:/ShiyuanData/evals/km_v0_1/aligner_qa.jsonl")
    parser.add_argument("--base",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--limit-zh", type=int, default=1000)
    parser.add_argument("--limit-en", type=int, default=400)
    parser.add_argument("--paired-contradicted", action="store_true",
                        help="为含数字的正例生成同句改数字的 contradicted 对照")
    parser.add_argument("--require-pair", action="store_true",
                        help="只保留能生成 contradicted 对照的正例，保证等量")
    parser.add_argument("--out",
                        default="D:/ShiyuanData/evals/km_v0_1/verbatim_support.jsonl")
    parser.add_argument("--merged-out", default="")
    args = parser.parse_args(argv)
    rows = [json.loads(line) for line in
            Path(args.aligner).read_text(encoding="utf-8").splitlines()
            if line.strip()]
    records, stats = convert(rows, {"zh": args.limit_zh, "en": args.limit_en},
                             paired_contradicted=args.paired_contradicted,
                             require_pair=args.require_pair)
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
