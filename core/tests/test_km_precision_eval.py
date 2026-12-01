"""PR 扫描与 95% 精度门禁的纯逻辑（不加载模型）。"""

from benchmarks import km_precision_eval as pr


def test_binary_metrics_at_threshold():
    labels = [1, 1, 0, 0]
    probs = [0.9, 0.6, 0.8, 0.4]
    item = pr.binary_metrics(labels, probs, 0.5)
    assert (item["tp"], item["fp"], item["fn"], item["tn"]) == (2, 1, 0, 1)
    assert item["precision"] == 0.6667
    assert item["recall"] == 1.0
    assert item["positive_rate"] == 0.75


def test_best_threshold_maximizes_recall_under_target():
    labels = [1, 1, 0, 0]
    probs = [0.9, 0.6, 0.8, 0.4]
    best = pr.best_threshold(labels, probs, 0.95)
    assert best["threshold"] == 0.9
    assert best["precision"] == 1.0
    assert best["recall"] == 0.5


def test_best_threshold_returns_none_when_unreachable():
    labels = [1, 0]
    probs = [0.9, 0.95]
    assert pr.best_threshold(labels, probs, 0.95) is None
