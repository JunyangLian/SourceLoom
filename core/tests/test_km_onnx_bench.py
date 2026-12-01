"""ONNX 实测脚本的纯逻辑部分（不加载模型）。"""

from benchmarks import km_onnx_bench as bench


def _record(label):
    return {"label": label}


def test_accuracy_perfect_and_zero():
    records = [_record("supported"), _record("contradicted"),
               _record("insufficient")]
    perfect = bench._accuracy(records, [0, 1, 2], "verifier")
    assert perfect["accuracy"] == 1.0
    # 4 类标签空间含未出现的 ambiguous，Macro-F1 会被摊薄到 3/4
    assert perfect["macro_f1"] == 0.75
    worst = bench._accuracy(records, [1, 1, 1], "verifier")
    assert worst["accuracy"] == 0.3333


def test_sample_is_deterministic_and_bounded():
    records = [{"id": index} for index in range(100)]
    picked = bench._sample(records, 10)
    assert len(picked) == 10
    assert picked[0] == records[0]
    assert picked == bench._sample(records, 10)
    assert bench._sample(records, 0) == records
    assert bench._sample(records, 200) == records
