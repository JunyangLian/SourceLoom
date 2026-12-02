"""从 aligner 的 direct train 记录构造“数值冲突”hard negatives。

规则：query 与 claim 共享一个非年份数字（如 NGC 6231、69M、400 周年），把 claim 中
该数字 +1，标签改为 `constraint_mismatch`。标签只依赖 query+claim，可由规则判定，
记 `rule_verified`；`augmented=True`，只进 train。

年份冲突已由 `km_import_qa_aligner` 生成，这里排除 19xx/20xx，避免重复。
只读本地数据，不上传用户私人文件。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset  # noqa: E402

NUMBER = re.compile(r"\d+(?:\.\d+)?")
YEAR = re.compile(r"(?:19|20)\d{2}")


def _increment(token: str) -> str:
    value = Decimal(token) + 1
    if "." in token:
        places = len(token.split(".", 1)[1])
        return f"{value:.{places}f}"
    return str(int(value))


def conflict_record(record: dict) -> dict | None:
    """返回一条数值冲突记录；没有可用的非年份共享数字时返回 None。"""
    query = str(record.get("query") or "")
    claim = str(record.get("claim") or "")
    query_numbers = set(NUMBER.findall(query))
    claim_numbers = set(NUMBER.findall(claim))
    shared = sorted(query_numbers & claim_numbers, key=len, reverse=True)
    for token in shared:
        if YEAR.fullmatch(token):
            continue
        new_token = _increment(token)
        if new_token == token or new_token in claim or new_token in query:
            continue
        # 只替换独立数字 token，避免把 1936 里的 1 改成 2936。
        pattern = re.compile(rf"(?<![\d.]){re.escape(token)}(?![\d.])")
        changed, replaced = pattern.subn(new_token, claim, count=1)
        if not replaced:
            continue
        candidate = dict(record)
        candidate.update({
            "id": f"{record['id']}_numconflict",
            "claim": changed,
            "label": "constraint_mismatch",
            "provenance": "rule_verified",
            "annotator": "numeric_conflict_rules",
            "notes": f"number_conflict:{token}->{new_token}",
            "augmented": True,
            "parent_id": record["id"],
        })
        return candidate
    return None


def build(records: list[dict]) -> tuple[list[dict], dict]:
    conflicts = []
    stats = Counter()
    for record in records:
        stats["rows"] += 1
        if not (record.get("task") == "aligner"
                and record.get("split") == "train"
                and record.get("label") == "direct_support"):
            continue
        candidate = conflict_record(record)
        if candidate is None:
            stats["skip_no_number"] += 1
            continue
        errors = km_dataset.validate_record(candidate)
        if errors:
            stats["skip_invalid"] += 1
            continue
        conflicts.append(candidate)
        stats[f"language_{candidate['language']}"] += 1
    return conflicts, dict(stats)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构造数值冲突 hard negatives")
    parser.add_argument("--data", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    rows = km_dataset.load(Path(args.data))
    conflicts, stats = build(rows)
    merged = rows + conflicts
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in merged) + "\n", encoding="utf-8")
    summary = {"rows": len(rows), "conflicts": len(conflicts),
               "merged": len(merged), "stats": stats,
               "examples": [{"id": item["id"], "query": item.get("query", ""),
                             "claim": item["claim"][:120],
                             "notes": item.get("notes", "")}
                            for item in conflicts[:10]]}
    if args.report:
        path = Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# Aligner 数值冲突 hard negatives",
            "",
            f"- 原始 {summary['rows']} 条，新增 {summary['conflicts']} 条，"
            f"合并 {summary['merged']} 条；",
            f"- 跳过（无可用非年份共享数字）{stats.get('skip_no_number', 0)} 条；",
            "- 标签 `rule_verified`，`augmented=True`，只进 train；",
            "",
            "## 示例",
            "",
            "| id | 查询 | 候选句 | 冲突 |",
            "| --- | --- | --- | --- |",
        ]
        for item in summary["examples"]:
            lines.append(f"| {item['id']} | {item['query'][:40]} | "
                         f"{item['claim'][:60]} | {item['notes']} |")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
