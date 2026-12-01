"""用 DeepSeek Flash 改写合成前提，构建抗模板训练集。

只改写“原文前提”，不改陈述与标签；改写必须保持数字集合与单位集合不变，
否则拒绝并保留原句。输出目录 train 为“原文 + 改写”两倍样本，dev/test 不变。

数据都是模板合成文本，不包含用户资料；改写结果只用于训练增强。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.generate_real_eval import _chat  # noqa: E402

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
UNITS = ("公斤", "吨", "mm/s", "小时", "万元", "毫米", "个百分点",
         "年", "月", "%", "例", "个", "亩")
PROMPT = """你是严谨的数据改写器。逐篇改写下面的中文记录：
- 必须保留全部事实、数字、单位、年份、否定、条件、计划/实际关系；
- 不得增加或删除事实，不得改变数值与比较方向；
- 改变句式与用词，避免与原文逐字相同；
- 只输出 JSON 数组，不要解释：[{"doc_id":"...","paraphrase":"..."}]
"""


def load_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def unique_docs(records: list[dict]) -> dict[str, str]:
    docs: dict[str, str] = {}
    for record in records:
        doc_id = record["doc_id"]
        premise = record["premise"]
        if doc_id in docs and docs[doc_id] != premise:
            raise ValueError(f"同一文档前提不一致：{doc_id}")
        docs[doc_id] = premise
    return docs


def _numbers(text: str) -> set[str]:
    return {value.replace(",", "") for value in NUMBER.findall(text or "")}


def _units(text: str) -> set[str]:
    return {unit for unit in UNITS if unit in (text or "")}


def validate(original: str, paraphrase: str) -> tuple[bool, str]:
    if not paraphrase or paraphrase == original:
        return False, "empty_or_identical"
    if _numbers(paraphrase) != _numbers(original):
        return False, "number_mismatch"
    if not _units(original) <= _units(paraphrase):
        return False, "unit_missing"
    ratio = len(paraphrase) / max(1, len(original))
    if not 0.5 <= ratio <= 2.0:
        return False, "length_ratio"
    return True, "ok"


def _prompt(docs: list[dict]) -> str:
    payload = [{"doc_id": doc_id, "text": text[:900]}
               for doc_id, text in docs]
    return PROMPT + "\n\n输入：\n" + json.dumps(
        payload, ensure_ascii=False, indent=1)


def _parse_array(text: str) -> list[dict]:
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


def rewrite_batch(batch: dict[str, str], *, base_url: str, api_key: str,
                  model: str, retries: int = 3) -> dict[str, str]:
    docs = list(batch.items())
    last_error = None
    for attempt in range(retries):
        try:
            text = _chat(base_url, api_key, model, _prompt(docs), timeout=180)
            parsed = _parse_array(text)
            result = {}
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                doc_id = str(item.get("doc_id") or "")
                paraphrase = str(item.get("paraphrase") or "").strip()
                if doc_id in batch and paraphrase:
                    result[doc_id] = paraphrase
            if result:
                return result
            last_error = "空结果"
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"[:200]
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last_error or "未知错误")


def rewrite_all(docs: dict[str, str], *, base_url: str, api_key: str,
                model: str, batch_size: int = 4,
                workers: int = 2) -> tuple[dict[str, str], dict[str, str]]:
    items = list(docs.items())
    batches = [dict(items[index:index + batch_size])
               for index in range(0, len(items), batch_size)]
    accepted: dict[str, str] = {}
    rejected: dict[str, str] = {}

    def work(batch: dict[str, str]):
        try:
            return batch, rewrite_batch(batch, base_url=base_url,
                                        api_key=api_key, model=model), None
        except Exception as exc:  # noqa: BLE001
            return batch, {}, f"{type(exc).__name__}: {exc}"[:200]

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for batch, parsed, error in pool.map(work, batches):
            for doc_id, original in batch.items():
                if error:
                    rejected[doc_id] = error
                elif doc_id not in parsed:
                    rejected[doc_id] = "missing_in_response"
                else:
                    ok, reason = validate(original, parsed[doc_id])
                    if ok:
                        accepted[doc_id] = parsed[doc_id].strip()
                    else:
                        rejected[doc_id] = reason
    return accepted, rejected


def _sha256(records: list[dict]) -> str:
    payload = json.dumps(records, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_augmented(source: Path, out: Path,
                    paraphrases: dict[str, str]) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    train = load_records(source / "train.jsonl")
    augmented = list(train)
    for record in train:
        paraphrase = paraphrases.get(record["doc_id"])
        if paraphrase:
            augmented.append({**record, "id": record["id"] + "_p",
                              "premise": paraphrase})
    for split in ("dev", "test"):
        records = load_records(source / f"{split}.jsonl")
        (out / f"{split}.jsonl").write_text(
            "\n".join(json.dumps(record, ensure_ascii=False)
                      for record in records) + "\n", encoding="utf-8")
    (out / "train.jsonl").write_text(
        "\n".join(json.dumps(record, ensure_ascii=False)
                  for record in augmented) + "\n", encoding="utf-8")
    manifest = {
        "source": str(source), "out": str(out),
        "docs_total": len(unique_docs(train)),
        "docs_accepted": len(paraphrases),
        "train_original": len(train), "train_augmented": len(augmented),
        "sha256": {"train": _sha256(augmented),
                   "dev": _sha256(load_records(source / "dev.jsonl")),
                   "test": _sha256(load_records(source / "test.jsonl"))},
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def _report(path: Path, manifest: dict, rejected: dict[str, str],
            examples: list[dict]) -> None:
    lines = [
        "# DeepSeek 前提改写增强（Phase C）",
        "",
        f"- 源目录：`{manifest['source']}`；输出：`{manifest['out']}`",
        f"- 文档：接受 {manifest['docs_accepted']}/{manifest['docs_total']}；"
        f"训练样本 {manifest['train_original']} → {manifest['train_augmented']}；",
        "- 改写只替换前提，陈述与标签不变；数字/单位不守恒的改写被拒绝。",
        "",
        "## 拒绝原因",
        "",
    ]
    if rejected:
        counts: dict[str, int] = {}
        for reason in rejected.values():
            counts[reason] = counts.get(reason, 0) + 1
        for reason, count in sorted(counts.items()):
            lines.append(f"- {reason}: {count}")
    else:
        lines.append("- 无")
    lines.extend(["", "## 改写示例", ""])
    for item in examples[:5]:
        lines.extend([f"**{item['doc_id']}**", "",
                      f"- 原文：{item['original']}",
                      f"- 改写：{item['paraphrase']}", ""])
    lines.extend([
        "## 说明",
        "",
        "- 改写数据仍为合成语料，不包含用户文件；",
        "- 只用于训练增强与消融，不替代真实语料与人工 Gold。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DeepSeek 前提改写增强")
    parser.add_argument("--source", default="D:/ShiyuanData/evals/synthetic_v0_7")
    parser.add_argument("--out", default="D:/ShiyuanData/evals/synthetic_v0_7_para")
    parser.add_argument("--base-url", default="https://ark.cn-beijing.volces.com/api/v3")
    parser.add_argument("--model", default="deepseek-v4-1-flash-261017")
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--batch", type=int, default=4)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    api_key = args.api_key or os.environ.get("ARK_API_KEY", "")
    if not api_key:
        print("缺少 ARK_API_KEY", file=sys.stderr)
        return 2
    source = Path(args.source)
    train = load_records(source / "train.jsonl")
    docs = unique_docs(train)
    accepted, rejected = rewrite_all(docs, base_url=args.base_url,
                                     api_key=api_key, model=args.model,
                                     batch_size=args.batch,
                                     workers=args.workers)
    manifest = build_augmented(source, Path(args.out), accepted)
    examples = [{"doc_id": doc_id, "original": docs[doc_id],
                 "paraphrase": paraphrase}
                for doc_id, paraphrase in list(accepted.items())[:5]]
    if args.report:
        _report(Path(args.report), manifest, rejected, examples)
    print(json.dumps({**manifest, "rejected": len(rejected)}, ensure_ascii=False,
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
