"""LoRA 探针的非模型部分：评测集装配与批处理。"""

from benchmarks import nli_lora_probe as probe


def test_eval_sets_cover_expected_sizes():
    sets = probe.eval_sets()
    assert set(sets) == {"controlled24", "semantic17", "independent44"}
    assert len(sets["controlled24"][1]) == 24
    assert len(sets["semantic17"][1]) == 17
    assert len(sets["independent44"][1]) == 44
    for docs, pairs in sets.values():
        assert all(doc in docs for doc, *_ in pairs)


def test_label_map_matches_model_config_order():
    assert probe.LABEL_MAP == {"entailment": 0, "neutral": 1,
                               "contradiction": 2}


def test_overlap_groups_partition_independent_set():
    train = [{"claim": "施氮量为每亩 12 公斤。"},
             {"claim": "大修更换了轴承和密封件。"}]
    groups = probe.overlap_groups(train)
    seen = groups["independent44_seen"][1]
    unseen = groups["independent44_unseen"][1]
    assert len(seen) + len(unseen) == 44
    normalized = {probe._norm_claim(record["claim"]) for record in train}
    assert all(probe._norm_claim(claim) in normalized
               for _, claim, *_ in seen)
    assert all(probe._norm_claim(claim) not in normalized
               for _, claim, *_ in unseen)


def test_batched_keeps_order_and_coverage():
    items = list(range(11))
    chunks = list(probe._batched(items, 4))
    assert [len(chunk) for chunk in chunks] == [4, 4, 3]
    assert [item for chunk in chunks for item in chunk] == items
