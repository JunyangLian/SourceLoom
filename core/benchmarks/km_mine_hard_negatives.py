"""从中文维基段落挖掘 Verifier 困难负样本（只进 train）。

对每条 supported 训练 claim：
- same_family：同文章的另一段（主题相关但事实不在其中）；
- cross_family：同 split 的另一篇文章段落（主题不相关）。

两种都标 `insufficient`，`provenance=rule_verified`、`augmented=True`，
`parent_id` 指向原 claim。如果候选段落与 claim 的字面重叠过高（可能真的支持），
直接跳过，避免把正例误标成负例。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

PUNCT = re.compile(r"[\s，。；：、！？,.;:!?·—…\"'“”‘’（）()《》【】]")


def _norm(text: str) -> str:
    return PUNCT.sub("", str(text or ""))


def _bigrams(text: str) -> set[str]:
    value = _norm(text)
    return {value[index:index + 2] for index in range(len(value) - 1)}


def _too_similar(claim: str, passage: str, threshold: float = 0.5) -> bool:
    claim_bigrams = _bigrams(claim)
    if not claim_bigrams:
        return False
    if _norm(claim) and _norm(claim) in _norm(passage):
        return True
    shared = claim_bigrams & _bigrams(passage)
    return len(shared) / len(claim_bigrams) >= threshold


def _pick(candidates: list[dict], key: str) -> dict | None:
    if not candidates:
        return None
    digest = int(hashlib.sha1(key.encode("utf-8")).hexdigest()[:8], 16)
    return candidates[digest % len(candidates)]


def build(claims: list[dict], docs: list[dict]) -> list[dict]:
    by_family: dict[str, list[dict]] = {}
    for doc in docs:
        by_family.setdefault(doc["family_id"], []).append(doc)
    families = sorted(by_family)
    records: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def make(claim: dict, doc: dict, kind: str) -> dict | None:
        key = (doc["doc_id"], claim["claim"])
        if key in seen or doc["doc_id"] == claim["doc_id"]:
            return None
        if _too_similar(claim["claim"], doc["text"]):
            return None
        seen.add(key)
        return {
            "id": f"hn_{claim['id']}_{kind}",
            "task": "verifier",
            "language": "zh",
            "domain": "wikipedia",
            "doc_id": doc["doc_id"],
            "family_id": doc["family_id"],
            "source": "zhwiki_hard_negative",
            "license": "CC-BY-SA-4.0",
            "split": "train",
            "premise": doc["text"],
            "claim": claim["claim"],
            "query": "",
            "label": "insufficient",
            "provenance": "rule_verified",
            "annotator": "rule_hard_negative_v0_1",
            "notes": kind,
            "augmented": True,
            "parent_id": claim["id"],
        }

    for claim in claims:
        family = claim["family_id"]
        same = [doc for doc in by_family.get(family, [])
                if doc["doc_id"] != claim["doc_id"]]
        picked = _pick(same, claim["id"] + "|same")
        if picked is not None:
            record = make(claim, picked, "same_family")
            if record:
                records.append(record)
        others = [doc for name in families if name != family
                  for doc in by_family[name]]
        picked = _pick(others, claim["id"] + "|cross")
        if picked is not None:
            record = make(claim, picked, "cross_family")
            if record:
                records.append(record)
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="挖掘 Verifier 困难负样本")
    parser.add_argument("--data",
                        default="D:/ShiyuanData/evals/km_v0_1/km_v0_1.jsonl")
    parser.add_argument("--docs",
                        default="D:/ShiyuanData/evals/km_v0_1/zhwiki_docs.jsonl")
    parser.add_argument(
        "--out", default="D:/ShiyuanData/evals/km_v0_1/hard_negatives.jsonl")
    args = parser.parse_args(argv)

    rows = [json.loads(line) for line in
            Path(args.data).read_text(encoding="utf-8").splitlines()
            if line.strip()]
    claims = [row for row in rows
              if row["task"] == "verifier" and row["split"] == "train"
              and row["label"] == "supported"
              and row["source"] == "zhwiki_deepseek"]
    docs = [json.loads(line) for line in
            Path(args.docs).read_text(encoding="utf-8").splitlines()
            if line.strip()]
    docs = [doc for doc in docs if doc.get("split") == "train"]
    records = build(claims, docs)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    print(json.dumps({
        "claims": len(claims), "rows": len(records), "out": str(out),
        "kinds": {kind: sum(1 for record in records
                            if record["notes"] == kind)
                  for kind in ("same_family", "cross_family")},
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
