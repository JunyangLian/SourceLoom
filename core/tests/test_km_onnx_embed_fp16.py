"""词嵌入 FP16 转换的纯图逻辑（不导出真实模型）。"""

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

from benchmarks import km_onnx_embed_fp16 as embed


def _tiny_model():
    weights = np.arange(24, dtype=np.float32).reshape(6, 4)
    gather = helper.make_node("Gather", ["W", "ids"], ["g"], axis=0)
    cast = helper.make_node("Cast", ["g"], ["out"], to=TensorProto.FLOAT)
    graph = helper.make_graph(
        [gather, cast], "tiny",
        [helper.make_tensor_value_info("ids", TensorProto.INT64, [2])],
        [helper.make_tensor_value_info("out", TensorProto.FLOAT, [2, 4])],
        [helper.make_tensor("W", TensorProto.FLOAT, [6, 4], weights)])
    model = helper.make_model(
        graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 10
    return model


def test_find_embedding_returns_gather_weight():
    model = _tiny_model()
    name, initializer = embed.find_embedding(model)
    assert name == "W"
    assert list(initializer.dims) == [6, 4]


def test_convert_embedding_fp16_inserts_cast(tmp_path):
    model = _tiny_model()
    info = embed.convert_embedding_fp16(model, "W")
    assert info["cast_nodes"] == 1
    initializer = next(item for item in model.graph.initializer
                       if item.name == "W")
    assert initializer.data_type == TensorProto.FLOAT16
    casts = [node for node in model.graph.node if node.op_type == "Cast"]
    assert len(casts) == 2
    inserted = [node for node in casts if node.output[0] == "g"]
    assert inserted and inserted[0].input[0] == "g_fp16"
    onnx.checker.check_model(model)

    import onnxruntime as ort

    path = tmp_path / "tiny.onnx"
    onnx.save(model, str(path))
    session = ort.InferenceSession(str(path),
                                   providers=["CPUExecutionProvider"])
    output = session.run(None, {"ids": np.array([1, 5], dtype=np.int64)})[0]
    assert output.dtype == np.float32
    assert np.allclose(output, np.array([[4, 5, 6, 7], [20, 21, 22, 23]]))


def test_convert_rejects_missing_initializer():
    model = _tiny_model()
    try:
        embed.convert_embedding_fp16(model, "missing")
    except ValueError as exc:
        assert "initializer" in str(exc)
    else:
        raise AssertionError("应当抛出 ValueError")
