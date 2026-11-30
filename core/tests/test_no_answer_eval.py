from __future__ import annotations

from benchmarks import no_answer_eval as na


def test_metrics_confusion_matrix():
    rows = [
        {"answerable": True, "supported": True},
        {"answerable": True, "supported": False},
        {"answerable": False, "supported": True},
        {"answerable": False, "supported": False},
    ]
    metrics = na._metrics(rows)
    assert metrics["no_answer_accuracy"] == 0.5
    assert metrics["false_support_rate"] == 0.5
    assert metrics["answerable_false_reject_rate"] == 0.5
    assert metrics["support_precision"] == 0.5
    assert metrics["support_recall"] == 0.5
    assert metrics["support_f1"] == 0.5
    assert (metrics["tp"], metrics["fp"], metrics["fn"], metrics["tn"]) == (1, 1, 1, 1)


def test_metrics_all_correct():
    rows = [
        {"answerable": True, "supported": True},
        {"answerable": False, "supported": False},
    ]
    metrics = na._metrics(rows)
    assert metrics["no_answer_accuracy"] == 1.0
    assert metrics["false_support_rate"] == 0.0
    assert metrics["answerable_false_reject_rate"] == 0.0
    assert metrics["support_f1"] == 1.0


def test_difficult_no_answer_harness_runs():
    result = na.run()
    assert result["queries"] >= 50
    assert result["overall"]["answerable"] >= 5
    assert result["overall"]["no_answer"] >= 40
    assert result["status_distribution"]
