"""DeepSeek 复核的解析与落盘（不访问网络）。"""

import json

from benchmarks import deepseek_review as review


def test_parse_array_accepts_fenced_json():
    text = '```json\n[{"id":"rev_001","label":1,"reason":"一致"}]\n```'
    parsed = review._parse_array(text)
    assert parsed == [{"id": "rev_001", "label": 1, "reason": "一致"}]


def test_write_results_marks_llm_verified(tmp_path):
    rows = [{"id": "rev_001", "source": "independent", "category": "supported",
             "premise": "原文", "claim": "陈述", "proposed_label": "1",
             "reviewer_label": "", "reviewer_note": ""}]
    results = {"rev_001": {"label": 0, "reason": "模型判不支持"}}
    manifest = review.write_results(rows, results, {}, tmp_path, "test-model")
    assert manifest["completed"] == 1
    assert manifest["disagreements"] == 1
    assert manifest["annotation_status"] == "llm_verified"
    assert manifest["human_gold"] is False
    merged = [json.loads(line) for line in
              (tmp_path / "reviewed_deepseek.jsonl").read_text(
                  encoding="utf-8").splitlines()]
    assert merged[0]["label"] == 0
    assert merged[0]["annotator"] == "test-model"
