"""KM 公共数据导入与 T0 标签映射（不访问网络）。"""

from types import SimpleNamespace

from benchmarks import km_eval, km_import_public


def test_convert_multi_nli_maps_labels_and_ids():
    row = {"premise": "P", "hypothesis": "H", "label": 0,
           "pairID": "pair-1", "promptID": "prompt-1"}
    record = km_import_public.convert(
        row, dataset="multi_nli", split="train", index=0)
    assert record["label"] == "supported"
    assert record["doc_id"] == "pair-1"
    assert record["family_id"] == "prompt-1"
    assert record["provenance"] == "human_verified"
    assert record["license"] == "CC-BY-3.0"
    assert km_import_public.convert(
        {**row, "label": -1}, dataset="multi_nli", split="train",
        index=0) is None


def test_snli_doc_id_is_stable_for_same_premise():
    first = km_import_public.convert(
        {"premise": "Same premise", "hypothesis": "A", "label": 1},
        dataset="snli", split="frozen_test", index=0)
    second = km_import_public.convert(
        {"premise": "Same premise", "hypothesis": "B", "label": 2},
        dataset="snli", split="frozen_test", index=1)
    assert first["doc_id"] == second["doc_id"]
    assert first["family_id"] == second["family_id"]


def test_prediction_map_handles_native_and_km_heads():
    native = SimpleNamespace(config=SimpleNamespace(id2label={
        0: "entailment", 1: "neutral", 2: "contradiction"}))
    mapping = km_eval._prediction_map(
        native, ["supported", "contradicted", "insufficient", "ambiguous"])
    assert mapping == {0: 0, 1: 2, 2: 1}
    km = SimpleNamespace(config=SimpleNamespace(id2label={
        0: "supported", 1: "contradicted", 2: "insufficient",
        3: "ambiguous"}))
    assert km_eval._prediction_map(
        km, ["supported", "contradicted", "insufficient", "ambiguous"]) == {
            0: 0, 1: 1, 2: 2, 3: 3}
