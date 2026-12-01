"""导入 HANS 作为 out_of_domain_test（MIT 许可证，人工构造标签）。

HANS（Heuristic Analysis for NLI Systems）是句法启发式对抗 NLI 集：
- 30,000 条，entailment / non-entailment 各 15,000；
- 标签由数据集作者按模板人工构造，记为 human_verified；
- 许可证：MIT（仓库 README 明确声明），允许商用与修改；
- 它不是 SourceLoom 专项人工 Gold，只用于领域外诊断。

映射：entailment→supported，non-entailment→insufficient。
HANS 只有二分类，non-entailment 不等价于“中立”，因此验收只看
`supported` 为正类的二分类 Precision / Recall，不把三分类指标当结论。

只读本地文件，不上传任何数据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks import km_dataset  # noqa: E402

LICENSE = "MIT"
LABEL_MAP = {"entailment": "supported", "non-entailment": "insufficient"}


def _order(row: dict) -> str:
    return hashlib.sha1(str(row.get("pairID")).encode("utf-8")).hexdigest()


def convert(row: dict, *, split: str = "out_of_domain_test",
            index: int = 0) -> dict | None:
    premise = str(row.get("sentence1") or "").strip()
    claim = str(row.get("sentence2") or "").strip()
    gold = str(row.get("gold_label") or "").strip()
    if not premise or not claim or gold not in LABEL_MAP:
        return None
    pair = str(row.get("pairID") or f"ex{index}")
    return {
        "id": f"hans_{pair}",
        "task": "verifier",
        "language": "en",
        "domain": "hans",
        "doc_id": f"hans_{pair}",
        "family_id": f"hans_{pair}",
        "source": "hans",
        "license": LICENSE,
        "split": split,
        "premise": premise,
        "claim": claim,
        "query": "",
        "label": LABEL_MAP[gold],
        "provenance": "human_verified",
        "annotator": "hans_authors",
        "notes": f"{row.get('heuristic', '')}:{row.get('subcase', '')}",
        "augmented": False,
        "parent_id": "",
    }


def stratified_sample(rows: list[dict], per_group: int = 100) -> list[dict]:
    """按（gold_label, heuristic）等量抽样，组内按 pairID 哈希排序，结果确定。"""
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in sorted(rows, key=_order):
        groups[(str(row.get("gold_label")), str(row.get("heuristic")))].append(row)
    picked: list[dict] = []
    for key in sorted(groups):
        picked.extend(groups[key][:per_group])
    return picked


def import_rows(source: Path, out: Path, *, per_group: int = 100,
                split: str = "out_of_domain_test",
                base: Path | None = None,
                merged_out: Path | None = None) -> dict:
    rows = [json.loads(line) for line in
            source.read_text(encoding="utf-8").splitlines() if line.strip()]
    chosen = stratified_sample(rows, per_group)
    records = []
    for index, row in enumerate(chosen):
        record = convert(row, split=split, index=index)
        if record is None:
            continue
        errors = km_dataset.validate_record(record)
        if errors:
            raise SystemExit(f"{record['id']}: {errors}")
        records.append(record)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    summary = {"rows": len(records), "license": LICENSE, "out": str(out),
               "split": split, "per_group": per_group}
    if base and merged_out:
        merged = km_dataset.load(base) + records
        merged_out.parent.mkdir(parents=True, exist_ok=True)
        merged_out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                                        for record in merged) + "\n",
                              encoding="utf-8")
        summary["merged"] = {"path": str(merged_out), "rows": len(merged)}
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导入 HANS 作为域外测试")
    parser.add_argument("--source", required=True,
                        help="heuristics_evaluation_set.jsonl")
    parser.add_argument("--out", required=True)
    parser.add_argument("--per-group", type=int, default=100,
                        help="每个（标签, 启发式）组抽多少条")
    parser.add_argument("--split", default="out_of_domain_test")
    parser.add_argument("--base", default="")
    parser.add_argument("--merged-out", default="")
    args = parser.parse_args(argv)
    print(json.dumps(import_rows(
        Path(args.source), Path(args.out), per_group=args.per_group,
        split=args.split,
        base=Path(args.base) if args.base else None,
        merged_out=Path(args.merged_out) if args.merged_out else None),
        ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
