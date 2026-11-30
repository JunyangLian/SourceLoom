"""Phase A：专用模型横评的确定性基线（不下载模型）。"""

from benchmarks import embedded_models_eval as evaluator

DOC = "本次实验共采集 70 个样本。雌性样本共采集 30 个。雄性样本共采集 40 个。"


def test_deterministic_baseline_detects_missing_values_and_negation():
    assert evaluator.deterministic(DOC, "本次实验共采集 70 个样本。")[0] == 1
    assert evaluator.deterministic(DOC, "本次实验共采集 90 个样本。")[0] == 0
    assert evaluator.deterministic(DOC, "本次实验未采集 70 个样本。")[0] == 0
    assert evaluator.deterministic(DOC, "本次实验共采集 70 只样本。")[0] == 1, (
        "逐字基线不校验单位，这是已知局限，需要 NLI/专用模型补足")


def test_metrics_math_and_dataset_shape():
    rows = [
        {"label": 1, "pred": 1}, {"label": 1, "pred": 0},
        {"label": 0, "pred": 1}, {"label": 0, "pred": 0},
    ]
    metrics = evaluator._metrics(rows)
    assert metrics["accuracy"] == 0.5
    assert metrics["precision"] == 0.5
    assert metrics["recall"] == 0.5
    assert metrics["f1"] == 0.5
    pairs = evaluator.PAIRS
    assert len(pairs) >= 20
    assert any(row[2] == 0 for row in pairs)
    assert any(row[2] == 1 for row in pairs)
