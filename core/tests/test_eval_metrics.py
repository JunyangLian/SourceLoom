from __future__ import annotations

import json

import pytest

from benchmarks import eval_metrics, retrieval_eval


def _item(name: str, *, page=None, snippet="", family_versions=None) -> dict:
    entry = {"name": name, "path": f"C:/资料/{name}", "snippet": snippet,
             "page": page, "range": None}
    if family_versions:
        entry["family_versions"] = family_versions
    return entry


def test_hit_and_recall_differ_for_multi_target_questions():
    items = [_item("无关.md"), _item("甲.md"), _item("乙.md")]
    gold = ["甲.md", "乙.md"]

    assert eval_metrics.hit_at(items, gold, 1) == 0.0
    assert eval_metrics.hit_at(items, gold, 3) == 1.0
    assert eval_metrics.recall_at(items, gold, 1) == 0.0
    assert eval_metrics.recall_at(items, gold, 2) == 0.5
    assert eval_metrics.recall_at(items, gold, 3) == 1.0


def test_family_versions_count_as_visible_evidence():
    representative = _item("论文终稿.md", family_versions=[{"name": "论文初稿.md",
                                                            "path": "C:/资料/论文初稿.md"}])
    assert eval_metrics.asset_rank([representative], "论文初稿.md") == 1


def test_evidence_recall_requires_page_or_quote_match():
    items = [_item("报告.md", page=2, snippet="样本量为 42。")]
    evidence = [
        {"asset": "报告.md", "page": 2},
        {"asset": "报告.md", "page": 5},
        {"asset": "报告.md", "quote": "样本量为 42"},
    ]
    ranks = eval_metrics.evidence_ranks(items, evidence)
    assert ranks == [1, 0, 1]
    assert eval_metrics.evidence_recall_at(items, evidence, 10) == pytest.approx(2 / 3)
    assert eval_metrics.all_evidence_at(items, evidence, 10) == 0.0


def test_fact_coverage_uses_matched_snippets():
    items = [_item("报告.md", snippet="样本量为 42，共 3 组。")]
    assert eval_metrics.fact_coverage(
        items, ["报告.md"], ["42", "3", "99"], 10) == pytest.approx(2 / 3)
    assert eval_metrics.fact_coverage(items, ["报告.md"], [], 10) is None


def test_evaluate_items_reports_none_for_missing_annotations():
    result = eval_metrics.evaluate_items(
        {"query": "样本量", "expect": ["报告.md"]},
        [_item("报告.md", snippet="样本量 42")], 10)
    assert result["rank"] == 1
    assert result["hit@1"] == 1.0
    assert result["evidence_recall@10"] is None
    assert result["fact_coverage"] is None


def test_annotation_queue_marks_records_pending(tmp_path):
    from shiyuan import db, indexer, scanner, store
    from benchmarks import annotation_queue

    root = tmp_path / "资料"
    root.mkdir()
    (root / "记录.md").write_text("样本量 42，实验分三组。\n" * 20, encoding="utf-8")
    conn = db.connect(tmp_path / "queue.db")
    try:
        db.init_db(conn)
        source = store.add_source(conn, root)
        scanner.scan_source(conn, source["source_id"])
        indexer.index_pending(conn, source["source_id"])
    finally:
        conn.close()

    out = tmp_path / "queue.jsonl"
    summary = annotation_queue.build(tmp_path / "queue.db", out)

    records = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert summary["records"] == len(records)
    assert all(record["annotation_status"] == "pending" for record in records)
    assert sum(1 for record in records
               if record["question_type"] == "no_answer") == 20
    assert all(record["gold_assets"] for record in records
               if record["question_type"] != "no_answer")
    filled = [record for record in records if record["gold_assets"]]
    assert filled and filled[0]["gold_evidence"][0]["asset"].endswith("记录.md")


def test_load_dataset_accepts_real_world_schema(tmp_path):
    path = tmp_path / "real.jsonl"
    path.write_text("\n".join([
        json.dumps({"question_id": "real_001", "query": "样本量是多少",
                    "question_type": "fact_lookup", "gold_assets": ["报告.md"],
                    "gold_evidence": [{"asset": "报告.md", "page": 1}],
                    "required_facts": ["42"], "annotation_status": "verified"},
                   ensure_ascii=False),
        json.dumps({"question_id": "real_002", "query": "火星土壤成分",
                    "question_type": "no_answer", "answerable": False,
                    "annotation_status": "verified"}, ensure_ascii=False),
    ]), encoding="utf-8")

    items = retrieval_eval.load_dataset(path)
    assert [item["id"] for item in items] == ["real_001", "real_002"]
    assert items[0]["type"] == "fact_lookup"
    assert items[0]["source"] == "verified"
    assert items[1]["answerable"] is False

    broken = tmp_path / "broken.jsonl"
    broken.write_text(json.dumps({"query": "缺少标注"}), encoding="utf-8")
    with pytest.raises(SystemExit):
        retrieval_eval.load_dataset(broken)
