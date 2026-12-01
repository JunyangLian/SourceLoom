"""SourceLoom-KM v0.1 数据治理：schema、文档级切分、清单与人工复核导出。

设计约束（对应 v0.1 规格）：
- 先按原始文档/文档家族/来源切分，再做改写增强；增强样本只能进 train；
- frozen_test / out_of_domain_test 必须是 human_verified，不能拿模型复核冒充；
- 严格区分 human_verified / llm_verified / rule_verified / weakly_labeled；
- 44 条独立集只作 development 诊断，不是最终盲测集。

数据默认写到 D 盘，不提交仓库。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

VERIFIER_LABELS = {"supported", "contradicted", "insufficient", "ambiguous"}
ALIGNER_LABELS = {"direct_support", "partial_support", "related_only",
                  "constraint_mismatch", "uncertain"}
LABELS = {"verifier": VERIFIER_LABELS, "aligner": ALIGNER_LABELS}
SPLITS = {"train", "development", "frozen_test", "out_of_domain_test"}
PROVENANCE = {"human_verified", "llm_verified", "rule_verified",
              "weakly_labeled"}
REQUIRED = ("id", "task", "language", "domain", "doc_id", "family_id",
            "source", "license", "split", "premise", "claim", "label",
            "provenance", "annotator")


def validate_record(record: dict) -> list[str]:
    errors = []
    for key in REQUIRED:
        if not str(record.get(key) or "").strip():
            errors.append(f"missing:{key}")
    task = record.get("task")
    if task not in LABELS:
        errors.append("bad_task")
    elif record.get("label") not in LABELS[task]:
        errors.append("bad_label")
    if record.get("split") not in SPLITS:
        errors.append("bad_split")
    if record.get("provenance") not in PROVENANCE:
        errors.append("bad_provenance")
    if task == "aligner" and not str(record.get("query") or "").strip():
        errors.append("missing:query")
    if record.get("augmented") and record.get("split") != "train":
        errors.append("augmented_outside_train")
    return errors


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _sha256(records: list[dict]) -> str:
    payload = json.dumps(records, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def check(records: list[dict]) -> dict:
    errors = []
    for index, record in enumerate(records):
        for error in validate_record(record):
            errors.append(f"row{index}:{error}")
    doc_splits: dict[str, set[str]] = defaultdict(set)
    family_splits: dict[str, set[str]] = defaultdict(set)
    task_splits: dict[str, Counter] = defaultdict(Counter)
    for record in records:
        doc_splits[str(record.get("doc_id"))].add(str(record.get("split")))
        family_splits[str(record.get("family_id"))].add(
            str(record.get("split")))
        task_splits[str(record.get("task"))][str(record.get("split"))] += 1
    leaks = {key: sorted(value) for key, value in doc_splits.items()
             if len(value) > 1}
    family_leaks = {key: sorted(value) for key, value in family_splits.items()
                    if len(value) > 1}
    if leaks:
        errors.append(f"doc_leak:{len(leaks)}")
    if family_leaks:
        errors.append(f"family_leak:{len(family_leaks)}")
    for record in records:
        if (record.get("split") in {"frozen_test", "out_of_domain_test"}
                and record.get("provenance") != "human_verified"):
            errors.append(f"frozen_not_human:{record.get('id')}")
    manifest = {
        "rows": len(records),
        "splits": dict(Counter(str(record.get("split")) for record in records)),
        "tasks": dict(Counter(str(record.get("task")) for record in records)),
        "task_splits": {task: dict(counter)
                        for task, counter in task_splits.items()},
        "labels": dict(Counter(str(record.get("label")) for record in records)),
        "provenance": dict(Counter(str(record.get("provenance"))
                                  for record in records)),
        "languages": dict(Counter(str(record.get("language"))
                                  for record in records)),
        "domains": dict(Counter(str(record.get("domain"))
                                for record in records)),
        "licenses": dict(Counter(str(record.get("license"))
                                 for record in records)),
        "augmented": sum(1 for record in records if record.get("augmented")),
        "human_verified": sum(1 for record in records
                              if record.get("provenance") == "human_verified"),
        "doc_leaks": leaks,
        "family_leaks": family_leaks,
        "sha256": {split: _sha256([record for record in records
                                   if record.get("split") == split])
                   for split in sorted({str(record.get("split"))
                                        for record in records})},
        "errors": errors,
    }
    manifest["ok"] = not errors
    return manifest


def build_seed(out: Path) -> dict:
    from benchmarks import independent_claims_eval as independent

    records = []
    for index, (doc, claim, label, category) in enumerate(independent.PAIRS):
        records.append({
            "id": f"km_dev_{index:03d}",
            "task": "verifier",
            "language": "zh",
            "domain": "controlled",
            "doc_id": doc,
            "family_id": doc,
            "source": "independent_claims_v0_7",
            "license": "AI-authored-controlled",
            "split": "development",
            "premise": independent.DOCS[doc],
            "claim": claim,
            "query": "",
            "label": "supported" if label == 1 else "contradicted",
            "provenance": "rule_verified",
            "annotator": "independent_claims_eval",
            "notes": category,
            "augmented": False,
            "parent_id": "",
        })
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    return check(records)


def _stratified_sample(rows: list[dict], sample: int) -> list[dict]:
    """按（标签, 来源）轮转抽样，兼顾标签与来源覆盖，结果确定。"""
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for record in sorted(
            rows, key=lambda item: hashlib.sha1(
                str(item.get("id")).encode("utf-8")).hexdigest()):
        key = (str(record.get("label")), str(record.get("source")))
        groups[key].append(record)
    picked: list[dict] = []
    while len(picked) < sample:
        progressed = False
        for key in sorted(groups):
            queue = groups[key]
            if queue and len(picked) < sample:
                picked.append(queue.pop(0))
                progressed = True
        if not progressed:
            break
    return sorted(picked, key=lambda item: str(item.get("id")))


def export_review(records: list[dict], split: str, out: Path,
                  sample: int = 0, task: str = "") -> dict:
    rows = [record for record in records if record.get("split") == split
            and (not task or record.get("task") == task)]
    if 0 < sample < len(rows):
        rows = _stratified_sample(rows, sample)
    out.parent.mkdir(parents=True, exist_ok=True)
    fields = ("id", "task", "language", "domain", "source", "premise",
              "query", "claim", "allowed_labels", "reviewer_id",
              "reviewer_label", "reviewer_note")
    with out.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for record in rows:
            writer.writerow({
                "id": record["id"], "task": record["task"],
                "language": record["language"], "domain": record["domain"],
                "source": record["source"], "premise": record["premise"],
                "query": record.get("query", ""), "claim": record["claim"],
                "allowed_labels": "|".join(sorted(LABELS[record["task"]])),
                "reviewer_id": "", "reviewer_label": "", "reviewer_note": "",
            })
    return {"split": split, "rows": len(rows), "out": str(out)}


def import_review(csv_path: Path, records: list[dict], out: Path, *,
                  split: str = "frozen_test") -> dict:
    """把人工复核 CSV 转成 human_verified 冻结集；只接受合法标签。"""
    by_id = {str(record.get("id")): record for record in records}
    imported = []
    skipped = 0
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            label = str(row.get("reviewer_label") or "").strip()
            record = by_id.get(str(row.get("id") or ""))
            if not label or record is None:
                skipped += 1
                continue
            if label not in LABELS[record["task"]]:
                skipped += 1
                continue
            updated = dict(record)
            updated.update({
                "label": label, "split": split,
                "provenance": "human_verified",
                "annotator": (str(row.get("reviewer_id") or "").strip()
                              or "human_reviewer"),
                "notes": str(row.get("reviewer_note") or "")[:200],
                "augmented": False, "parent_id": "",
            })
            if validate_record(updated):
                skipped += 1
                continue
            imported.append(updated)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in imported) + "\n", encoding="utf-8")
    return {"rows": len(imported), "skipped": skipped, "split": split,
            "out": str(out)}


def check_review(csv_path: Path, records: list[dict], *,
                 size: int = 40) -> dict:
    """审计人工审查包：ID 完整性、来源切分、与 train 的文本重叠。"""
    from benchmarks import km_leak_check

    by_id = {str(record.get("id")): record for record in records}
    train_pool: set[bytes] = set()
    for record in records:
        if record.get("split") == "train":
            train_pool |= km_leak_check.row_shingles(record, size)

    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    seen: set[str] = set()
    duplicates: list[str] = []
    unknown: list[str] = []
    resolved: list[dict] = []
    for row in rows:
        value = str(row.get("id") or "").strip()
        if value in seen:
            duplicates.append(value)
            continue
        seen.add(value)
        record = by_id.get(value)
        if record is None:
            unknown.append(value)
            continue
        resolved.append(record)

    overlaps = []
    for record in resolved:
        shared = (km_leak_check.row_shingles(record, size)
                  & train_pool)
        if shared:
            overlaps.append({"id": record.get("id"),
                             "task": record.get("task"),
                             "shared_shingles": len(shared)})

    filled = [row for row in rows
              if str(row.get("reviewer_label") or "").strip()]
    illegal = [str(row.get("id")) for row in filled
               if str(row.get("reviewer_label")).strip()
               not in LABELS.get(str(by_id.get(str(row.get("id")), {})
                                     .get("task")), set())]

    issues = []
    if unknown:
        issues.append(f"unknown_id:{len(unknown)}")
    if duplicates:
        issues.append(f"duplicate_id:{len(duplicates)}")
    if overlaps:
        issues.append(f"train_overlap:{len(overlaps)}")
    not_development = sum(1 for record in resolved
                          if record.get("split") != "development")
    if not_development:
        issues.append(f"not_development:{not_development}")
    augmented = sum(1 for record in resolved if record.get("augmented"))
    if augmented:
        issues.append(f"augmented:{augmented}")
    if illegal:
        issues.append(f"illegal_reviewer_label:{len(illegal)}")
    empty_premise = sum(1 for record in resolved
                        if not str(record.get("premise") or "").strip())
    if empty_premise:
        issues.append(f"empty_premise:{empty_premise}")

    return {
        "path": str(csv_path),
        "size": size,
        "rows": len(rows),
        "filled": len(filled),
        "tasks": dict(Counter(str(record.get("task")) for record in resolved)),
        "languages": dict(Counter(str(record.get("language"))
                                 for record in resolved)),
        "sources": dict(Counter(str(record.get("source"))
                                for record in resolved)),
        "gold_labels": dict(Counter(str(record.get("label"))
                                    for record in resolved)),
        "provenance": dict(Counter(str(record.get("provenance"))
                                   for record in resolved)),
        "unknown_ids": unknown,
        "duplicate_ids": duplicates,
        "overlaps": overlaps,
        "illegal_reviewer_labels": illegal,
        "issues": issues,
        "ok": not issues,
    }


def _review_report(path: Path, results: list[dict]) -> None:
    lines = [
        "# 人工审查包审计",
        "",
        "- 审查包为标签盲化 CSV：不含模型/原始标签，标签由人工填写；",
        "- 审计项：ID 是否存在、是否重复、是否来自 development、是否含增强样本、"
        "是否与 train 存在 40 字文本重叠；",
        "- 复现：`python -m benchmarks.km_dataset --check <data.jsonl> "
        "--check-review <csv...> --review-report <本文件>`；",
        "",
        "| 文件 | 行数 | 已填 | 任务 | 语言 | 隐藏标签 | 问题 |",
        "| --- | ---: | ---: | --- | --- | --- | --- |",
    ]
    for item in results:
        lines.append(
            f"| `{Path(item['path']).name}` | {item['rows']} | "
            f"{item['filled']} | {item['tasks']} | {item['languages']} | "
            f"{item['gold_labels']} | "
            f"{', '.join(item['issues']) or '无'} |")
    lines.extend(["", "## 明细", ""])
    for item in results:
        lines.extend([f"### {Path(item['path']).name}", ""])
        lines.append(f"- 来源：{item['sources']}；")
        lines.append(f"- 原始标注等级：{item['provenance']}；")
        lines.append(f"- 与 train 重叠：{len(item['overlaps'])} 条")
        for row in item["overlaps"][:20]:
            lines.append(f"  - `{row['id']}` 共享 shingle {row['shared_shingles']}")
        lines.append("")
    lines.extend([
        "## 标注规则",
        "",
        "| 任务 | 合法标签（只能从 `allowed_labels` 中选） |",
        "| --- | --- |",
        "| verifier | " + ", ".join(sorted(VERIFIER_LABELS)) + " |",
        "| aligner | " + ", ".join(sorted(ALIGNER_LABELS)) + " |",
        "",
        "## 说明",
        "",
        "- 隐藏标签分布只用于审计抽样覆盖，不能展示给标注者；",
        "- 与 train 重叠的条目必须剔除后再用于验收；",
        "- 本检查只读本地数据。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def _report(path: Path, manifest: dict) -> None:
    lines = [
        "# SourceLoom-KM v0.1 数据清单（Phase A）",
        "",
        f"- 样本：{manifest['rows']}；切分：{manifest['splits']}；",
        f"- 任务：{manifest['tasks']}；标签：{manifest['labels']}；",
        f"- 来源等级：{manifest['provenance']}；语言：{manifest['languages']}；",
        f"- 许可证：{manifest['licenses']}；增强样本：{manifest['augmented']}；",
        f"- 人工核验：{manifest['human_verified']}；",
        f"- 文档泄漏：{len(manifest['doc_leaks'])}；家族泄漏："
        f"{len(manifest['family_leaks'])}；",
        f"- 校验：{'通过' if manifest['ok'] else '失败'}",
        "",
        "## 数据缺口",
        "",
    ]
    warnings = []
    if manifest["splits"].get("train", 0) < 5000:
        warnings.append("train 少于 5,000，Phase A 数据仍未达标")
    if manifest["human_verified"] == 0:
        warnings.append("human_verified 为 0，不能作为最终盲测或生产依据")
    if manifest["splits"].get("frozen_test", 0) < 200:
        warnings.append("frozen_test 少于 200，统计不确定性过高")
    if not manifest["tasks"].get("aligner"):
        warnings.append("尚无 aligner 数据，Aligner 训练未开始")
    else:
        aligner_frozen = manifest["task_splits"].get("aligner", {}).get(
            "frozen_test", 0)
        if aligner_frozen < 200:
            warnings.append(
                f"aligner 冻结测试集不足 200（当前 {aligner_frozen}），"
                "需要人工 Gold")
    if not manifest["splits"].get("out_of_domain_test"):
        warnings.append("尚无 out_of_domain_test，领域外泛化未验证")
    if len(manifest["licenses"]) <= 1:
        warnings.append("来源/许可证过于单一，需补公开授权语料")
    if warnings:
        lines.extend(f"- {warning}" for warning in warnings)
    else:
        lines.append("- 无")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 44 条独立集仅作为 development 诊断，不是最终盲测集；",
        "- frozen_test / out_of_domain_test 必须 human_verified，模型复核不能替代；",
        "- frozen_test 的 500 条是 SNLI 原始人工标签，不是 SourceLoom 专项人工 Gold；",
        "- 增强样本只能进入 train，且必须在文档切分之后生成；",
        "- 文档/家族泄漏按 id 统计；跨来源文本重叠需另行运行 `benchmarks.km_leak_check`。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KM v0.1 数据治理")
    parser.add_argument("--build-seed", default="")
    parser.add_argument("--check", default="")
    parser.add_argument("--combine", nargs="+", default=[])
    parser.add_argument("--export-review", default="")
    parser.add_argument("--split", default="development")
    parser.add_argument("--sample", type=int, default=0,
                        help="人工复核抽样条数；0 表示导出整个 split")
    parser.add_argument("--task", choices=("verifier", "aligner"),
                        default=None, help="只导出指定任务")
    parser.add_argument("--import-review", default="",
                        help="导入人工复核 CSV")
    parser.add_argument("--check-review", nargs="+", default=[],
                        help="审计人工审查包 CSV（需配合 --check 指定数据）")
    parser.add_argument("--review-report", default="",
                        help="人工审查包审计报告路径")
    parser.add_argument("--review-out", default="",
                        help="人工复核转出的 JSONL 路径")
    parser.add_argument("--out", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    if args.check_review:
        if not args.check:
            print("--check-review 需要 --check <data.jsonl>", file=sys.stderr)
            return 2
        records = load(Path(args.check))
        results = [check_review(Path(path), records)
                   for path in args.check_review]
        if args.review_report:
            _review_report(Path(args.review_report), results)
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0 if all(item["ok"] for item in results) else 1
    if args.import_review:
        if not args.check or not args.review_out:
            print("--import-review 需要 --check 与 --review-out", file=sys.stderr)
            return 2
        summary = import_review(Path(args.import_review),
                                load(Path(args.check)),
                                Path(args.review_out), split=args.split)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0 if summary["rows"] else 1
    if args.build_seed:
        manifest = build_seed(Path(args.build_seed))
    elif args.combine:
        records = []
        for source in args.combine:
            records.extend(load(Path(source)))
        if not args.out:
            print("--combine 需要 --out", file=sys.stderr)
            return 2
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(
            "\n".join(json.dumps(record, ensure_ascii=False)
                      for record in records) + "\n", encoding="utf-8")
        manifest = check(records)
    elif args.check:
        manifest = check(load(Path(args.check)))
    else:
        print("需要 --build-seed、--combine 或 --check", file=sys.stderr)
        return 2
    if args.export_review:
        records = load(Path(args.check or args.out or args.build_seed))
        print(json.dumps(export_review(records, args.split,
                                       Path(args.export_review),
                                       sample=args.sample,
                                       task=args.task or ""),
                         ensure_ascii=False, indent=2))
    if args.report:
        _report(Path(args.report), manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if manifest["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
