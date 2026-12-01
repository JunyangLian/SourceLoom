"""排序学习的组构造与指标（不加载模型）。"""

from benchmarks import km_rank


def test_groups_keeps_only_multi_label_queries():
    records = [
        {"query": "q1", "label": "direct_support"},
        {"query": "q1", "label": "related_only"},
        {"query": "q2", "label": "direct_support"},
        {"query": "q3", "label": "direct_support"},
        {"query": "q3", "label": "direct_support"},
    ]
    result = km_rank.groups(records)
    assert len(result) == 1
    assert {item["label"] for item in result[0]} == {"direct_support",
                                                     "related_only"}


def test_pairwise_accuracy_prefers_correct_order():
    group = [[{"label": "direct_support"}, {"label": "related_only"}]]
    assert km_rank.pairwise_accuracy(group, [[2.0, 1.0]]) == 1.0
    assert km_rank.pairwise_accuracy(group, [[1.0, 2.0]]) == 0.0
    assert km_rank.pairwise_accuracy(group, [[1.0, 1.0]]) == 0.0


def test_ndcg_rewards_correct_order():
    group = [[{"label": "direct_support"}, {"label": "related_only"}]]
    assert km_rank.ndcg(group, [[2.0, 1.0]]) == 1.0
    assert km_rank.ndcg(group, [[1.0, 2.0]]) < 1.0


def test_pairwise_by_type_separates_minority_pairs():
    groups = [[{"label": "direct_support"}, {"label": "related_only"},
               {"label": "constraint_mismatch"}]]
    result = km_rank.pairwise_by_type(groups, [[3.0, 2.0, 0.5]])
    assert result["direct_support>related_only"] == {"accuracy": 1.0,
                                                     "pairs": 1}
    assert result["related_only>constraint_mismatch"] == {
        "accuracy": 1.0, "pairs": 1}
    reversed_ = km_rank.pairwise_by_type(groups, [[3.0, 0.5, 2.0]])
    assert reversed_["related_only>constraint_mismatch"]["accuracy"] == 0.0
