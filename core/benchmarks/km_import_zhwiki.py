"""流式导入中文维基（CC BY-SA 4.0）文档，作为 KM claim 生成的公开语料。

维基正文多为多段长文，直接整篇截断会丢失上下文，因此先压平空白，
再按句子边界切成 300–1200 字、含至少 2 个数字的 passage；
每个 passage 独立成条，同一篇文章的 passage 共享 family_id 与 split，
避免文档/家族泄漏。标题/URL 保留用于署名与回溯。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from itertools import islice
from pathlib import Path

NUMBER = re.compile(r"\d")
SENTENCE = re.compile(r"(?<=[。！？!?；;])")


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _split(doc_id: str) -> str:
    value = int(_hash(doc_id)[:4], 16) % 10
    return "train" if value < 8 else "development"


def passages(text: str, *, min_len: int = 300, max_len: int = 1200,
             min_digits: int = 2) -> list[str]:
    """把整篇正文压平成句子流，按长度切成可读 passage。"""
    flat = re.sub(r"\s+", "", text or "")
    if not flat:
        return []
    chunks: list[str] = []
    buffer = ""
    for sentence in SENTENCE.split(flat):
        if not sentence:
            continue
        if len(buffer) + len(sentence) > max_len:
            if len(buffer) >= min_len:
                chunks.append(buffer)
            buffer = sentence[:max_len]
        else:
            buffer += sentence
    if len(buffer) >= min_len:
        chunks.append(buffer)
    return [chunk for chunk in chunks
            if len(NUMBER.findall(chunk)) >= min_digits]


def import_docs(limit: int, out: Path, *, scan_factor: int = 50) -> dict:
    from datasets import load_dataset

    stream = load_dataset("wikimedia/wikipedia", "20231101.zh",
                          split="train", streaming=True)
    records = []
    seen = set()
    for row in islice(stream, limit * scan_factor):
        text = str(row.get("text") or "").strip()
        base_id = f"zhwiki_{row.get('id') or _hash(text)}"
        split = _split(base_id)
        for index, chunk in enumerate(passages(text)):
            doc_id = f"{base_id}_p{index:02d}"
            if doc_id in seen:
                continue
            seen.add(doc_id)
            records.append({
                "doc_id": doc_id,
                "family_id": base_id,
                "title": str(row.get("title") or ""),
                "url": str(row.get("url") or ""),
                "text": chunk,
                "license": "CC-BY-SA-4.0",
                "source": "wikimedia/wikipedia",
                "language": "zh",
                "split": split,
            })
            if len(records) >= limit:
                break
        if len(records) >= limit:
            break
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    return {"passages": len(records), "out": str(out),
            "families": len({record["family_id"] for record in records}),
            "splits": {split: sum(1 for record in records
                                  if record["split"] == split)
                       for split in ("train", "development")}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导入中文维基文档")
    parser.add_argument("--limit", type=int, default=100,
                        help="最多导出的 passage 数")
    parser.add_argument("--output", default="D:/ShiyuanData/evals/km_v0_1/zhwiki_docs.jsonl")
    args = parser.parse_args(argv)
    print(json.dumps(import_docs(args.limit, Path(args.output)),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
