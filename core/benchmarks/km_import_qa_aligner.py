"""从公开抽取式 QA 数据构造 Aligner 训练样本（CC BY-SA 4.0）。

数据源：
- `hfl/cmrc2018`（中文维基段落 + 人工问题，10,142/3,219/1,002）；
- `rajpurkar/squad_v2`（英文维基段落 + 人工问题，含不可回答样本）。

字段映射：query=问题，premise=上下文窗口，claim=候选知识句。
标签全部由确定性规则推导，记为 `rule_verified`，不冒充人工 Gold：

- direct_support：候选句包含标准答案；
- partial_support：问题含年份约束，候选句回答了实体但缺少年份；
- related_only：同段落的其他句子，或 SQuAD2 的不可回答问题；
- constraint_mismatch：把答案中的年份/数字改成冲突值；
- uncertain：暂无可靠规则，不生成。

切分以段落（context 哈希）为单位，训练段落出现在验证集时整段丢弃，避免泄漏。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

SENTENCE_ZH = re.compile(r"[。！？；]")
SENTENCE_EN = re.compile(r"[.!?](?=\s|$)")
YEAR = re.compile(r"(?:19|20)\d{2}")
YEAR_ANSWER = re.compile(r"^((?:19|20)\d{2})(年?)$")
NUMBER_ANSWER = re.compile(r"^(\d+(?:\.\d+)?)(%?)$")

CLAIM_LIMIT = {"zh": 180, "en": 320}
PREMISE_LIMIT = {"zh": 400, "en": 700}


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def sentences(text: str, language: str) -> list[tuple[int, int]]:
    pattern = SENTENCE_ZH if language == "zh" else SENTENCE_EN
    spans: list[tuple[int, int]] = []
    start = 0
    for match in pattern.finditer(text or ""):
        end = match.end()
        if end > start and text[start:end].strip():
            spans.append((start, end))
        start = end
    if start < len(text or "") and text[start:].strip():
        spans.append((start, len(text)))
    return spans


def _sentence_at(spans: list[tuple[int, int]], position: int) -> int | None:
    for index, (start, end) in enumerate(spans):
        if start <= position < end:
            return index
    return None


def _window(text: str, start: int, end: int, limit: int,
            anchor: int | None = None) -> str:
    """围绕候选句取上下文窗口，尽量保持完整并限制长度。"""
    if end - start >= limit:
        anchor = start if anchor is None else min(max(anchor, start), end - 1)
        left = max(start, anchor - limit // 2)
        right = min(len(text), left + limit)
        left = max(0, right - limit)
        return text[left:right].strip()
    pad = (limit - (end - start)) // 2
    left = max(0, start - pad)
    right = min(len(text), left + limit)
    left = max(0, right - limit)
    return text[left:right].strip()


def _claim(text: str, start: int, end: int, anchor: int,
           limit: int) -> str | None:
    """截取候选句；超长时以答案位置为中心，保证答案仍在句内。"""
    if end - start <= limit:
        return text[start:end].strip()
    left = max(start, anchor - limit // 3)
    right = min(end, left + limit)
    left = max(start, right - limit)
    piece = text[left:right].strip()
    return piece or None


def _mismatch_value(answer: str) -> str | None:
    match = YEAR_ANSWER.match(answer)
    if match:
        value = int(match.group(1)) + 1
        return None if value > 2099 else f"{value}{match.group(2)}"
    match = NUMBER_ANSWER.match(answer)
    if match:
        return f"{int(float(match.group(1))) + 1}{match.group(2)}"
    return None


def build_records(row: dict, *, language: str, domain: str,
                  split: str, index: int) -> list[dict]:
    context = str(row.get("context") or "")
    question = str(row.get("question") or "").strip()
    spans = sentences(context, language)
    if not question or not spans:
        return []
    family = _hash(context)
    answers = row.get("answers") or {}
    texts = [str(item).strip() for item in (answers.get("text") or [])]
    starts = list(answers.get("answer_start") or [])

    def record(kind: str, claim: str, premise: str, label: str,
               notes: str) -> dict:
        return {
            "id": f"{domain}_{split}_{index:04d}_{kind}",
            "task": "aligner",
            "language": language,
            "domain": domain,
            "doc_id": family,
            "family_id": family,
            "source": domain,
            "license": "CC-BY-SA-4.0",
            "split": split,
            "premise": premise,
            "claim": claim,
            "query": question,
            "label": label,
            "provenance": "rule_verified",
            "annotator": "rule_alignment_v0_1",
            "notes": notes,
            "augmented": False,
            "parent_id": "",
        }

    if not texts or not starts:
        # SQuAD2 不可回答：给一个同段落候选句，标为 related_only
        sentence_index = index % len(spans)
        start, end = spans[sentence_index]
        claim = _claim(context, start, end, start, CLAIM_LIMIT[language])
        if not claim:
            return []
        return [record("unanswerable", claim,
                       _window(context, start, end, PREMISE_LIMIT[language]),
                       "related_only", "unanswerable")]

    answer = texts[0]
    start = int(starts[0])
    sentence_index = _sentence_at(spans, start)
    if sentence_index is None or not answer:
        return []
    sent_start, sent_end = spans[sentence_index]
    claim = _claim(context, sent_start, sent_end, start,
                   CLAIM_LIMIT[language])
    if not claim or _norm(answer) not in _norm(claim):
        return []
    premise = _window(context, sent_start, sent_end, PREMISE_LIMIT[language],
                      anchor=start)
    records = []

    years = YEAR.findall(question)
    if years and not any(year in claim for year in years):
        records.append(record("partial", claim, premise, "partial_support",
                              "year_missing:" + "|".join(years)))
    else:
        records.append(record("direct", claim, premise, "direct_support",
                              "answer_span"))

    wrong = _mismatch_value(answer)
    if wrong:
        changed = claim.replace(answer, wrong, 1)
        if changed != claim:
            records.append(record("mismatch", changed, premise,
                                  "constraint_mismatch", "value_perturb"))

    # 同段落的其他句子作为 related_only 候选
    if len(spans) > 1:
        other = (sentence_index + 1 + index) % len(spans)
        if other != sentence_index:
            other_start, other_end = spans[other]
            other_claim = _claim(context, other_start, other_end, other_start,
                                 CLAIM_LIMIT[language])
            if other_claim and _norm(answer) not in _norm(other_claim):
                records.append(record(
                    "related", other_claim,
                    _window(context, other_start, other_end,
                            PREMISE_LIMIT[language]),
                    "related_only", "other_sentence"))
    return records


def _pick(dataset, limit: int) -> list[dict]:
    if limit <= 0:
        return []
    step = max(1, len(dataset) // limit)
    rows = [dataset[index] for index in range(0, len(dataset), step)]
    return rows[:limit]


def import_aligner(*, cmrc_train: int = 2000, cmrc_dev: int = 500,
                   squad_train: int = 1500, squad_dev: int = 400,
                   out: Path) -> dict:
    from datasets import load_dataset

    specs = (
        ("hfl/cmrc2018", "zh", "cmrc2018", cmrc_train, cmrc_dev),
        ("rajpurkar/squad_v2", "en", "squad_v2", squad_train, squad_dev),
    )
    records: list[dict] = []
    for name, language, domain, train_limit, dev_limit in specs:
        train = load_dataset(name, split="train")
        dev = load_dataset(name, split="validation")
        # 以完整训练集的段落集合为准，避免抽样漏掉与验证集重叠的段落
        families = {_hash(str(context)) for context in train["context"]}
        for split, dataset, limit, target in (
                ("train", train, train_limit, "train"),
                ("validation", dev, dev_limit, "development")):
            for index, row in enumerate(_pick(dataset, limit)):
                family = _hash(str(row.get("context") or ""))
                if target == "development" and family in families:
                    continue
                records.extend(build_records(
                    row, language=language, domain=domain, split=target,
                    index=index))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    return {
        "rows": len(records),
        "out": str(out),
        "splits": {split: sum(1 for record in records
                              if record["split"] == split)
                   for split in ("train", "development")},
        "labels": {label: sum(1 for record in records
                              if record["label"] == label)
                   for label in ("direct_support", "partial_support",
                                 "related_only", "constraint_mismatch")},
        "languages": {language: sum(1 for record in records
                                    if record["language"] == language)
                      for language in ("zh", "en")},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构造 Aligner 训练数据")
    parser.add_argument("--cmrc-train", type=int, default=2000)
    parser.add_argument("--cmrc-dev", type=int, default=500)
    parser.add_argument("--squad-train", type=int, default=1500)
    parser.add_argument("--squad-dev", type=int, default=400)
    parser.add_argument(
        "--out", default="D:/ShiyuanData/evals/km_v0_1/aligner_qa.jsonl")
    args = parser.parse_args(argv)
    print(json.dumps(import_aligner(
        cmrc_train=args.cmrc_train, cmrc_dev=args.cmrc_dev,
        squad_train=args.squad_train, squad_dev=args.squad_dev,
        out=Path(args.out)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
