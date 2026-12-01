"""困难负样本挖掘的纯逻辑（不访问网络）。"""

from benchmarks import km_dataset
from benchmarks import km_mine_hard_negatives as mine

DOCS = [
    {"doc_id": "d1", "family_id": "f1", "split": "train",
     "text": "甲品种平均亩产为620公斤，适宜在北方种植。"},
    {"doc_id": "d2", "family_id": "f1", "split": "train",
     "text": "该地区年降水量约600毫米，主要集中在夏季。"},
    {"doc_id": "d3", "family_id": "f2", "split": "train",
     "text": "乙品种属于晚熟品种，生长期约为150天。"},
]

CLAIMS = [
    {"id": "c1", "doc_id": "d1", "family_id": "f1", "split": "train",
     "task": "verifier", "label": "supported",
     "source": "zhwiki_deepseek", "claim": "甲品种平均亩产620公斤。"},
]


def test_build_creates_same_and_cross_family_negatives():
    records = mine.build(CLAIMS, DOCS)
    assert len(records) == 2
    kinds = {record["notes"] for record in records}
    assert kinds == {"same_family", "cross_family"}
    for record in records:
        assert record["label"] == "insufficient"
        assert record["augmented"] is True
        assert record["split"] == "train"
        assert record["parent_id"] == "c1"
        assert record["doc_id"] != "d1"
        assert km_dataset.validate_record(record) == []


def test_similarity_filter_rejects_duplicate_fact():
    assert mine._too_similar("甲品种平均亩产620公斤。",
                             "甲品种平均亩产620公斤，适宜在北方种植。")
    assert not mine._too_similar("甲品种平均亩产620公斤。",
                                 "该地区年降水量约600毫米。")


def test_pick_is_deterministic():
    candidates = [{"doc_id": f"d{index}"} for index in range(5)]
    assert mine._pick(candidates, "c1") == mine._pick(candidates, "c1")
    assert mine._pick([], "c1") is None


def test_overlap_selection_prefers_closest_passage():
    claim = CLAIMS[0]
    candidates = [
        {"doc_id": "d7", "family_id": "f1",
         "text": "北方地区平均降水量约600毫米。"},
        {"doc_id": "d6", "family_id": "f1",
         "text": "甲品种由某研究所选育，适合机械化收获。"},
    ]
    picked = mine.pick_same(claim, candidates, "overlap")
    assert picked["doc_id"] == "d6"


def test_overlap_selection_skips_too_similar():
    claim = CLAIMS[0]
    candidates = [
        {"doc_id": "d1", "family_id": "f1",
         "text": "甲品种平均亩产620公斤，适宜在北方种植。"},
    ]
    assert mine.pick_same(claim, candidates, "overlap") is None
