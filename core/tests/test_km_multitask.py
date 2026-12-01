"""多任务消融的批处理与类别权重（不加载模型）。"""

import torch

from benchmarks import km_multitask


def test_batch_pads_to_longest_sequence():
    rows = [
        {"input_ids": [1, 2, 3], "attention_mask": [1, 1, 1], "label": 0},
        {"input_ids": [4], "attention_mask": [1], "label": 2},
    ]
    input_ids, attention, labels = km_multitask._batch(rows, [0, 1], "cpu")
    assert input_ids.tolist() == [[1, 2, 3], [4, 0, 0]]
    assert attention.tolist() == [[1, 1, 1], [1, 0, 0]]
    assert labels.tolist() == [0, 2]


def test_class_weights_are_inverse_frequency():
    rows = [{"label": 0}, {"label": 0}, {"label": 0}, {"label": 1}]
    weights = km_multitask._class_weights(rows, 2, "cpu")
    assert torch.allclose(weights, torch.tensor([4 / 6, 4 / 2]))
