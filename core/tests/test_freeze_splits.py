"""Task 49：冻结数据集切分与泄露检查的基本行为。"""

import json

import pytest

from benchmarks import freeze_splits


def _write(path, rows, header=False):
    text = ("# 注释行\n" if header else "")
    text += "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def _dev_row(question_id, assets, answerable=True):
    return {
        "question_id": question_id,
        "query": f"问题 {question_id}",
        "gold_assets": assets,
        "gold_evidence": [{"asset": assets[0], "quote": "引文"}],
        "answerable": answerable,
        "annotation_status": "llm_verified",
    }


def _atom(atom_id, asset):
    return {
        "gold_id": atom_id,
        "value": "42",
        "evidence_refs": [{"asset": asset, "quote": "样本量 42"}],
    }


def test_load_jsonl_skips_comments_and_rejects_bad_lines(tmp_path):
    path = _write(tmp_path / "rows.jsonl", [{"id": 1}, {"id": 2}], header=True)
    rows = freeze_splits.load_jsonl(path)
    assert [row["id"] for row in rows] == [1, 2]

    broken = tmp_path / "broken.jsonl"
    broken.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        freeze_splits.load_jsonl(broken)


def test_family_key_groups_versions_but_not_directories():
    same = {
        freeze_splits.family_key(r"D:\资料\实验记录\论文 v2.docx"),
        freeze_splits.family_key(r"D:\资料\实验记录\论文 副本.docx"),
    }
    assert len(same) == 1
    assert (freeze_splits.family_key(r"D:\资料\实验记录\论文 v2.docx")
            != freeze_splits.family_key(r"D:\资料\另一批\论文 v2.docx"))
    assert (freeze_splits.family_key(r"D:\资料\论文 v2.docx")
            != freeze_splits.family_key(r"D:\资料\数据表 v2.docx"))


def test_split_atoms_is_family_disjoint_and_deterministic():
    atoms = [
        _atom("a1", r"D:\x\论文 v1.docx"),
        _atom("a2", r"D:\x\论文 副本.docx"),
        _atom("a3", r"D:\x\数据表.docx"),
        _atom("a4", r"D:\y\报告.docx"),
        _atom("a5", r"D:\y\报告 终稿.docx"),
    ]
    first_dev, first_test = freeze_splits.split_atoms(atoms)
    second_dev, second_test = freeze_splits.split_atoms(atoms)
    assert [atom["gold_id"] for atom in first_dev] == [
        atom["gold_id"] for atom in second_dev]
    assert [atom["gold_id"] for atom in first_test] == [
        atom["gold_id"] for atom in second_test]
    dev_families = {
        freeze_splits.family_key(ref["asset"])
        for atom in first_dev for ref in atom["evidence_refs"]}
    test_families = {
        freeze_splits.family_key(ref["asset"])
        for atom in first_test for ref in atom["evidence_refs"]}
    assert not (dev_families & test_families)

    def side(atom_id):
        return "test" if any(a["gold_id"] == atom_id for a in first_test) else "dev"

    assert side("a1") == side("a2")
    assert side("a4") == side("a5")


def test_leakage_reports_shared_document_family():
    left = [_dev_row("q1", [r"D:\x\论文 v1.docx"])]
    right = [_dev_row("q2", [r"D:\x\论文 终稿.docx"]),
             _dev_row("q3", [r"D:\y\报告.docx"])]
    report = freeze_splits.leakage(left, right)
    assert report["shared_families"] == 1
    assert report["right_questions_touching_shared"] == 1


def test_build_writes_splits_and_check_detects_drift(tmp_path):
    seed = _write(tmp_path / "seed.jsonl", [
        {"id": "s1", "query": "问句", "type": "no_answer", "expect": []},
    ])
    auto = _write(tmp_path / "auto.jsonl", [
        {"id": "a1", "query": "问句", "type": "exact", "expect": ["甲.csv"]},
    ])
    development = _write(tmp_path / "dev.jsonl", [
        _dev_row("d1", [r"D:\x\甲 v1.csv"]),
        _dev_row("d2", [r"D:\x\乙.csv"], answerable=False),
    ])
    atoms = _write(tmp_path / "atoms.jsonl", [
        _atom("g1", r"D:\x\甲 v1.csv"),
        _atom("g2", r"D:\x\乙.csv"),
    ])
    out = tmp_path / "frozen"
    manifest = freeze_splits.build(
        seed=seed, auto=auto, development=development, atoms=atoms, out=out)
    assert manifest["counts"]["regression_126.jsonl"] == 2
    assert manifest["counts"]["development_120.jsonl"] == 2
    assert manifest["counts"]["hard_no_answer.jsonl"] == 2
    assert manifest["counts"]["atom_dev.jsonl"] + \
        manifest["counts"]["atom_test.jsonl"] == 2
    assert (out / "manifest.json").exists()

    ok, problems = freeze_splits.check(out)
    assert ok and not problems

    (out / "atom_test.jsonl").write_text("{}\n", encoding="utf-8")
    ok, problems = freeze_splits.check(out)
    assert not ok
    assert any("atom_test.jsonl" in problem for problem in problems)
