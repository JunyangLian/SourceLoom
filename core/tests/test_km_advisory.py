"""Advisory 旗标统计（不加载模型）。"""

from types import SimpleNamespace

from benchmarks import km_advisory_eval


def _pair(label: int):
    return SimpleNamespace(label=label)


def test_advisory_counts_informative_and_misleading_flags():
    pairs = [_pair(1), _pair(0), _pair(1), _pair(0)]
    det = [{"pred": 0}, {"pred": 0}, {"pred": 1}, {"pred": 1}]
    model = [{"pred": 1}, {"pred": 1}, {"pred": 1}, {"pred": 0}]
    result = km_advisory_eval.advisory_summary(pairs, det, model)
    assert result["deterministic_errors"] == 2
    assert result["flags"] == 3
    assert result["informative_flags"] == 2
    assert result["misleading_flags"] == 1
    assert result["error_coverage"] == 1.0
    assert result["flag_precision"] == 0.6667
    assert result["review_rate"] == 0.75


def test_advisory_without_flags_is_zero_not_error():
    pairs = [_pair(1), _pair(0)]
    det = [{"pred": 1}, {"pred": 1}]
    model = [{"pred": 1}, {"pred": 1}]
    result = km_advisory_eval.advisory_summary(pairs, det, model)
    assert result["deterministic_errors"] == 1
    assert result["flags"] == 0
    assert result["error_coverage"] == 0.0
    assert result["flag_precision"] == 0.0


def test_numeric_dump_detects_table_rows():
    assert km_advisory_eval.is_numeric_dump("016409 | 0.00126 | 0.0073918")
    assert not km_advisory_eval.is_numeric_dump("张三于1990年出生在北京。")
    assert km_advisory_eval.is_numeric_dump("")


def test_gated_drops_table_pairs_only():
    pairs = [
        SimpleNamespace(quote="张三于1990年出生。", statement="张三于1990年出生。"),
        SimpleNamespace(quote="016409 | 0.00126 | 0.0073918",
                        statement="016409 | 0.00126 | 0.0073918"),
    ]
    rows = [{"pred": 1}, {"pred": 0}]
    kept_pairs, kept_rows = km_advisory_eval._gated(pairs, rows)
    assert len(kept_pairs) == 1 and kept_rows == [{"pred": 1}]
