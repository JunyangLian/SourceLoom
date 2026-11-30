"""冻结开发集 / 测试集，并按文档家族检查泄露（v0.7 Task 49）。

划分（对应规范 11.1）：

```text
Regression Set          原有 126 题（29 curated + 97 auto），冻结后不再用于调参
Development Set         原有 DeepSeek 生成 120 题
KnowledgeAtom Dev/Test  137 条 rule_verified Gold Atom，按文档家族切分
Hard No-Answer          真实无答案题 + 规则合成受控题（明确标记 synthetic）
Multi-Source            接受多个来源文件的题（不是多证据 Gold，单独标注）
```

约束：

- 只做冻结、切分、泄露检查与清单，不修改题目、Gold 或匹配口径；
- 合成题只用于规则回归，不能当作独立人工测试；
- 没有人工参与时，人工核验状态保持 pending，并在清单里记录阻塞。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import families, store  # noqa: E402

from benchmarks import no_answer_eval  # noqa: E402

FROZEN_VERSION = "v0.7-frozen-1"
ATOM_TEST_MOD = 4
DEV_ANSWERABLE = 100
# families.normalize_name 只去掉副本/日期标记，不处理 v2、终稿等版本词；
# 冻结集必须再收敛一层，否则同一文档的不同版本会被分到开发集与测试集。
_VERSION_TOKEN = re.compile(
    r"(?:^|[^a-z0-9])v(?:er|ersion)?\d+(?:\.\d+)*|(?:\d+(?:\.\d+)*)版", re.IGNORECASE)
_VERSION_WORD = re.compile(
    r"终稿|定稿|初稿|终版|最终版?|最新版?|修改版?|修订版?|最终|最新"
    r"|final|draft|backup|copy", re.IGNORECASE)


def _key(text: str) -> str:
    """归一化到“文档主体”；只剩版本词时返回空串，表示无法区分具体文档。"""
    value = families.normalize_name(text)
    return _VERSION_WORD.sub("", _VERSION_TOKEN.sub("", value))


def load_jsonl(path: Path) -> list[dict]:
    """读取 JSONL，忽略空行与 `#` 注释；坏行直接报错，不静默跳过。"""
    rows: list[dict] = []
    with Path(path).open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            try:
                rows.append(json.loads(text))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{number} 不是合法 JSON：{exc}") from exc
    return rows


def family_key(asset: str) -> str:
    """文档家族键：父目录 + 去版本/副本/日期后的文件名，避免同源文件跨集泄露。"""
    path = Path(str(asset))
    parent = str(path.parent)
    parent_key = "" if parent in ("", ".", "\\", "/") else _key(path.parent.name)
    stem_key = _key(path.name) or "__unnamed__"
    return f"{parent_key}/{stem_key}" if parent_key else stem_key


def question_families(item: dict, *, field: str | None = None) -> set[str]:
    names: list[str] = []
    for key in (field,) if field else ("gold_assets", "expect"):
        names.extend(str(value) for value in item.get(key) or [])
    return {family_key(name) for name in names if name}


def _is_test_family(key: str) -> bool:
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % ATOM_TEST_MOD == 0


def split_atoms(atoms: list[dict]) -> tuple[list[dict], list[dict]]:
    """按文档家族把 Gold Atom 切成开发/测试；同一文件的原子不会跨集。"""
    dev: list[dict] = []
    test: list[dict] = []
    for atom in atoms:
        keys = sorted({
            family_key(ref["asset"]) for ref in atom.get("evidence_refs") or []
            if ref.get("asset")
        })
        key = keys[0] if keys else ""
        (test if _is_test_family(key) else dev).append(atom)
    return dev, test


def leakage(left: list[dict], right: list[dict]) -> dict:
    left_families: set[str] = set()
    for item in left:
        left_families.update(question_families(item))
    right_families: set[str] = set()
    for item in right:
        right_families.update(question_families(item))
    shared = sorted(left_families & right_families)
    touching = sum(
        1 for item in right if question_families(item) & set(shared))
    return {
        "left_families": len(left_families),
        "right_families": len(right_families),
        "shared_families": len(shared),
        "right_questions_touching_shared": touching,
        "examples": shared[:20],
    }


def synthetic_no_answer() -> list[dict]:
    """导出规则合成受控题；标记 synthetic，不能用于宣称独立人工测试。"""
    rows = []
    for question_id, category, answerable, query, use_project_a in no_answer_eval.QUESTIONS:
        rows.append({
            "question_id": question_id,
            "query": query,
            "category": category,
            "answerable": bool(answerable),
            "project_scope": "project_a" if use_project_a else None,
            "synthetic": True,
            "annotation_status": "rule_generated",
            "annotation_notes": "与抽取规则同源的合成受控题，只用于回归无答案口径。",
        })
    return rows


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def build(*, seed: Path, auto: Path, development: Path, atoms: Path,
          out: Path) -> dict:
    regression = load_jsonl(seed) + load_jsonl(auto)
    dev = load_jsonl(development)
    atom_rows = load_jsonl(atoms)
    atom_dev, atom_test = split_atoms(atom_rows)
    no_answer = [item for item in dev if not item.get("answerable")]
    regression_no_answer = [
        item for item in regression if item.get("type") == "no_answer"]
    multi_source = [
        item for item in regression + dev
        if len(item.get("gold_assets") or item.get("expect") or []) > 1
    ]
    outputs = {
        "regression_126.jsonl": regression,
        "development_120.jsonl": dev,
        "atom_dev.jsonl": atom_dev,
        "atom_test.jsonl": atom_test,
        "hard_no_answer.jsonl": no_answer + regression_no_answer,
        "multi_source.jsonl": multi_source,
        "synthetic_no_answer.jsonl": synthetic_no_answer(),
    }
    for name, rows in outputs.items():
        _write_jsonl(out / name, rows)
    multi_evidence = sum(
        1 for item in dev if len(item.get("gold_evidence") or []) > 1)
    manifest = {
        "frozen_version": FROZEN_VERSION,
        "created_at": store.now_iso(),
        "sources": {
            str(path): {"sha256": _sha256(path), "rows": count}
            for path, count in (
                (seed, len(load_jsonl(seed))),
                (auto, len(load_jsonl(auto))),
                (development, len(dev)),
                (atoms, len(atom_rows)),
            )
        },
        "counts": {
            name: len(rows) for name, rows in outputs.items()
        },
        "sha256": {
            name: _sha256(out / name) for name in outputs
        },
        "annotation_status": dict(Counter(
            str(item.get("annotation_status") or "unverified")
            for item in dev + regression)),
        "answerable": {
            "development": sum(1 for item in dev if item.get("answerable")),
            "development_no_answer": len(no_answer),
            "regression_no_answer": len(regression_no_answer),
        },
        "leakage": {
            "regression_vs_development": leakage(regression, dev),
            "atom_dev_vs_test": {
                "shared_families": len(
                    {family_key(ref["asset"])
                     for atom in atom_dev for ref in atom.get("evidence_refs") or []
                     if ref.get("asset")}
                    & {family_key(ref["asset"])
                       for atom in atom_test for ref in atom.get("evidence_refs") or []
                       if ref.get("asset")}),
            },
        },
        "blockers": [
            "人工核验：30 条抽检清单仍是 LLM 预检（llm_verified），没有人工确认",
            f"多证据 Gold：开发集 {multi_evidence} 题含 ≥2 条 gold_evidence；"
            "多来源题（multi_source）只是接受多个文件，不是多证据答案",
            "合成无答案题与规则同源，不能替代独立人工无答案测试",
        ],
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def check(out: Path) -> tuple[bool, list[str]]:
    """校验冻结文件是否被改动；返回 (是否一致, 问题列表)。"""
    manifest_path = Path(out) / "manifest.json"
    if not manifest_path.exists():
        return False, [f"缺少清单：{manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    problems: list[str] = []
    for name, expected in (manifest.get("sha256") or {}).items():
        path = Path(out) / name
        if not path.exists():
            problems.append(f"缺少文件：{name}")
        elif _sha256(path) != expected:
            problems.append(f"内容已变化：{name}")
    return not problems, problems


def _write_report(path: Path, manifest: dict) -> None:
    leak = manifest["leakage"]["regression_vs_development"]
    counts = manifest["counts"]
    lines = [
        "# 冻结数据集划分（v0.7 Task 49）",
        "",
        f"- 版本：`{manifest['frozen_version']}`，生成于 {manifest['created_at']}",
        "- 数据文件含用户路径，保存在本地评测目录，不提交 Git；本页只记录结构与哈希。",
        "",
        "## 划分与数量",
        "",
        "| 集合 | 数量 | 用途 |",
        "| --- | ---: | --- |",
        f"| Regression | {counts['regression_126.jsonl']} | 最终检索/知识包测试，冻结后不再调参 |",
        f"| Development | {counts['development_120.jsonl']} | 规则迭代与错误分析 |",
        f"| Atom Development | {counts['atom_dev.jsonl']} | 抽取规则开发 |",
        f"| Atom Test | {counts['atom_test.jsonl']} | 抽取最终评价（按文档家族隔离） |",
        f"| Hard No-Answer | {counts['hard_no_answer.jsonl']} | 真实无答案题 |",
        f"| Multi-Source | {counts['multi_source.jsonl']} | 接受多个来源文件的题 |",
        f"| Synthetic No-Answer | {counts['synthetic_no_answer.jsonl']} | 规则合成，仅口径回归 |",
        "",
        "## 泄露检查",
        "",
        f"- 回归集文档家族：{leak['left_families']}；开发集文档家族：{leak['right_families']}；",
        f"- 共享家族：**{leak['shared_families']}**；"
        f"开发集中涉及共享家族的题：{leak['right_questions_touching_shared']}；",
        f"- Atom 开发/测试共享家族：{manifest['leakage']['atom_dev_vs_test']['shared_families']}。",
        "",
        "同一批用户资料同时被两个集合引用，说明两集共享底层语料；"
        "回归集分数不能宣称“完全独立外部语料”成绩，只能宣称“问题集合独立、"
        "且回归集冻结后未再参与调参”。",
        "",
        "## 标注状态",
        "",
        "| 状态 | 数量 |",
        "| --- | ---: |",
    ]
    for status, count in sorted(manifest["annotation_status"].items()):
        lines.append(f"| {status} | {count} |")
    lines.extend(["", "## 阻塞", ""])
    lines.extend(f"- {item}" for item in manifest["blockers"])
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="冻结评测集合并检查泄露")
    parser.add_argument("--seed", default="D:/ShiyuanData/evals/retrieval_seed.jsonl")
    parser.add_argument("--auto", default="D:/ShiyuanData/evals/retrieval_auto.jsonl")
    parser.add_argument("--development", default="D:/ShiyuanData/evals/real_world_set.jsonl")
    parser.add_argument("--atoms", default="D:/ShiyuanData/evals/gold_atoms_dev.jsonl")
    parser.add_argument("--out", default="D:/ShiyuanData/evals/frozen_v0_7")
    parser.add_argument("--report", default="")
    parser.add_argument("--check", action="store_true",
                        help="只校验已有冻结文件是否被改动")
    args = parser.parse_args(argv)
    out = Path(args.out)
    if args.check:
        ok, problems = check(out)
        print("一致" if ok else "不一致：\n" + "\n".join(problems))
        return 0 if ok else 1
    manifest = build(seed=Path(args.seed), auto=Path(args.auto),
                     development=Path(args.development),
                     atoms=Path(args.atoms), out=out)
    if args.report:
        _write_report(Path(args.report), manifest)
    print(json.dumps({
        "counts": manifest["counts"],
        "leakage": manifest["leakage"]["regression_vs_development"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
