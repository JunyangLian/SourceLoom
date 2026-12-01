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
