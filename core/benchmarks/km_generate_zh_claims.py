"""用 DeepSeek Flash 从中文维基公开文档生成 Verifier 训练 claim。

每篇文档生成 2 条：
- supported：原文直接支持；
- contradicted：改动一个事实（数字/单位/时间/主体/否定/条件）。
quote 必须是原文连续子串；标签记为 llm_verified，不冒充人工 Gold。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.generate_real_eval import _chat  # noqa: E402

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
PROMPT = """你是知识核验数据标注器。给定中文维基文档，为每篇生成 2 条陈述：
1. supported：用与原文不同的措辞改写原文事实（必须换词或换句式，不能照抄原句，
   也不能只做繁简转换）；
2. contradicted：基于原文，只改动一个事实（数字、时间、主体、地点、否定或限定条件），
   其余措辞尽量贴近原文。
要求：
- quote 必须是原文中的连续子串，不能改写、不能加省略号；
- supported 的数字必须都能在 quote 中找到；
- contradicted 必须真的与 quote 冲突；
- 只依据原文，不使用外部知识；
- 只输出 JSON 数组，不要解释：
[{"doc_id":"...","label":"supported|contradicted","claim":"...","quote":"...","reason":"..."}]
"""


def _norm(text: str) -> str:
    return re.sub(r"[\s，。；：、！？,.;:!?·—…\"'“”‘’（）()《》【】]",
                  "", str(text or ""))


def _numbers(text: str) -> set[str]:
    return {value.replace(",", "") for value in NUMBER.findall(text or "")}


def _ratio(left: str, right: str) -> float:
    return SequenceMatcher(None, _norm(left), _norm(right)).ratio()


def _factual_change(claim: str, quote: str) -> bool:
    """claim 与 quote 至少有一处实质差异：2 字以上，或任意一位数字变化。"""
    left, right = _norm(quote), _norm(claim)
    for tag, i1, i2, j1, j2 in SequenceMatcher(
            None, left, right).get_opcodes():
        if tag == "equal":
            continue
        segment = left[i1:i2] if tag == "delete" else right[j1:j2]
        segment = re.sub(r"[^\w\u4e00-\u9fff]", "", segment)
        if len(segment) >= 2 or any(char.isdigit() for char in segment):
            return True
    return False


def validate(doc: dict, item: dict) -> tuple[bool, str]:
    label = item.get("label")
    claim = str(item.get("claim") or "").strip()
    quote = str(item.get("quote") or "").strip()
    if label not in {"supported", "contradicted"}:
        return False, "bad_label"
    if not 6 <= len(claim) <= 300:
        return False, "claim_length"
    if not quote or _norm(quote) not in _norm(doc["text"]):
        return False, "quote_not_in_doc"
    if len(quote) < 10 or not re.search(r"[\u4e00-\u9fff]", quote):
        return False, "quote_too_short_or_not_chinese"
    if label == "supported":
        if _numbers(claim) and not _numbers(claim) <= _numbers(quote):
            return False, "supported_number_mismatch"
        if _norm(claim) == _norm(quote):
            return False, "copy_not_claim"
        if _ratio(claim, quote) > 0.85:
            return False, "supported_near_copy"
    else:
        if _norm(claim) == _norm(quote):
            return False, "negative_is_copy"
        if not _factual_change(claim, quote):
            return False, "negative_too_weak"
        if _ratio(claim, quote) < 0.5:
            return False, "negative_too_far"
    return True, "ok"


def _prompt(docs: list[dict]) -> str:
    payload = [{"doc_id": doc["doc_id"], "title": doc.get("title", ""),
                "text": doc["text"][:1200]} for doc in docs]
    return PROMPT + "\n\n输入：\n" + json.dumps(
        payload, ensure_ascii=False, indent=1)


def _parse(text: str) -> list[dict]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("没有 JSON 数组")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, list):
        raise ValueError("不是数组")
    return data


def generate_batch(docs: list[dict], *, base_url: str, api_key: str,
                   model: str, retries: int = 3) -> list[dict]:
    last_error = None
    for attempt in range(retries):
        try:
            text = _chat(base_url, api_key, model, _prompt(docs), timeout=180)
            parsed = _parse(text)
            if parsed:
                return parsed
            last_error = "空结果"
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"[:200]
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last_error or "未知错误")


def _record(doc: dict, item: dict, model: str, index: int) -> dict:
    return {
        "id": f"{doc['doc_id']}_{index:03d}",
        "task": "verifier",
        "language": "zh",
        "domain": "wikipedia",
        "doc_id": doc["doc_id"],
        "family_id": doc["family_id"],
        "source": "zhwiki_deepseek",
        "license": "CC-BY-SA-4.0",
        "split": doc["split"],
        "premise": str(item["quote"]).strip(),
        "claim": str(item["claim"]).strip(),
        "query": "",
        "label": str(item["label"]),
        "provenance": "llm_verified",
        "annotator": model,
        "notes": str(item.get("reason") or "")[:200],
        "augmented": False,
        "parent_id": "",
    }


def generate(docs: list[dict], *, base_url: str, api_key: str, model: str,
             batch_size: int = 2, workers: int = 2
             ) -> tuple[list[dict], dict]:
    batches = [docs[index:index + batch_size]
               for index in range(0, len(docs), batch_size)]
    records = []
    reasons: Counter[str] = Counter()
    errored: set[str] = set()
    by_id = {doc["doc_id"]: doc for doc in docs}

    def work(batch: list[dict]):
        try:
            return batch, generate_batch(batch, base_url=base_url,
                                         api_key=api_key, model=model), None
        except Exception as exc:  # noqa: BLE001
            return batch, [], f"{type(exc).__name__}: {exc}"[:200]

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for done, (batch, items, error) in enumerate(
                pool.map(work, batches), start=1):
            if done % 50 == 0 or done == len(batches):
                print(f"[generate] {done}/{len(batches)}", file=sys.stderr,
                      flush=True)
            if error:
                errored.update(doc["doc_id"] for doc in batch)
                reasons[error] += 1
                continue
            seen = set()
            for item in items:
                doc = by_id.get(str(item.get("doc_id") or ""))
                if doc is None:
                    continue
                key = (doc["doc_id"], str(item.get("label")),
                       _norm(item.get("claim")))
                if key in seen:
                    continue
                ok, reason = validate(doc, item)
                if not ok:
                    reasons[reason] += 1
                    continue
                seen.add(key)
                records.append(_record(doc, item, model, len(records)))
    # 未产出任何 claim 且非传输失败的文档单独重试一次
    covered = {record["doc_id"] for record in records}
    for doc in docs:
        if doc["doc_id"] in covered or doc["doc_id"] in errored:
            continue
        try:
            items = generate_batch([doc], base_url=base_url,
                                   api_key=api_key, model=model, retries=2)
            for item in items:
                ok, reason = validate(doc, item)
                if ok:
                    records.append(_record(doc, item, model, len(records)))
                else:
                    reasons[reason] += 1
        except Exception as exc:  # noqa: BLE001
            reasons[f"retry:{type(exc).__name__}"] += 1
    covered = {record["doc_id"] for record in records}
    return records, {
        "reasons": dict(reasons.most_common()),
        "uncovered": sorted({doc["doc_id"] for doc in docs} - covered),
        "error_docs": len(errored),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="中文维基 claim 生成")
    parser.add_argument("--docs", default="D:/ShiyuanData/evals/km_v0_1/zhwiki_docs.jsonl")
    parser.add_argument("--out", default="D:/ShiyuanData/evals/km_v0_1/zhwiki_claims.jsonl")
    parser.add_argument("--base-url", default="https://ark.cn-beijing.volces.com/api/v3")
    parser.add_argument("--model", default="deepseek-v4-1-flash-261017")
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--batch", type=int, default=2)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args(argv)
    api_key = args.api_key or os.environ.get("ARK_API_KEY", "")
    if not api_key:
        print("缺少 ARK_API_KEY", file=sys.stderr)
        return 2
    docs = [json.loads(line) for line in
            Path(args.docs).read_text(encoding="utf-8").splitlines()
            if line.strip()]
    records, summary = generate(docs, base_url=args.base_url,
                                api_key=api_key, model=args.model,
                                batch_size=args.batch,
                                workers=args.workers)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(record, ensure_ascii=False)
                             for record in records) + "\n", encoding="utf-8")
    print(json.dumps({
        "docs": len(docs), "claims": len(records),
        "covered_docs": len({record["doc_id"] for record in records}),
        "labels": {label: sum(1 for record in records
                              if record["label"] == label)
                   for label in ("supported", "contradicted")},
        "out": str(out),
        **summary,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
