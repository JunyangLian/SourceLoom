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


def test_input_names_ignore_pruned_and_initializer_inputs(tmp_path):
    """导出图可能剪掉 token_type_ids；权重若被列为 input 也不能算输入。"""
    import onnx
    from onnx import TensorProto, helper

    weight = helper.make_tensor("weight", TensorProto.FLOAT, [2, 2],
                                [1.0, 0.0, 0.0, 1.0])
    graph = helper.make_graph(
        [helper.make_node("MatMul", ["input_ids", "weight"], ["logits"])],
        "tiny",
        [helper.make_tensor_value_info("input_ids", TensorProto.INT64, [1, 2]),
         helper.make_tensor_value_info("weight", TensorProto.FLOAT, [2, 2])],
        [helper.make_tensor_value_info("logits", TensorProto.FLOAT, [1, 2])],
        initializer=[weight])
    path = tmp_path / "tiny.onnx"
    onnx.save(helper.make_model(graph), str(path))
    assert bench._input_names(path) == {"input_ids"}
