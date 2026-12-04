"""论文级章节识别、问题生成与排序指标的纯逻辑测试。"""

from benchmarks import paper_pilot
from benchmarks import paper_questions as questions
from benchmarks import paper_rank
from benchmarks import paper_sections as sections


def test_detect_numbered_heading_and_reject_sentences():
    assert sections.detect_heading("3 Model Architecture\nWe study...") == (
        1, "Model Architecture")
    assert sections.detect_heading("3.1 Encoder and Decoder Stacks\n") == (
        2, "Encoder and Decoder Stacks")
    # 句子片段、带逗号、页眉都不能当标题
    assert sections.detect_heading("t results, including\n") is None
    assert sections.detect_heading("speciﬁc architecture modiﬁcations.\n") is None
    assert sections.detect_heading("arXiv:2012.10055v2\nResults\n") == (1, "Results")


def test_classify_section_kinds():
    assert sections.classify("Experimental Results") == "results"
    assert sections.classify("4.2 Ablation Studies") == "results"
    assert sections.classify("3 Method") == "methods"
    assert sections.classify("Materials and Methods") == "methods"
    assert sections.classify("Abstract") == "abstract"
    assert sections.classify("References") == "references"
    assert sections.classify("Some Random Title") == "other"


def test_build_sections_and_neighbours():
    chunks = [
        {"chunk_id": "c1", "text": "Abstract\nWe propose a model.", "page": 1, "ordinal": 0},
        {"chunk_id": "c2", "text": "1 Introduction\nPrior work is limited.", "page": 1, "ordinal": 1},
        {"chunk_id": "c3", "text": "2 Method\nWe train a model.", "page": 2, "ordinal": 2},
        {"chunk_id": "c4", "text": "More method details.", "page": 2, "ordinal": 3},
        {"chunk_id": "c5", "text": "3 Results\nIt works.", "page": 3, "ordinal": 4},
    ]
    built, mapping = sections.build(chunks)
    kinds = [item["kind"] for item in built]
    assert "abstract" in kinds and "methods" in kinds and "results" in kinds
    assert mapping["c4"] == mapping["c3"]
    assert sections.neighbours(built, mapping, "c4") == ["c3"]


def test_normalize_repairs_hyphenated_line_breaks():
    text = "partici-\npants improved; human-\nGPT evaluation"
    assert questions.normalize(text) == "participants improved; human-GPT evaluation"


def test_sample_fact_rejects_config_numbers():
    assert questions._sample_fact("DeepGEMM packs rows with a tile width of N = 128.") is None
    assert questions._sample_fact("Training uses 2,396 samples from OracleVis.") == (
        "2,396", "samples")
    # 并列数字不能任选一个
    assert questions._sample_fact(
        "Responses from 600, 250, and 153 participants, respectively.") is None


def test_metric_fact_prefers_nearest_number():
    metric, value, unit = questions._metric_fact(
        "OBS-VM reaches 23.0% top-1 recognition accuracy versus 17.0% for GPT-4o.")
    assert (metric, value, unit) == ("accuracy", "23.0", "%")
    metric, value, unit = questions._metric_fact(
        "Qwen leads with macro-F1 scores of 0.392 and 0.295.")
    assert (metric, value) == ("macro-f1", "0.392")


def test_group_fact_requires_adjacent_count():
    assert questions._group_fact(
        "The treatment group (n = 42) received the drug.") == ("42", "treatment")
    assert questions._group_fact(
        "We used a control group design with 24 participants.") == ("24", "control")
    assert questions._group_fact("This group of results is interesting.") is None


def test_build_for_paper_keeps_one_fact_per_type():
    chunks = [
        {"chunk_id": "c1", "text": "Abstract\nWe train on 1,200 examples collected from three sites.",
         "page": 1, "ordinal": 0},
        {"chunk_id": "c2", "text": "4 Results\nOn the GLUE dataset, BERT achieves an accuracy of 91.2%.",
         "page": 2, "ordinal": 1},
    ]
    built, mapping = sections.build(chunks)
    facts = questions.build_for_paper(chunks, built, mapping, "A Paper")
    kinds = [fact["type"] for fact in facts]
    assert len(kinds) == len(set(kinds))
    sample = next(fact for fact in facts if fact["type"] == "sample_size")
    assert sample["answer"] == "1,200"
    assert sample["page"] == 1
    metric = next(fact for fact in facts if fact["type"] == "metric")
    assert metric["answer"] == "91.2"


def test_generation_rejects_config_values_and_generic_methods():
    # 上下文长度/截断不是样本量
    assert questions._sample_fact(
        "The maximum context length is set to 512 tokens for training.") is None
    # 递进式指标句缺少数据集/对象时，不生成 metric 事实
    chunks = [{"chunk_id": "c1", "text": "4 Results\nAccuracy improves to 91.2% on the test set.",
               "page": 3, "ordinal": 0}]
    built, mapping = sections.build(chunks)
    facts = questions.build_for_paper(chunks, built, mapping, "A Paper")
    assert all(fact["type"] != "metric" for fact in facts)
    # 形容词/片段不算方法名
    chunk = {"chunk_id": "c2", "text": "2 Method\nWe used preregistered regressions."}
    facts = questions.facts_from_chunk(chunk, {"title": "Method", "kind": "methods"},
                                       "A Paper")
    assert all(fact["type"] != "method" for fact in facts)


def test_answer_ok_uses_first_number_for_prose_gold():
    gold = "2,000 sentences in total (1,000 correct, 650 violations)"
    assert paper_pilot._answer_ok("2,000", gold)
    assert not paper_pilot._answer_ok("1,000", gold)
    assert paper_pilot._answer_ok("Qwen3-4B", "Qwen3-4B")


def test_answer_from_reads_per_sentence():
    text = ("We set batch size to 64 and context length 512. "
            "The corpus contains 2,396 samples from OracleVis.")
    assert paper_pilot._answer_from(text, {"type": "sample_size"}) == "2,396"


def test_grouped_metrics_rank_positive_first():
    perfect = paper_rank.grouped_metrics([0.9, 0.1, 0.8, 0.2],
                                         [1, 0, 1, 0], ["a", "a", "b", "b"])
    assert perfect["mrr"] == 1.0
    assert perfect["pairwise_accuracy"] == 1.0
    inverted = paper_rank.grouped_metrics([0.1, 0.9, 0.2, 0.8],
                                          [1, 0, 1, 0], ["a", "a", "b", "b"])
    assert inverted["mrr"] == 0.5
    assert inverted["pairwise_accuracy"] == 0.0
    assert inverted["groups"] == 2


def test_pairs_examples_keep_group_and_labels():
    rows = [{
        "id": "q1::neg1", "split": "train", "query": "q",
        "positive": {"text": "pos"}, "negative": {"text": "neg"},
    }]
    items = paper_rank.examples(rows, "train")
    assert [item["label"] for item in items] == [1, 0]
    assert items[0]["group"] == items[1]["group"] == "q1"
    assert paper_rank.examples(rows, "dev") == []


def _gold_question(**overrides):
    record = {
        "question_id": "q1", "type": "metric", "answerable": True,
        "quote": "The model reaches 91.2% accuracy on the test set.",
        "answer": "91.2", "unit": "%", "group": "", "page": 3,
        "extra": {"metric": "accuracy"},
    }
    record.update(overrides)
    return record


def test_verify_question_accepts_consistent_item():
    pages = {3: "Results. The model reaches 91.2% accuracy on the test set. Done."}
    ok, checks, flags = paper_pilot.verify_question(_gold_question(), pages, "")
    assert ok
    assert "quote_on_page" in checks and "answer_in_quote" in checks
    assert "answer_year" not in flags


def test_verify_question_rejects_wrong_page_or_repeated_answer():
    pages = {3: "Results. The model reaches 91.2% accuracy on the test set.",
             4: "Unrelated appendix text about data collection."}
    wrong = _gold_question(page=4)
    ok, _, flags = paper_pilot.verify_question(wrong, pages, "")
    assert not ok and flags == ["quote_not_on_page"]
    repeated = _gold_question(
        quote="Accuracy 91.2% on set A and 91.2% on set B.")
    ok, _, flags = paper_pilot.verify_question(repeated, {3: repeated["quote"]}, "")
    assert not ok and "answer_repeated" in flags


def test_verify_question_rejects_method_fragment():
    record = _gold_question(
        type="method", answer="the", unit="method",
        quote="For training we use the model described above.")
    ok, _, flags = paper_pilot.verify_question(record, {3: record["quote"]}, "")
    assert not ok and "method_fragment" in flags


def test_verify_absent_rejects_metric_present_in_paper():
    record = {"question_id": "q2", "type": "absent", "answerable": False,
              "extra": {"metric": "bleu"}}
    ok, checks, _ = paper_pilot.verify_question(
        record, {1: "We report BLEU scores on three datasets."}, "")
    assert not ok
    ok, checks, _ = paper_pilot.verify_question(
        record, {1: "We report accuracy only."}, "")
    assert ok and checks == ["metric_absent"]


def test_import_human_gold_merges_decisions(tmp_path):
    gold = [
        {"id": "q1", "type": "metric", "answer": "91.2", "page": 3,
         "verification": "machine_verified"},
        {"id": "q2", "type": "metric", "answer": "0.5", "page": 4,
         "verification": "machine_verified"},
        {"id": "q3", "type": "method", "answer": "BERT", "page": 5,
         "verification": "machine_verified"},
    ]
    path = tmp_path / "review.csv"
    path.write_text(
        "id,human_ok(1/0),corrected_answer,corrected_page,notes\n"
        "q1,1,,,ok\n"
        "q2,0,,,wrong object\n",
        encoding="utf-8")
    human, stats = paper_pilot.import_human_gold(gold, path)
    assert [item["id"] for item in human] == ["q1"]
    assert human[0]["verification"] == "human_verified"
    assert human[0]["reviewer"] == "user_attested_human"
    assert stats["accepted"] == 1 and stats["rejected"] == 1
    assert stats["unfilled"] == 1


def test_import_human_gold_applies_corrections(tmp_path):
    gold = [{"id": "q1", "type": "metric", "answer": "91.2", "page": 3,
             "verification": "machine_verified"}]
    path = tmp_path / "review.csv"
    path.write_text(
        "id,human_ok(1/0),corrected_answer,corrected_page,notes\n"
        "q1,1,91.5,4,page off by one\n", encoding="utf-8")
    human, stats = paper_pilot.import_human_gold(gold, path)
    assert human[0]["answer"] == "91.5"
    assert human[0]["page"] == 4
    assert human[0]["corrected"] == {"answer": "91.5", "page": 4}
    assert stats["corrected"] == 1


def _snapshot_row(answerable=True, quote="We used 42 samples in total.",
                  answer="42", metric="bleu", candidates=None):
    candidates = candidates or [
        {"order": 1, "chunk_id": "c1", "asset_id": "a1", "location_id": "l1",
         "page": 1, "text": "We used 42 samples in total."},
        {"order": 2, "chunk_id": "c2", "asset_id": "a1", "location_id": "l1",
         "page": 2, "text": "second passage without the number"},
        {"order": 3, "chunk_id": "c3", "asset_id": "a2", "location_id": "l2",
         "page": 3, "text": "another paper"},
    ]
    return {
        "id": "q1", "type": "sample_size", "answerable": answerable,
        "query": "How many?", "gold_chunk": "c1" if answerable else None,
        "gold_asset": "a1" if answerable else None, "quote": quote,
        "answer": answer, "extra": {"metric": metric},
        "candidates": candidates,
        "baseline_items": [{"rank": 1, "chunk_id": "c1", "asset_id": "a1",
                            "location_id": "l1", "page": 1,
                            "text": "We used 42 samples in total."}],
    }


def test_candidate_flats_keep_two_and_rerank():
    row = _snapshot_row(candidates=[
        {"order": 1, "chunk_id": "c1", "asset_id": "a1", "location_id": "l1",
         "page": 1, "text": "one"},
        {"order": 2, "chunk_id": "c2", "asset_id": "a1", "location_id": "l1",
         "page": 2, "text": "two"},
        {"order": 3, "chunk_id": "c3", "asset_id": "a1", "location_id": "l1",
         "page": 3, "text": "three"},
        {"order": 4, "chunk_id": "c4", "asset_id": "a2", "location_id": "l2",
         "page": 4, "text": "four"},
    ])
    row["baseline_items"] = []
    flat_b, flat_c = paper_pilot._candidate_flats(
        row, {"c1": 0.1, "c2": 0.2, "c3": 0.9, "c4": 0.8})
    assert [item["chunk_id"] for item in flat_b] == ["c1", "c2", "c4"]
    assert [item["chunk_id"] for item in flat_c] == ["c3", "c2", "c4"]


def test_spearman_detects_query_independence():
    assert paper_pilot._spearman([1, 2, 3], [1, 2, 3]) == 1.0
    assert paper_pilot._spearman([1, 2, 3], [3, 2, 1]) == -1.0


def test_candidate_coverage_reports_all_levels():
    rows = [_snapshot_row()]
    coverage = paper_pilot.candidate_coverage(rows)
    assert coverage["answerable"] == 1
    assert coverage["chunk_hit"] == coverage["paper_hit"] == coverage["quote_hit"] == 1


def test_evaluate_arms_b_keeps_extra_passage():
    rows = [_snapshot_row()]
    result = paper_pilot.evaluate_arms(rows)
    assert result["summary"]["A"]["recall@5"] == 1.0
    assert result["summary"]["B"]["recall@5"] == 1.0
    assert result["summary"]["A"]["answer_cited"] == 1.0
    # 无答案题：候选里没有 "bleu ... 数字" 时不算误答
    absent = _snapshot_row(answerable=False, quote="", answer="")
    result = paper_pilot.evaluate_arms([absent])
    assert result["summary"]["A"]["no_answer"] == 1
    assert result["summary"]["A"]["false_answer"] == 0


def test_evaluate_arms_no_answer_flags_metric_assertion():
    row = _snapshot_row(answerable=False, quote="", answer="", metric="bleu",
                        candidates=[{"order": 1, "chunk_id": "c1",
                                     "asset_id": "a1", "location_id": "l1",
                                     "page": 1,
                                     "text": "Our bleu score is 31.2."}])
    row["baseline_items"] = [{"rank": 1, "chunk_id": "c1", "asset_id": "a1",
                              "location_id": "l1", "page": 1,
                              "text": "Our bleu score is 31.2."}]
    result = paper_pilot.evaluate_arms([row])
    assert result["summary"]["A"]["false_answer"] == 1
