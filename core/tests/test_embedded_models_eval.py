"""Phase A：专用模型横评的确定性基线（不下载模型）。"""

from benchmarks import embedded_models_eval as evaluator
from benchmarks import evidence_verification_eval as verifier
from benchmarks import gliner_extraction_eval as gliner
from benchmarks import uie_extraction_eval as uie

DOC = "本次实验共采集 70 个样本。雌性样本共采集 30 个。雄性样本共采集 40 个。"


def test_deterministic_baseline_detects_missing_values_and_negation():
    assert evaluator.deterministic(DOC, "本次实验共采集 70 个样本。")[0] == 1
    assert evaluator.deterministic(DOC, "本次实验共采集 90 个样本。")[0] == 0
    assert evaluator.deterministic(DOC, "本次实验未采集 70 个样本。")[0] == 0
    assert evaluator.deterministic(DOC, "本次实验共采集 70 只样本。")[0] == 1, (
        "逐字基线不校验单位，这是已知局限，需要 NLI/专用模型补足")


def test_metrics_math_and_dataset_shape():
    rows = [
        {"label": 1, "pred": 1}, {"label": 1, "pred": 0},
        {"label": 0, "pred": 1}, {"label": 0, "pred": 0},
    ]
    metrics = evaluator._metrics(rows)
    assert metrics["accuracy"] == 0.5
    assert metrics["precision"] == 0.5
    assert metrics["recall"] == 0.5
    assert metrics["f1"] == 0.5
    pairs = evaluator.PAIRS
    assert len(pairs) >= 20
    assert any(row[2] == 0 for row in pairs)
    assert any(row[2] == 1 for row in pairs)


def test_mutations_change_statement_and_keep_gold_semantics():
    statement = "2017年汕头市数据共包含 11 个指标。"
    changed = verifier.mutations(statement, other_subject="项目A的样本量")
    names = {name for name, text in changed}
    assert "wrong_value" in names
    assert "wrong_time" in names
    assert all(text != statement for _, text in changed)


def test_gliner_parsers_accept_common_shapes():
    entities = gliner._parse_entities(
        {"entities": {"方法": ["GATK"], "样本": ["70 个样本"]}})
    assert entities == {("gatk", "方法"), ("70个样本", "样本")}
    relations = gliner._parse_relations(
        {"relation_extraction": {"works_for": [("John", "Apple")]}})
    assert relations == {("john", "works_for", "apple")}
    matched = gliner._relaxed_entity(
        {("2017年", "年份")}, {("2017年汕头市数据共包含", "年份")})
    assert matched == {("2017年", "年份")}


def test_uie_parsers_read_taskflow_shapes():
    payload = [{"年份": [{"text": "2017年", "start": 43, "end": 48}],
                "方法": [{"text": "GATK", "start": 70, "end": 74}]}]
    assert uie._parse_entities(payload) == {("2017年", "年份"), ("gatk", "方法")}
    relations = [{"研究": [{"使用": [{
        "text": "本研究",
        "relations": [{"使用": [{"text": "GATK"}]}],
    }]}]}]
    assert uie._parse_relations(relations) == {("本研究", "使用", "gatk")}
    assert uie._relaxed(
        {("项目A", "项目")}, {("项目A的样本量", "项目")}) == 1


def test_semantic_pairs_are_diagnostic_and_balanced():
    pairs = evaluator.SEMANTIC_PAIRS
    assert len(pairs) >= 15
    assert any(pair[2] == 1 for pair in pairs)
    assert any(pair[2] == 0 for pair in pairs)
    assert all(pair[0] in evaluator.DOCS for pair in pairs)


def test_threshold_sweep_finds_separation():
    rows = [{"label": 1, "entail_prob": 0.9},
            {"label": 0, "entail_prob": 0.1}]
    threshold, accuracy, f1 = evaluator._threshold_sweep(rows)
    assert 0.1 < threshold <= 0.9
    assert accuracy == 1.0
    assert f1 == 1.0


def test_positive_kind_flags_copied_excerpts():
    assert verifier._positive_kind("abc", "abc") == "quote_identical"
    assert verifier._positive_kind("abcdef", "abc") == "quote_contained"
    assert verifier._positive_kind("abcdef", "xyz") == "independent"
    assert verifier.Pair("abcdef", "abc", 1, "supported", "f").tautological
    assert not verifier.Pair(
        "abcdef", "xyz", 0, "wrong_value", "f").tautological


def test_build_pairs_labels_positive_and_negative():
    atoms = [{
        "subject": "本次实验",
        "source_excerpt": "本次实验共采集 70 个样本。",
        "evidence_refs": [{"asset": r"D:\资料\实验记录.md", "quote": "本次实验共采集 70 个样本"}],
    }]
    dev, test = verifier.build_pairs(atoms)
    pairs = dev + test
    assert any(pair.label == 1 for pair in pairs)
    assert any(pair.label == 0 for pair in pairs)
    assert all(pair.quote for pair in pairs)
