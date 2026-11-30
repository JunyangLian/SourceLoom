from __future__ import annotations

from benchmarks import atom_quality_eval as aq


def test_values_equal_strict_and_equivalent():
    assert aq.values_equal("65.0", 65, strict=True) is False
    assert aq.values_equal("65.0", 65, strict=False) is True
    assert aq.values_equal("2,6", 2.6, strict=False) is True
    assert aq.values_equal("2,6", 2.6, strict=True) is False
    assert aq.values_equal("1,200", 1200, strict=False) is True
    assert aq.values_equal("0.0114831", "0.0114831", strict=True) is True


def test_units_keep_case_and_support_synonyms():
    assert aq.units_equal("%", "百分比") is True
    assert aq.units_equal("mg", "毫克") is True
    assert aq.units_equal("μg", "ug") is True
    assert aq.units_equal("MB", "Mb") is False
    assert aq.units_equal("", "") is True


def test_atom_matches_subject_predicate_and_unit():
    gold = {
        "asset_id": "a1", "value": 65, "unit": "count",
        "subject": "study_001", "predicate": "retained_sample_count",
    }
    atom = {
        "evidence_assets": {"a1"}, "value": 65, "unit": "个",
        "subject": "study_001", "predicate": "retained_sample_count",
    }
    assert aq.atom_matches(gold, atom, strict=False) is True
    atom["subject"] = "study_002"
    assert aq.atom_matches(gold, atom, strict=False) is False
    atom["subject"] = "study_001"
    atom["evidence_assets"] = {"a2"}
    assert aq.atom_matches(gold, atom, strict=False) is False


def test_evaluate_atoms_is_one_to_one():
    gold = [{"gold_id": "g1", "asset_id": "a1", "value": 65}]
    extracted = [
        {"atom_id": "x1", "evidence_assets": {"a1"}, "value": 65, "quotes": ["保留 65 个"]},
        {"atom_id": "x2", "evidence_assets": {"a1"}, "value": 65, "quotes": ["保留 65 个"]},
    ]
    result = aq.evaluate_atoms(extracted, gold, strict=True)
    assert result["matched"] == 1
    assert result["precision"] == 0.5
    assert result["recall"] == 1.0
    assert result["evidence_accuracy"] == 1.0
    assert result["unsupported_claim_rate"] == 0.0


def test_unsupported_claim_rate_detects_value_not_in_quote():
    gold = [{"gold_id": "g1", "asset_id": "a1", "value": 65}]
    extracted = [{
        "atom_id": "x1", "evidence_assets": {"a1"}, "value": 70,
        "quotes": ["保留 65 个"],
    }]
    result = aq.evaluate_atoms(extracted, gold, strict=False)
    assert result["matched"] == 0
    assert result["unsupported_claim_rate"] == 1.0
