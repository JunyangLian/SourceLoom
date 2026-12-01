"""跨 split 文本重叠审计的纯逻辑（不读真实数据）。"""

from benchmarks import km_leak_check as leak


def _row(id, split, premise, task="verifier", domain="wikipedia"):
    return {"id": id, "split": split, "premise": premise, "claim": "",
            "query": "", "task": task, "domain": domain, "source": "unit",
            "label": "supported"}


def test_find_overlaps_detects_shared_text():
    text = "这是一段用于测试跨切分文本泄漏的中文维基段落内容，长度超过四十个字符以便生成滑窗。"
    records = [_row("train1", "train", text),
               _row("dev1", "development", text),
               _row("dev2", "development", "完全不同的一段文字，不应该与训练集重叠。")]
    found = leak.find_overlaps(records, size=20)
    assert [row["id"] for row in found["detail"]["development"]] == ["dev1"]
    assert found["detail"]["development"][0]["shared_shingles"] >= 1


def test_drop_overlaps_removes_only_overlapping_rows():
    text = "这是一段用于测试跨切分文本泄漏的中文维基段落内容，长度超过四十个字符以便生成滑窗。"
    records = [_row("train1", "train", text),
               _row("dev1", "development", text),
               _row("dev2", "development", "完全不同的一段文字，不应该与训练集重叠。")]
    found = leak.find_overlaps(records, size=20)
    kept, dropped = leak.drop_overlaps(records, found)
    assert dropped == 1
    assert {row["id"] for row in kept} == {"train1", "dev2"}
