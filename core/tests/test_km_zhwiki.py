"""中文维基 passage 切分与 claim 校验（不访问网络、不调用模型）。"""

from benchmarks import km_generate_zh_claims as claims
from benchmarks import km_import_zhwiki as zhwiki


def test_passages_split_long_text_at_sentence_boundary():
    text = ("甲" * 200 + "，共 2024 年 3 月。") * 12
    chunks = zhwiki.passages(text)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert 300 <= len(chunk) <= 1200
        assert sum(char.isdigit() for char in chunk) >= 2
        assert chunk.endswith(("。", "！", "？", "；", ";", "!", "?"))


def test_passages_drop_text_without_numbers():
    assert zhwiki.passages("这是没有数字的段落。" * 60) == []
    assert zhwiki.passages("") == []


def test_split_is_stable_and_document_level():
    assert zhwiki._split("zhwiki_1_p00") == zhwiki._split("zhwiki_1_p00")
    splits = {zhwiki._split(f"zhwiki_{index}_p00") for index in range(200)}
    assert splits == {"train", "development"}


def _doc(text="公司成立于 2019 年，员工 320 人。"):
    return {"doc_id": "d1", "text": text}


def test_validate_supported_requires_numbers_inside_quote():
    ok, reason = claims.validate(
        _doc(), {"label": "supported", "claim": "这家企业 2019 年创立。",
                 "quote": "公司成立于 2019 年"})
    assert (ok, reason) == (True, "ok")
    ok, reason = claims.validate(
        _doc(), {"label": "supported", "claim": "公司成立于 2020 年。",
                 "quote": "公司成立于 2019 年"})
    assert (ok, reason) == (False, "supported_number_mismatch")


def test_validate_rejects_quote_not_in_doc_and_copy():
    assert claims.validate(
        _doc(), {"label": "supported", "claim": "员工 320 人。",
                 "quote": "员工 999 人"}) == (False, "quote_not_in_doc")
    assert claims.validate(
        _doc(), {"label": "supported", "claim": "公司成立于 2019 年",
                 "quote": "公司成立于 2019 年"}) == (False, "copy_not_claim")


def test_validate_rejects_near_copy_positive():
    ok, reason = claims.validate(
        _doc("公司成立于 2019 年，共有员工 320 人。"),
        {"label": "supported", "claim": "公司成立于 2019 年，共有员工 320 名。",
         "quote": "公司成立于 2019 年，共有员工 320 人。"})
    assert (ok, reason) == (False, "supported_near_copy")


def test_validate_rejects_non_chinese_quote():
    doc = {"doc_id": "d2", "text": "Hazewinkel (ed.), Encyclopedia of Mathematics. 2000."}
    ok, reason = claims.validate(
        doc, {"label": "supported", "claim": "《数学百科全书》于 2000 年出版。",
              "quote": "Hazewinkel (ed.), Encyclopedia of Mathematics"})
    assert (ok, reason) == (False, "quote_too_short_or_not_chinese")


def test_validate_contradicted_needs_factual_change():
    ok, reason = claims.validate(
        _doc(), {"label": "contradicted", "claim": "公司成立于 2015 年。",
                 "quote": "公司成立于 2019 年"})
    assert (ok, reason) == (True, "ok")
    ok, reason = claims.validate(
        _doc(), {"label": "contradicted", "claim": "公司成立于 2019 年。",
                 "quote": "公司成立于 2019 年"})
    assert (ok, reason) == (False, "negative_is_copy")
    weak = _doc("总部设在北京，主营软件。")
    ok, reason = claims.validate(
        weak, {"label": "contradicted", "claim": "总部设在北京，主营的软件。",
               "quote": "总部设在北京，主营软件"})
    assert (ok, reason) == (False, "negative_too_weak")


def test_validate_contradicted_rejects_unrelated_claim():
    ok, reason = claims.validate(
        _doc(), {"label": "contradicted", "claim": "苹果是一种常见水果。",
                 "quote": "公司成立于 2019 年"})
    assert (ok, reason) == (False, "negative_too_far")
