import pytest

from benchmarks.agent_qa_eval import score_answer
from benchmarks import readoc_eval
from shiyuan.fact_checks import check_citations

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("question,gold,pred", [
    ("排序分别是多少", "2012年为1，2017年为1", "2012年和2017年均为第19位[1]"),
    ("哪两类资源", "铂族金属储量和可开发利用的钴资源储量", "镍和可开发利用的钴资源储量"),
    ("请完整引用", "整肃吏治，严惩腐败", "整肃吏治，严惩腐财"),
    ("多少", "1", "19[1]"),
    ("预算", "项目的总预算为12万元", "项目的总预算为12亿元"),
    ("几笔", "3", "共2笔交易[3]，其中一笔在3月。"),
    ("变化幅度", "-4.2%", "4.2%"),
])
def test_false_positives(question, gold, pred):
    assert score_answer(pred, gold, question) == (False, False)


def test_correct_answers_and_no_citation_number_leak():
    assert score_answer("本次共完成三笔交易[1]", "3", "How many acquisitions?") == (False, True)
    assert score_answer("2012年为1，2017年为1。[2]", "2012年为1，2017年为1")[1]
    assert score_answer("预算为12万元", "12万元") == (True, True)
    assert score_answer("上调 4.2%[1]", "4.2%")[1]


def test_checks_only_actual_citations():
    windows = [{"n": 1, "text": "2017年为第1名，预算为12亿元。"},
               {"n": 2, "text": "2017年为第19名，预算为12万元。"}]
    assert check_citations([["结果", "2017年为第19名。[1]"]], windows)[0]["kind"] == "number"
    assert not check_citations([["结果", "2017年为第19名，预算为12万元[2]。"]], windows)
    issues = check_citations([["结果", "2017年为第19名，预算为12万元[1]。缺失[8]。"]], windows)
    assert {i["kind"] for i in issues} == {"number", "unit", "invalid_reference"}
    assert check_citations([["原句", "“这是未在原文出现的内容”[1]"]], windows)[0]["kind"] == "quote"


def test_math_and_tables_do_not_overlap():
    math = r"Here \( |x| = 19 \) and \[P(A|B) = 2\] with $abc$ and $$def$$"
    assert readoc_eval._formula_recall(math, "19 2 abc def") == 1
    assert readoc_eval._table_cell_recall(math, math) is None
    md = "|Name|Rank|\n|---|---:|\n|Food|1|"
    assert readoc_eval._table_cell_recall(md, "Name Rank Food 19") == .75
    tex = r"\begin{tabular}{l|r}\hline Name & Rank \\ Food & 1 \\ \end{tabular}"
    assert readoc_eval._table_cell_recall(tex, "Name Rank Food 1") == 1


def test_readoc_cache_requires_matching_metadata(tmp_path, monkeypatch):
    pdf, md = tmp_path / "a.pdf", tmp_path / "a.md"
    pdf.write_bytes(b"example")
    md.write_text("legacy")
    def extract(path, max_pages):
        return "fresh", {"eval_pages": max_pages, "l1_ms": 57, "error": None}
    monkeypatch.setattr(readoc_eval, "_extract_pdf_full", extract)
    for pages, expected in [(3, False), (3, True), (5, False)]:
        text, info = readoc_eval._cached_extract(pdf, md, pages, True)
        assert text == "fresh" and info["cache_hit"] is expected
        assert info["eval_pages"] == pages and info["l1_ms"] == 57
    md.write_text("changed")
    assert not readoc_eval._cached_extract(pdf, md, 5, True)[1]["cache_hit"]
