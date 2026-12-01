"""人工复核队列的导出、校验与合并。"""

import csv
import json

from benchmarks import review_queue


def _synthetic(tmp_path, count=2):
    path = tmp_path / "dev.jsonl"
    rows = [{"id": f"syn_{index}", "doc_id": f"doc_{index}",
             "premise": f"原文 {index}", "claim": f"陈述 {index}",
             "label": index % 2, "category": "supported"}
            for index in range(count)]
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False)
                              for row in rows) + "\n", encoding="utf-8")
    return path


def test_build_rows_combines_sources_and_is_unfilled(tmp_path):
    rows = review_queue.build_rows(synthetic_path=_synthetic(tmp_path), sample=2)
    assert len(rows) == 46
    assert {row["source"] for row in rows} == {"independent", "synthetic"}
    assert all(row["reviewer_label"] == "" for row in rows)
    assert len({row["id"] for row in rows}) == 46


def test_check_and_merge_after_partial_review(tmp_path):
    target = tmp_path / "queue"
    rows = review_queue.build_rows(synthetic_path=_synthetic(tmp_path), sample=2)
    manifest = review_queue.write_queue(target, rows)
    assert manifest["rows"] == 46

    before = review_queue.check_queue(target)
    assert before["completed"] == 0
    assert before["sha256_matches"]

    path = target / "claims_review.csv"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reviewed = list(csv.DictReader(handle))
    for row in reviewed[:3]:
        row["reviewer_label"] = str(1 - int(row["proposed_label"]))
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=review_queue.FIELDS)
        writer.writeheader()
        writer.writerows(reviewed)

    after = review_queue.check_queue(target)
    assert after["completed"] == 3
    assert after["remaining"] == 43
    assert after["disagreements_with_proposed"] == 3

    renamed = target / "claims_review_deepseek.csv"
    path.rename(renamed)
    custom = review_queue.check_queue(target, "claims_review_deepseek.csv")
    assert custom["completed"] == 3
    assert custom["sha256_matches"]

    merged = tmp_path / "reviewed.jsonl"
    result = review_queue.merge_queue(target, merged,
                                      "claims_review_deepseek.csv")
    assert result["written"] == 3
    labels = [json.loads(line)["label"] for line in
              merged.read_text(encoding="utf-8").splitlines()]
    assert labels == [0, 0, 0]
