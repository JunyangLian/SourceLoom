"""Offline rescore and review export. Preserve original model outputs and hide automatic scores from reviewers."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from benchmarks.agent_qa_eval import score_answer


def audit(data: dict, arm: str):
    results = []
    review = []
    for row in data[arm]["records"]:
        if row["unanswerable"]:
            continue
        pred, gold, question = row["pred_answer"], row["gold_answer"], row["question"]
        strict, relaxed = score_answer(pred, gold, question)
        results.append({"filename": row["filename"], "old": row["relaxed_ok"],
                        "literal": strict, "new": relaxed})
        review.append({"filename": row["filename"], "question": question,
                       "gold": gold, "response": pred, "answer_ok": "",
                       "evidence_ok": "", "reason": ""})
    return results, review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8-sig"))
    args.output.mkdir(parents=True, exist_ok=True)
    for arm in ("arm_gt", "arm_extracted"):
        if not data.get(arm):
            continue
        results, review = audit(data, arm)
        if not results:
            continue
        base = args.output / (args.input.stem + "_" + arm)
        base.with_suffix(".json").write_text(json.dumps(results, indent=2, ensure_ascii=False),
                                             encoding="utf-8")
        with base.with_suffix(".csv").open("w", newline="", encoding="utf-8-sig") as out:
            writer = csv.DictWriter(out, fieldnames=review[0])
            writer.writeheader()
            for row in review:
                writer.writerow({k: "'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v
                                 for k, v in row.items()})
        print(arm, "n", len(results), "old", sum(r["old"] for r in results),
              "new", sum(r["new"] for r in results))
        for r in results:
            if r["old"] != r["new"]:
                print(" ", r["filename"], r["old"], "->", r["new"])


if __name__ == "__main__":
    main()
