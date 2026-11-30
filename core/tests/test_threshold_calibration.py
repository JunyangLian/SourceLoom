"""阈值校准的纯函数：扫描、约束选择与定点评估。"""

from benchmarks import threshold_calibration as calibration


def _rows():
    return [
        {"label": 1, "entail_prob": 0.9, "contradiction_prob": 0.05},
        {"label": 0, "entail_prob": 0.2, "contradiction_prob": 0.7},
    ]


def test_sweep_and_select_respect_precision_target():
    results = calibration.sweep(_rows())
    chosen = calibration.select(results, target=0.95)
    assert chosen["feasible"] is True
    assert chosen["precision"] >= 0.95
    assert chosen["recall"] == 1.0
    assert -0.5 < chosen["margin"] <= 0.85


def test_hybrid_requires_deterministic_and_nli():
    rows = _rows()
    det_rows = [{"label": 1, "pred": 0}, {"label": 0, "pred": 0}]
    metrics = calibration.hybrid_at(rows, det_rows, 0.0)
    assert metrics["tp"] == 0
    assert metrics["fn"] == 1
    assert metrics["fp"] == 0
    assert metrics["tn"] == 1


def test_evaluate_at_margin_separates_clear_pairs():
    metrics = calibration.evaluate_at(_rows(), 0.5)
    assert metrics["accuracy"] == 1.0
    assert metrics["precision"] == 1.0
    assert metrics["recall"] == 1.0
    assert metrics["fp"] == 0
