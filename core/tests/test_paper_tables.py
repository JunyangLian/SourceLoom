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


def _cells(texts, centers):
    return [{"text": text, "x0": center - 20, "y0": 0.0,
             "x1": center + 20, "center": center, "words": len(text.split())}
            for text, center in zip(texts, centers)]


def test_build_table_from_word_rows():
    rows = [
        _cells(["Model", "Accuracy", "F1"], [100, 180, 260]),
        _cells(["BERT", "91.2", "88.4"], [100, 180, 260]),
        _cells(["OBS-VM", "23.0", "21.5"], [100, 180, 260]),
    ]
    table = tables._build_table(rows, page=3, no="2", caption="Table 2")
    assert table["columns"] == ["Accuracy", "F1"]
    assert table["header_depth"] == 1
    assert table["rows"][0]["label"] == "BERT"
    assert table["rows"][0]["values"]["Accuracy"] == "91.2"


def test_build_table_merges_group_header():
    rows = [
        _cells(["Model", "A", "B"], [100, 220, 340]),
        _cells(["Model", "P", "R"], [100, 180, 260]),
        _cells(["m1", "1.0", "2.0"], [100, 180, 260]),
        _cells(["m2", "3.0", "4.0"], [100, 180, 260]),
    ]
    table = tables._build_table(rows, page=3, no="2", caption="")
    assert table["columns"] == ["A P", "A R"]
    assert table["header_depth"] >= 2


def test_build_questions_marks_categories_and_uniqueness():
    table = {
        "table_id": "x_p3_t2", "table_no": "2", "page": 3,
        "caption": "Table 2", "header_depth": 2,
        "columns": ["A P", "A R"],
        "rows": [
            {"label": "m1", "values": {"A P": "1.0", "A R": "2.0"}},
            {"label": "m2", "values": {"A P": "3.0", "A R": "4.0"}},
        ],
    }
    papers = [{"name": "x.pdf", "version_id": "v1", "title": "X"}]
    questions = tables.build_questions({"x.pdf": [table]}, papers,
                                       max_questions=4)
    assert questions
    assert all(item["category"] == "multi_level" for item in questions)
    assert all(item["unique_locate"] for item in questions)
    assert all(item["verification"] == "machine_checked" for item in questions)
    assert questions[0]["id"].startswith("tq_")
    assert "Table 2" in questions[0]["query"]
