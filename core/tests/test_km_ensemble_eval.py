"""T0 + T2-p 集成门禁的纯逻辑（不读真实数据）。"""

from benchmarks import km_ensemble_eval as ensemble


def _row(id, prob, label="supported", split="development"):
    return {"id": id, "prob": prob, "label": label, "split": split}


def test_wilson_interval_shrinks_with_samples():
    low, high = ensemble.wilson_interval(95, 100)
    assert low < 0.95 < high
    low_perfect, _ = ensemble.wilson_interval(100, 100)
    assert low_perfect > 0.95


def test_combine_supports_min_max_avg():
    t0 = {"a": _row("a", 0.9), "b": _row("b", 0.2)}
    t2p = {"a": _row("a", 0.1), "b": _row("b", 0.8)}
    assert [p for p, _ in ensemble.combine(t0, t2p, strategy="max")] == [0.9, 0.8]
    assert [p for p, _ in ensemble.combine(t0, t2p, strategy="min")] == [0.1, 0.2]
    assert [round(p, 2) for p, _ in
            ensemble.combine(t0, t2p, strategy="avg", weight=0.5)] == [0.5, 0.5]


def test_best_threshold_and_evaluate():
    rows = [(0.9, True), (0.8, False), (0.7, True), (0.1, False)]
    best = ensemble.best_threshold(rows, target=0.5)
    assert best is not None
    # 0.7 时只剩两个正例、没有负例，精度 1.0、召回 1.0
    assert best["threshold"] == 0.7
    result = ensemble.evaluate(rows, 0.75)
    assert result["tp"] == 1
    assert result["fp"] == 1
    assert result["precision"] == 0.5
    assert result["recall"] == 0.5
