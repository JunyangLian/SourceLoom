"""KnowledgeAtom 质量评测（v0.7 Task 44）。

目标：
- 用独立 Gold Atom 结构评价抽取质量，而不是只看 coverage；
- 严格匹配与合理等价匹配分开报告；
- 没有人工 Gold 时，只生成 rule_verified 开发集，并明确标记不可宣称人工 Recall。

用法：
    cd core
    python -m benchmarks.atom_quality_eval `
      --dataset D:/ShiyuanData/evals/real_world_set.jsonl `
      --db D:/ShiyuanData/evals/baseline_v0_7/shiyuan.db `
      --snapshot --write-gold D:/ShiyuanData/evals/gold_atoms_dev.jsonl `
      --json D:/ShiyuanData/evals/atom_quality_dev.json `
      --report ../docs/benchmarks/atom_quality_v0_7.md
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import db  # noqa: E402

from benchmarks import knowledge_mode_eval as mode_eval  # noqa: E402
from benchmarks import retrieval_eval  # noqa: E402

STATUSES = ("human_verified", "llm_verified", "rule_verified", "unverified")

_UNIT_ALIASES = {
    "%": "percent", "％": "percent", "百分比": "percent", "百分点": "percentage_point",
    "mg": "mg", "毫克": "mg",
    "μg": "ug", "ug": "ug", "微克": "ug",
    "个": "count", "样本": "count", "例": "count",
}


def compact(text: str) -> str:
    return "".join((text or "").split()).lower()


def value_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def normalize_number(text: str) -> float | None:
    value = compact(text).replace("％", "%")
    if value.endswith("%"):
        value = value[:-1]
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", value):
        value = value.replace(",", "")
    elif re.fullmatch(r"-?\d+,\d+", value):
        value = value.replace(",", ".")
    try:
        return float(value)
    except ValueError:
        return None


def values_equal(gold, extracted, *, strict: bool) -> bool:
    left, right = compact(value_text(gold)), compact(value_text(extracted))
    if strict:
        return left == right
    if left == right:
        return True
    a, b = normalize_number(left), normalize_number(right)
    return a is not None and b is not None and abs(a - b) < 1e-9


def canonical_unit(value: str) -> str:
    # 单位大小写有语义：MB（兆字节）≠ Mb（兆比特），不能统一转小写。
    key = "".join((value or "").split())
    return _UNIT_ALIASES.get(key, key)


def units_equal(gold, extracted) -> bool:
    left, right = canonical_unit(gold or ""), canonical_unit(extracted or "")
    if not left and not right:
        return True
    return left == right


def text_equal(gold, extracted, *, strict: bool) -> bool:
    if gold is None or gold == "":
        return True
    left, right = compact(str(gold)), compact(str(extracted or ""))
    if strict:
        return left == right
    return left in right or right in left


def atom_matches(gold: dict, atom: dict, *, strict: bool) -> bool:
    if gold.get("asset_id") and gold["asset_id"] not in atom.get("evidence_assets", set()):
        return False
    if gold.get("value") is not None and not values_equal(
            gold["value"], atom.get("value"), strict=strict):
        return False
    if gold.get("unit") and not units_equal(gold["unit"], atom.get("unit")):
        return False
    if gold.get("subject") and not text_equal(
            gold["subject"], atom.get("subject"), strict=strict):
        return False
    if gold.get("predicate") and not text_equal(
            gold["predicate"], atom.get("predicate"), strict=strict):
        return False
    if gold.get("knowledge_type") and gold["knowledge_type"] != atom.get("knowledge_type"):
        return False
    return True


def evidence_contains(gold: dict, atom: dict) -> bool:
    quote = compact(" ".join(atom.get("quotes") or []))
    if not quote:
        return False
    if gold.get("value") is not None:
        value = compact(value_text(gold["value"]))
        if value and value in quote:
            return True
    for ref in gold.get("evidence_refs") or []:
        expected = compact(ref.get("quote") or "")
        if expected and (expected in quote or quote in expected):
            return True
    return False


def evaluate_atoms(extracted: list[dict], gold: list[dict], *,
                   strict: bool) -> dict:
    """一对一贪心匹配；返回指标与匹配对。"""
    used: set[int] = set()
    pairs: list[tuple[dict, dict]] = []
    for item in gold:
        for index, atom in enumerate(extracted):
            if index in used:
                continue
            if atom_matches(item, atom, strict=strict):
                used.add(index)
                pairs.append((item, atom))
                break

    def rate(pairs_subset, field: str) -> float | None:
        values = [(g, a) for g, a in pairs_subset if g.get(field) not in (None, "")]
        if not values:
            return None
        if field == "unit":
            return round(sum(1 for g, a in values if units_equal(g[field], a.get(field)))
                         / len(values), 4)
        if field == "value":
            return round(sum(1 for g, a in values if values_equal(
                g[field], a.get(field), strict=not strict)) / len(values), 4)
        return round(sum(1 for g, a in values if text_equal(
            g[field], a.get(field), strict=not strict)) / len(values), 4)

    precision = round(len(pairs) / len(extracted), 4) if extracted else 0.0
    recall = round(len(pairs) / len(gold), 4) if gold else 0.0
    f1 = (round(2 * precision * recall / (precision + recall), 4)
          if precision + recall else 0.0)
    scalar_atoms = [
        atom for atom in extracted
        if not isinstance(atom.get("value"), (dict, list)) and value_text(atom.get("value"))
    ]
    unsupported = [
        atom for atom in scalar_atoms
        if not any(compact(value_text(atom["value"])) in compact(quote)
                   for quote in atom.get("quotes") or [])
    ]
    return {
        "strict": strict,
        "gold": len(gold),
        "extracted": len(extracted),
        "matched": len(pairs),
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "subject_accuracy": rate(pairs, "subject"),
        "predicate_accuracy": rate(pairs, "predicate"),
        "value_accuracy": rate(pairs, "value"),
        "unit_accuracy": rate(pairs, "unit"),
        "evidence_accuracy": (
            round(sum(1 for g, a in pairs if evidence_contains(g, a)) / len(pairs), 4)
            if pairs else None),
        "qualifier_preservation": None,
        "polarity_accuracy": None,
        "modality_accuracy": None,
        "wrong_merge_rate": None,
        "unsupported_claim_rate": (
            round(len(unsupported) / len(scalar_atoms), 4) if scalar_atoms else None),
        "unsupported_claims": len(unsupported),
        "scalar_atoms": len(scalar_atoms),
        "matches": [
            {"gold_id": g.get("gold_id"), "atom_id": a.get("atom_id"),
             "asset_id": g.get("asset_id"), "value": value_text(g.get("value"))}
            for g, a in pairs
        ],
    }


def _resolve_asset(conn: sqlite3.Connection, token: str) -> str | None:
    if not token:
        return None
    row = conn.execute(
        "SELECT asset_id FROM asset_locations WHERE path = ?"
        " AND availability = 'AVAILABLE' LIMIT 1", (token,)).fetchone()
    if row is not None:
        return row["asset_id"]
    name = Path(token).name
    row = conn.execute(
        "SELECT asset_id FROM asset_locations WHERE path LIKE ?"
        " AND availability = 'AVAILABLE' LIMIT 1", (f"%{name}",)).fetchone()
    return row["asset_id"] if row is not None else None


def build_dev_gold(conn: sqlite3.Connection, dataset: list[dict]) -> list[dict]:
    """从已有 llm_verified 问题集生成 rule_verified 开发集，不是人工 Gold。"""
    gold: list[dict] = []
    for item in dataset:
        if not item.get("answerable", item.get("type") != "no_answer"):
            continue
        facts = [str(fact) for fact in item.get("required_facts") or []
                 if str(fact).strip()]
        evidences = item.get("gold_evidence") or []
        if not facts or not evidences:
            continue
        for index, fact in enumerate(facts):
            chosen = None
            asset_id = None
            fallback = None
            for evidence in evidences:
                candidate = _resolve_asset(
                    conn, evidence.get("asset") or evidence.get("path") or "")
                if not candidate:
                    continue
                entry = (evidence, candidate)
                if compact(fact) in compact(evidence.get("quote") or ""):
                    chosen, asset_id = entry
                    break
                if fallback is None:
                    fallback = entry
            if chosen is None and fallback is not None:
                chosen, asset_id = fallback
            if not chosen:
                continue
            quote = chosen.get("quote") or ""
            status = ("rule_verified" if compact(fact) in compact(quote)
                      else "unverified")
            gold.append({
                "gold_id": f"gatom_{item.get('question_id') or 'q'}_{index}",
                "asset_id": asset_id,
                "content_version": None,
                "knowledge_type": None,
                "subject": None,
                "predicate": None,
                "value": fact,
                "unit": None,
                "qualifiers": {},
                "polarity": None,
                "modality": None,
                "evidence_refs": [{
                    "asset": chosen.get("asset") or chosen.get("path"),
                    "page": chosen.get("page"),
                    "sheet": chosen.get("sheet"),
                    "char_start": chosen.get("char_start"),
                    "char_end": chosen.get("char_end"),
                    "quote": quote,
                }],
                "source_excerpt": quote,
                "acceptable_alternatives": [],
                "annotation_status": status,
                "annotation_notes": (
                    "由 llm_verified 问题集的 required_facts + gold_evidence "
                    "规则校验生成；非人工 Gold，不能用于宣称人工 Recall。"
                ),
                "annotator": "rule:atom_quality_eval",
            })
    return gold


def build_review_queue(conn: sqlite3.Connection, limit: int = 80) -> list[dict]:
    """从已抽取原子生成人工核对队列；队列项是 pending，不是 Gold。"""
    queue: list[dict] = []
    for atom in sorted(load_atoms(conn), key=lambda item: item["atom_id"])[:limit]:
        assets = sorted(atom["evidence_assets"])
        queue.append({
            "gold_id": f"review_{atom['atom_id']}",
            "asset_id": assets[0] if assets else None,
            "content_version": None,
            "knowledge_type": atom["knowledge_type"],
            "subject": atom["subject"],
            "predicate": atom["predicate"],
            "value": atom["value"],
            "unit": atom["unit"],
            "qualifiers": {},
            "polarity": None,
            "modality": None,
            "evidence_refs": [{"quote": quote} for quote in atom["quotes"][:1]],
            "source_excerpt": atom["quotes"][0] if atom["quotes"] else "",
            "acceptable_alternatives": [],
            "annotation_status": "pending",
            "annotation_notes": (
                "待人工核对原文、主体、谓词、限定条件、否定与单位；"
                "核对前不得晋升为 Gold，也不得计入正式指标。"
            ),
            "annotator": "",
        })
    return queue


def load_atoms(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT a.*, e.asset_id AS evidence_asset, e.quote AS evidence_quote"
        " FROM knowledge_atoms a"
        " JOIN knowledge_atom_evidence e ON e.atom_id = a.atom_id"
        " WHERE a.lifecycle_status = 'active'"
        " ORDER BY a.atom_id").fetchall()
    atoms: dict[str, dict] = {}
    for row in rows:
        atom_id = row["atom_id"]
        atom = atoms.get(atom_id)
        if atom is None:
            try:
                value = json.loads(row["value_json"]) if row["value_json"] else None
            except ValueError:
                value = row["value_json"]
            atom = {
                "atom_id": atom_id,
                "knowledge_type": row["knowledge_type"],
                "subject": row["subject"],
                "predicate": row["predicate"],
                "value": value,
                "value_type": row["value_type"],
                "unit": row["unit"],
                "statement": row["statement"],
                "evidence_assets": set(),
                "quotes": [],
            }
            atoms[atom_id] = atom
        atom["evidence_assets"].add(row["evidence_asset"])
        if row["evidence_quote"]:
            atom["quotes"].append(row["evidence_quote"])
    return list(atoms.values())


def _snapshot(db_path: Path) -> tuple[Path, Path]:
    workdir = Path(tempfile.mkdtemp(prefix="shiyuan-atoms-", dir=str(db_path.parent)))
    target = workdir / "snapshot.db"
    source = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    return target, workdir


def _write_report(path: Path, result: dict) -> None:
    status = result["gold_status"]
    strict = result["strict"]
    equivalent = result["equivalent"]
    lines = [
        "# KnowledgeAtom 质量评测（Task 44 开发集）",
        "",
        "> 自动生成；当前 Gold 为 rule_verified 开发集，不是人工 Gold。",
        "",
        f"- 数据集：{result['dataset']}",
        f"- 数据库快照：临时副本（评测结束已删除）",
        f"- Gold 数量：{result['gold_total']}（{json.dumps(status, ensure_ascii=False)}）",
        f"- 抽取原子：{result['extracted_total']}（仅 gold 资产上的 active 原子）",
        f"- 抽取耗时：{result['extract_seconds']} s",
        "",
        "## 指标",
        "",
        "| 指标 | 严格匹配 | 合理等价匹配 |",
        "| --- | ---: | ---: |",
        f"| Knowledge Precision（Gold 不完整，仅下界） | {strict['precision']} | {equivalent['precision']} |",
        f"| Knowledge Recall | {strict['recall']} | {equivalent['recall']} |",
        f"| Knowledge F1 | {strict['f1']} | {equivalent['f1']} |",
        f"| Value Accuracy | {strict['value_accuracy']} | {equivalent['value_accuracy']} |",
        f"| Unit Accuracy | {strict['unit_accuracy']} | {equivalent['unit_accuracy']} |",
        f"| Evidence Accuracy | {strict['evidence_accuracy']} | {equivalent['evidence_accuracy']} |",
        f"| Subject Accuracy | {strict['subject_accuracy']} | {equivalent['subject_accuracy']} |",
        f"| Predicate Accuracy | {strict['predicate_accuracy']} | {equivalent['predicate_accuracy']} |",
        f"| Qualifier Preservation | not_measured | not_measured |",
        f"| Polarity Accuracy | not_measured | not_measured |",
        f"| Modality Accuracy | not_measured | not_measured |",
        f"| Wrong Merge Rate | not_measured | not_measured |",
        f"| Unsupported Claim Rate | {strict['unsupported_claim_rate']} | {equivalent['unsupported_claim_rate']} |",
        "",
        "## 说明",
        "",
        "- 当前 Gold 来自已有 llm_verified 问题集的 required_facts + gold_evidence，",
        "  仅校验“值能在引文中找到”，因此是 rule_verified 开发集；",
        "  不是人工 Gold，Recall 不代表全库真实召回。",
        "- Gold 只标注问题要求的 facts，不是 gold 资产上的全量知识；",
        "  因此 Precision 只是**下界**（未标注的正确原子会被算作未匹配），",
        "  不能当作知识准确率。",
        "- subject / predicate / qualifier / polarity / modality 没有 Gold 标注，",
        "  对应指标为 not_measured，不填 1.0 或 0。",
        "- 开发集只覆盖问题涉及的 gold 资产，不是 50–150 份文档的完整标注。",
        "- 要得到最终 Knowledge Precision / Recall，必须完成人工 Gold 标注后复跑；",
        "  当前结果只能用于发现抽取器缺陷和回归。",
        "",
        "## 失败类型（开发集观察）",
        "",
        "- 表格单元格 / 邻接值：当前 `table_extraction` 只抽表头字段，不逐单元格；",
        "  xlsx 资产常见 25 条左右表头/元数据原子，但问题要求的单元格值不会被抽出。",
        "- 空格/制表符分隔的 txt 表格：没有“为 / 是 / 达到”等句式，只产生文档元数据原子。",
        "- 句子中的数值陈述：能被 `numeric_statement_extractor` 抽出，但开发集中占比较低。",
        f"- 本次 Gold 匹配数只有 {strict['matched']} / {result['gold_total']}，说明现有抽取器覆盖不了",
        "  以表格单元格和邻接数值为主的问题；这是 Task 45 的直接输入，不是评测器故障。",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KnowledgeAtom 质量评测（Task 44）")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--db", default=None)
    parser.add_argument("--gold", default="", help="Gold Atom JSONL；为空则生成 rule_verified 开发集")
    parser.add_argument("--write-gold", default="", help="把开发集写到指定 JSONL")
    parser.add_argument("--write-review-queue", default="",
                        help="导出待人工核对的原子队列（pending，不是 Gold）")
    parser.add_argument("--review-limit", type=int, default=80)
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--snapshot", action="store_true", help="先复制一致性快照")
    parser.add_argument("--skip-extract", action="store_true", help="不重新抽取 gold 资产")
    args = parser.parse_args(argv)

    dataset = retrieval_eval.load_dataset(Path(args.dataset))
    db_path = Path(args.db) if args.db else Path("data/shiyuan.db")
    if not db_path.exists():
        raise SystemExit(f"数据库不存在：{db_path}")

    snapshot_dir: Path | None = None
    if args.snapshot:
        db_path, snapshot_dir = _snapshot(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        mode_eval._ensure_schema(conn)
        extract_seconds = 0.0
        if not args.skip_extract:
            extracted = mode_eval._extract_gold(conn, dataset)
            extract_seconds = extracted.get("seconds", 0.0)
        if args.gold:
            gold = [
                json.loads(line) for line in Path(args.gold).read_text(
                    encoding="utf-8").splitlines() if line.strip()
            ]
        else:
            gold = build_dev_gold(conn, dataset)
        if args.write_gold:
            target = Path(args.write_gold)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                "\n".join(json.dumps(item, ensure_ascii=False) for item in gold) + "\n",
                encoding="utf-8")
        gold_assets = {item["asset_id"] for item in gold if item.get("asset_id")}
        all_atoms = load_atoms(conn)
        if args.write_review_queue:
            queue = build_review_queue(conn, limit=max(1, args.review_limit))
            target = Path(args.write_review_queue)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                "\n".join(json.dumps(item, ensure_ascii=False) for item in queue) + "\n",
                encoding="utf-8")
        selected = [atom for atom in all_atoms
                    if atom["evidence_assets"] & gold_assets]
        strict = evaluate_atoms(selected, gold, strict=True)
        equivalent = evaluate_atoms(selected, gold, strict=False)
        result = {
            "dataset": str(args.dataset),
            "gold_total": len(gold),
            "gold_status": dict(Counter(item.get("annotation_status", "unverified")
                                        for item in gold)),
            "gold_complete": False,
            "precision_note": "Gold 只覆盖问题 required_facts，不是资产全量标注；Precision 仅为下界",
            "extracted_total": len(selected),
            "extract_seconds": extract_seconds,
            "strict": strict,
            "equivalent": equivalent,
        }
        if args.json:
            target = Path(args.json)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                              encoding="utf-8")
        if args.report:
            _write_report(Path(args.report), result)
        print(json.dumps({
            "gold": result["gold_total"],
            "extracted": result["extracted_total"],
            "status": result["gold_status"],
            "strict": {key: strict[key] for key in
                       ("precision", "recall", "f1", "value_accuracy",
                        "unit_accuracy", "evidence_accuracy",
                        "unsupported_claim_rate")},
            "equivalent": {key: equivalent[key] for key in
                           ("precision", "recall", "f1", "value_accuracy",
                            "unit_accuracy", "evidence_accuracy",
                            "unsupported_claim_rate")},
        }, ensure_ascii=False))
    finally:
        conn.close()
        if snapshot_dir is not None:
            shutil.rmtree(snapshot_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
