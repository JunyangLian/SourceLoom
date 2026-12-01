"""QA → Aligner 规则标注（不访问网络）。"""

from benchmarks import km_dataset
from benchmarks import km_import_qa_aligner as aligner

CONTEXT = "张三于1990年出生。他1995年进入北京大学。2001年获得博士学位。"


def _row(context=CONTEXT, question="张三什么时候获得博士学位？",
         answer="2001年", start=None):
    if start is None:
        start = context.find(answer)
    return {"id": "q1", "context": context, "question": question,
            "answers": {"text": [answer], "answer_start": [start]}}


def test_sentences_split_chinese_and_english():
    assert len(aligner.sentences(CONTEXT, "zh")) == 3
    english = "Ada was born in 1815. She worked with Babbage."
    assert len(aligner.sentences(english, "en")) == 2


def test_direct_related_and_mismatch_records():
    row = _row(question="2001年谁获得博士学位？", answer="博士学位",
               start=CONTEXT.find("博士学位"))
    records = aligner.build_records(
        row, language="zh", domain="cmrc2018", split="train", index=0)
    labels = [record["label"] for record in records]
    assert labels == ["direct_support", "constraint_mismatch", "related_only"]
    direct = records[0]
    assert direct["claim"] == "2001年获得博士学位。"
    mismatch = records[1]
    assert "2002年" in mismatch["claim"]
    related = records[2]
    assert related["claim"] != direct["claim"]
    for record in records:
        assert km_dataset.validate_record(record) == []


def test_year_constraint_missing_becomes_partial():
    context = "张三获得博士学位。他1995年进入北京大学。"
    row = _row(context=context, question="2001年谁获得博士学位？",
               answer="张三", start=0)
    records = aligner.build_records(
        row, language="zh", domain="cmrc2018", split="train", index=1)
    assert records[0]["label"] == "partial_support"
    assert records[0]["claim"] == "张三获得博士学位。"


def test_unanswerable_row_is_related_only():
    row = {"id": "q2", "context": CONTEXT, "question": "李四在哪里工作？",
           "answers": {"text": [], "answer_start": []}}
    records = aligner.build_records(
        row, language="zh", domain="squad_v2", split="development", index=0)
    assert len(records) == 1
    assert records[0]["label"] == "related_only"
    assert km_dataset.validate_record(records[0]) == []


def test_invalid_answer_offset_returns_empty():
    row = _row(start=-5)
    assert aligner.build_records(
        row, language="zh", domain="cmrc2018", split="train", index=2) == []
