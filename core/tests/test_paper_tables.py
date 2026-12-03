"""表格感知抽取的纯逻辑测试（不打开 PDF）。"""

from benchmarks import paper_pilot
from benchmarks import paper_tables as tables


def _table():
    return {
        "columns": ["Model", "Accuracy", "F1"],
        "rows": [
            ["Model", "Accuracy", "F1"],
            ["BERT", "91.2", "88.4"],
            ["OBS-VM", "23.0", "21.5"],
        ],
        "page": 3,
        "caption": "2",
    }


def test_header_and_linearize():
    table = _table()
    assert tables.header_index(table["rows"]) == 0
    assert tables.columns_of(table["rows"]) == ["Model", "Accuracy", "F1"]
    text = tables.linearize("2", table["rows"], 3)
    assert "Table 2" in text and "columns: Model | Accuracy | F1" in text
    assert "row: BERT | 91.2 | 88.4" in text


def test_lookup_by_metric_and_row_label():
    table = _table()
    hit = tables.lookup(table, metric="accuracy", model="BERT")
    assert hit["value"] == "91.2"
    assert hit["row_label"] == "BERT"
    assert tables.lookup(table, metric="f1", model="OBS-VM")["value"] == "21.5"
    assert tables.lookup(table, metric="bleu", model="BERT") is None
    assert tables.lookup(table, metric="accuracy", model="GPT") is None


def test_covers_value_ignores_commas():
    table = _table()
    assert tables.covers_value(table, "91.2")
    assert not tables.covers_value(table, "99.9")


def test_answer_from_candidates_prefers_anchor_overlap():
    question = {"type": "sample_size"}
    texts = [
        "We use 74,475 samples for training.",
        "Dstrong PERE contains 124,051 samples, from which we hold out 1,000.",
    ]
    answer = paper_pilot._answer_from_candidates(
        texts, question, "How many samples are used for dstrong pere contains samples?")
    assert answer == "124,051"
    # 没有锚点时保留更高名次
    assert paper_pilot._answer_from_candidates(
        texts, question, "How many samples?") == "74,475"


def test_metric_value_reads_before_and_after():
    assert paper_pilot._metric_value(
        "OBS-VM reaches 23.0% top-1 recognition accuracy.", "accuracy") == "23.0"
    assert paper_pilot._metric_value(
        "The model achieved 97.8% accuracy on the Shuffle Test.", "accuracy") == "97.8"
    assert paper_pilot._metric_value(
        "We report an accuracy of 91.2% on GLUE.", "accuracy") == "91.2"
    assert paper_pilot._metric_value("No numbers here for accuracy.", "accuracy") == ""
