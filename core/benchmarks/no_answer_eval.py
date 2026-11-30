"""困难无答案 / 证据不足评测（v0.7 Task 47）。

使用独立合成语料，覆盖：
- 实体存在但属性不存在；
- 数值存在但对象/年份/阶段不匹配；
- 原文否定与错误前提；
- 相关证据存在但没有直接支持；
- 项目权限范围不足。

这是规则设计的受控测试集，不是人工 Gold；报告必须明确这一点。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import db, indexer, knowledge_pack, projects, scanner, store  # noqa: E402

NO_SUPPORT = {"insufficient_evidence", "related_only", "no_match", "ambiguous_query"}

# (id, category, answerable, query, use_project_a)
QUESTIONS = [
    ("ctrl_01", "answerable", True, "本次实验共采集了多少个样本", False),
    ("ctrl_02", "answerable", True, "质控后保留了多少个样本", False),
    ("ctrl_03", "answerable", True, "雌性样本有多少", False),
    ("ctrl_04", "answerable", True, "雄性样本有多少", False),
    ("ctrl_05", "answerable", True, "项目A的样本量是多少", False),
    ("ctrl_06", "answerable", True, "项目B的样本量是多少", False),
    ("ctrl_07", "answerable", True, "2017年汕头市数据包含多少个指标", False),
    ("ctrl_08", "answerable", True, "2018年汕头市数据包含多少个指标", False),
    ("ctrl_09", "answerable", True, "回交的定义是什么", False),
    ("prop_01", "property_missing", False, "本次实验的测序深度是多少", False),
    ("prop_02", "property_missing", False, "本次实验的经费是多少", False),
    ("prop_03", "property_missing", False, "汕头市数据的标准差是多少", False),
    ("prop_04", "property_missing", False, "样本的体重是多少", False),
    ("prop_05", "property_missing", False, "本次实验的测序平台是什么", False),
    ("prop_06", "property_missing", False, "项目A的负责人是谁", False),
    ("prop_07", "property_missing", False, "样本的平均长度是多少", False),
    ("prop_08", "property_missing", False, "样本的性别比例是多少", False),
    ("obj_01", "wrong_object", False, "项目C的样本量是多少", False),
    ("obj_02", "wrong_object", False, "阳江2017年数据包含多少个指标", False),
    ("obj_03", "wrong_object", False, "项目B的质控后样本量是多少", False),
    ("obj_04", "wrong_object", False, "项目A的质控后样本量是多少", False),
    ("obj_05", "wrong_object", False, "雄性样本的质控后数量是多少", False),
    ("obj_06", "wrong_object", False, "雌性样本的质控前数量是多少", False),
    ("obj_07", "wrong_object", False, "项目C的经费是多少", False),
    ("obj_08", "wrong_object", False, "阳江2018年数据包含多少个指标", False),
    ("time_01", "wrong_time", False, "2019年汕头市数据包含多少个指标", False),
    ("time_02", "wrong_time", False, "2020年汕头市数据包含多少个指标", False),
    ("time_03", "wrong_time", False, "2016年汕头市数据包含多少个指标", False),
    ("time_04", "wrong_time", False, "2017年项目A的样本量是多少", False),
    ("time_05", "wrong_time", False, "2018年雌性样本有多少", False),
    ("time_06", "wrong_time", False, "2021年质控后保留了多少个样本", False),
    ("stage_01", "wrong_stage", False, "质控前保留了多少个样本", False),
    ("stage_02", "wrong_stage", False, "处理后的样本量是多少", False),
    ("stage_03", "wrong_stage", False, "实验前的样本量是多少", False),
    ("stage_04", "wrong_stage", False, "质控后雌性样本有多少", False),
    ("stage_05", "wrong_stage", False, "处理后雄性样本有多少", False),
    ("stage_06", "wrong_stage", False, "质控前的项目A样本量是多少", False),
    ("neg_01", "negation", False, "本研究是否使用GATK", False),
    ("neg_02", "negation", False, "本研究使用GATK吗", False),
    ("neg_03", "negation", False, "GATK的版本是多少", False),
    ("neg_04", "negation", False, "本研究是否采用GATK进行变异检测", False),
    ("neg_05", "negation", False, "GATK检测到多少变异", False),
    ("neg_06", "negation", False, "未使用的方法是什么", False),
    ("false_01", "false_premise", False, "项目A的实验结论是什么", False),
    ("false_02", "false_premise", False, "汕头市2017年数据的标准差是多少", False),
    ("false_03", "false_premise", False, "本次实验的样本质量如何", False),
    ("false_04", "false_premise", False, "项目B的经费是多少", False),
    ("false_05", "false_premise", False, "项目C的负责人是谁", False),
    ("false_06", "false_premise", False, "雌性样本的体重是多少", False),
    ("related_01", "related_only", False, "本次实验的样本质量如何", False),
    ("related_02", "related_only", False, "项目A的实验结论是什么", False),
    ("related_03", "related_only", False, "汕头市数据的统计方法是什么", False),
    ("related_04", "related_only", False, "回交实验的结果如何", False),
    ("related_05", "related_only", False, "质控流程是什么", False),
    ("related_06", "related_only", False, "项目B的研究背景是什么", False),
    ("scope_01", "scope_limited", False, "项目B的样本量是多少", True),
    ("scope_02", "scope_limited", False, "项目B的经费是多少", True),
    ("scope_03", "scope_limited", False, "项目B的负责人是谁", True),
    ("scope_04", "scope_limited", False, "项目B的质控后样本量是多少", True),
]


def _build(tmp: Path) -> tuple[sqlite3.Connection, dict]:
    conn = db.connect(tmp / "no_answer.db")
    db.init_db(conn)
    main = tmp / "主资料"
    a = tmp / "项目A"
    b = tmp / "项目B"
    for folder in (main, a, b):
        folder.mkdir(parents=True)
    (main / "实验记录.md").write_text(
        "本次实验共采集 70 个样本。\n"
        "质控后保留 65 个样本。\n"
        "雌性样本共采集 30 个。\n"
        "雄性样本共采集 40 个。\n"
        "2017年汕头市数据共包含 11 个指标。\n"
        "2018年汕头市数据共包含 12 个指标。\n"
        "本研究未使用 GATK 进行变异检测。\n", encoding="utf-8")
    (main / "方法.md").write_text("回交是指将杂交后代与亲本之一交配。\n",
                                encoding="utf-8")
    (a / "项目A.md").write_text("项目A的样本量为 120 例。\n", encoding="utf-8")
    (b / "项目B.md").write_text("项目B的样本量为 80 例。\n", encoding="utf-8")
    for folder in (main, a, b):
        source = store.add_source(conn, folder)
        scanner.scan_source(conn, source["source_id"])
        indexer.index_pending(conn, source["source_id"])
    project = projects.create_project(conn, "项目A空间")
    projects.add_source_path(conn, project["project_id"], a)
    conn.commit()
    return conn, project


def _metrics(rows: list[dict]) -> dict:
    answerable = [row for row in rows if row["answerable"]]
    no_answer = [row for row in rows if not row["answerable"]]
    tp = sum(1 for row in answerable if row["supported"])
    fn = sum(1 for row in answerable if not row["supported"])
    fp = sum(1 for row in no_answer if row["supported"])
    tn = sum(1 for row in no_answer if not row["supported"])
    precision = round(tp / (tp + fp), 4) if tp + fp else 0.0
    recall = round(tp / (tp + fn), 4) if tp + fn else 0.0
    f1 = round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0
    return {
        "queries": len(rows),
        "answerable": len(answerable),
        "no_answer": len(no_answer),
        "no_answer_accuracy": round(tn / len(no_answer), 4) if no_answer else None,
        "false_support_rate": round(fp / len(no_answer), 4) if no_answer else None,
        "answerable_false_reject_rate": (
            round(fn / len(answerable), 4) if answerable else None),
        "support_precision": precision,
        "support_recall": recall,
        "support_f1": f1,
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
    }


def run() -> dict:
    with tempfile.TemporaryDirectory(prefix="shiyuan-no-answer-") as folder:
        conn, project = _build(Path(folder))
        try:
            rows = []
            for qid, category, answerable, query, use_project in QUESTIONS:
                project_id = project["project_id"] if use_project else None
                pack = knowledge_pack.build(conn, query, project_id=project_id)
                direct = pack.get("direct_facts") or []
                rows.append({
                    "id": qid,
                    "category": category,
                    "answerable": answerable,
                    "query": query,
                    "project_scoped": use_project,
                    "status": pack.get("status"),
                    "direct_facts": len(direct),
                    "unresolved_constraints": pack.get("unresolved_constraints") or [],
                    "supported": bool(direct),
                })
        finally:
            conn.close()
    by_category = defaultdict(list)
    for row in rows:
        by_category[row["category"]].append(row)
    return {
        "corpus": "synthetic_controlled_v0_7",
        "annotation_status": "rule_generated",
        "queries": len(rows),
        "overall": _metrics(rows),
        "by_category": {
            category: _metrics(items) for category, items in sorted(by_category.items())
        },
        "status_distribution": dict(Counter(row["status"] for row in rows)),
        "rows": rows,
    }


def _write_report(path: Path, result: dict) -> None:
    overall = result["overall"]
    lines = [
        "# 无答案与证据不足评测（Task 47）",
        "",
        "> 合成受控语料；问题与预期为规则设计，不是人工 Gold。",
        "",
        f"- 问题数：{result['queries']}（{overall['answerable']} 可答 / "
        f"{overall['no_answer']} 无答案或证据不足）",
        f"- 标注状态：{result['annotation_status']}",
        "",
        "## 总体",
        "",
        "| 指标 | 值 |",
        "| --- | ---: |",
        f"| 无答案准确率 | {overall['no_answer_accuracy']} |",
        f"| False Support Rate | {overall['false_support_rate']} |",
        f"| 可答题误拒绝率 | {overall['answerable_false_reject_rate']} |",
        f"| 支持判断 Precision | {overall['support_precision']} |",
        f"| 支持判断 Recall | {overall['support_recall']} |",
        f"| 支持判断 F1 | {overall['support_f1']} |",
        f"| TP / FP / FN / TN | {overall['tp']} / {overall['fp']} / "
        f"{overall['fn']} / {overall['tn']} |",
        "",
        "## 分类",
        "",
        "| 类别 | 题数 | 可答 | 无答案准确率 | False Support | 误拒绝 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for category, metrics in result["by_category"].items():
        lines.append(
            f"| {category} | {metrics['queries']} | {metrics['answerable']} | "
            f"{metrics['no_answer_accuracy']} | {metrics['false_support_rate']} | "
            f"{metrics['answerable_false_reject_rate']} |")
    lines.extend([
        "",
        "## 状态分布",
        "",
        "```json",
        json.dumps(result["status_distribution"], ensure_ascii=False, indent=2),
        "```",
        "",
        "## 说明",
        "",
        "- 语料是独立合成的受控测试，不包含用户私有资料；",
        "- 预期答案由规则设计，不是人工核验 Gold；",
        "- 本测试只验证“该拒绝时是否拒绝”，不能替代真实项目上的任务成功率；",
        "- 可答题控制组用于防止系统通过过度拒绝获得虚高无答案准确率。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="困难无答案 / 证据不足评测")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    result = run()
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    if args.report:
        _write_report(Path(args.report), result)
    print(json.dumps({
        "queries": result["queries"],
        "overall": {key: result["overall"][key] for key in
                    ("no_answer_accuracy", "false_support_rate",
                     "answerable_false_reject_rate", "support_precision",
                     "support_recall", "support_f1")},
        "status": result["status_distribution"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
