from __future__ import annotations

import pytest

from shiyuan import db, indexer, knowledge_pack, query_constraints, scanner, store


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "alignment.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _index(conn, tmp_path, files: dict[str, str]):
    root = tmp_path / "资料"
    root.mkdir(exist_ok=True)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])


def test_extract_query_constraints():
    constraints = query_constraints.extract("2017年汕头市雌性样本有多少？")
    assert "2017" in constraints["time_constraints"]["years"]
    assert constraints["qualifiers"]["sex"] == ["雌性"]
    assert "count" in constraints["requested_predicates"]
    assert constraints["expected_value_types"] == ["number"]
    assert constraints["extraction_method"] == "deterministic"


def test_align_direct_partial_and_mismatch():
    atom = {
        "knowledge_type": "measurement", "subject": "雌性样本",
        "predicate": "value", "value": 65, "value_type": "number",
        "unit": "个", "statement": "雌性样本共采集 65 个。",
    }
    direct = query_constraints.extract("雌性样本有多少")
    assert query_constraints.align_atom(direct, atom)[0] == "direct_support"

    mismatch = query_constraints.extract("2018年雌性样本有多少")
    state, reasons = query_constraints.align_atom(mismatch, atom)
    assert state == "partial_support"
    assert "time_missing" in reasons
    dated = dict(atom, statement="2017年雌性样本共采集 65 个。")
    state, reasons = query_constraints.align_atom(mismatch, dated)
    assert state == "constraint_mismatch"
    assert "time_mismatch" in reasons

    unrelated = query_constraints.extract("雄性样本有多少")
    state, reasons = query_constraints.align_atom(unrelated, atom)
    assert state == "constraint_mismatch"
    assert "qualifier:sex" in reasons

    missing_property = query_constraints.extract("本次实验的测序深度是多少")
    lab_atom = {
        "knowledge_type": "measurement", "subject": "本次实验",
        "predicate": "value", "value": 70, "value_type": "number",
        "unit": "个", "statement": "本次实验共采集 70 个样本。",
    }
    state, reasons = query_constraints.align_atom(missing_property, lab_atom)
    assert state == "constraint_mismatch"
    assert "property:深度" in reasons


def test_required_subjects_include_project_label():
    constraints = query_constraints.extract("2017年项目A的样本量是多少")
    assert "项目a" in [term.lower() for term in constraints["required_subjects"]]
    other = {
        "knowledge_type": "measurement", "subject": "2017年汕头市数据",
        "predicate": "value", "value": 11, "value_type": "number",
        "unit": "个", "statement": "2017年汕头市数据共包含 11 个指标。",
    }
    state, reasons = query_constraints.align_atom(constraints, other)
    assert state == "related_context"
    assert "required_subject_not_matched" in reasons


def test_pack_does_not_answer_sex_qualified_query_without_sex(conn, tmp_path):
    _index(conn, tmp_path, {"记录.md": "样本共采集 70 个。\n"})

    pack = knowledge_pack.build(conn, "雌性样本有多少")

    assert pack["facts"] == []
    assert pack["status"] == "insufficient_evidence"
    assert "qualifier:sex" in pack["unresolved_constraints"]


def test_pack_keeps_original_evidence_when_stage_constraint_missing(conn, tmp_path):
    _index(conn, tmp_path, {"记录.md": "雌性样本共采集 70 个。\n"})

    pack = knowledge_pack.build(conn, "雌性样本质控后有多少")

    assert pack["facts"] == []
    assert "qualifier:stage" in pack["unresolved_constraints"]
    assert pack["evidence"]


def test_pack_returns_direct_fact_when_qualifier_matches(conn, tmp_path):
    _index(conn, tmp_path, {"记录.md": "雌性样本共采集 65 个。\n"})

    pack = knowledge_pack.build(conn, "雌性样本有多少")

    assert pack["status"] == "supported"
    assert len(pack["facts"]) == 1
    assert pack["facts"][0]["match_status"] == "direct_support"
    assert pack["unresolved_constraints"] == []


def test_pack_marks_conflicting_values(conn, tmp_path):
    _index(conn, tmp_path, {
        "甲.md": "本次实验共采集 65 个样本。\n",
        "乙.md": "本次实验共采集 70 个样本。\n",
    })

    pack = knowledge_pack.build(conn, "本次实验采集了多少样本")

    assert pack["conflicts"]
    assert pack["facts"] == []
    assert len(pack["partial_facts"]) == 2
    assert "conflicting_values" in pack["unresolved_constraints"]
