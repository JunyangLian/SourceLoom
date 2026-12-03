"""论文级章节识别：在 PDF chunk 上恢复 Abstract / Methods / Results 等结构。

产品的 `sections.py` 面向通用文档，只认 Markdown 标题、中文章节号等；PDF 论文
的标题常被页眉页脚包裹、出现在 chunk 前几行之外，导致 Methods/Results 基本
识别不到（两篇论文只切出 6 个章节且有假标题）。这里的规则只服务论文试点：

- 标题必须独占一行、词数受限、不以句末标点结尾；
- 支持英文编号标题（3 / 3.1）、常见章节名与中文论文标题；
- 编号层级直接映射成 level；
- 表/图标题不当作章节，但记录其所属章节，便于数值取证。

不修改产品表结构；输出是可序列化的章节列表与 chunk→章节映射。
"""

from __future__ import annotations

import re

MAX_TITLE_CHARS = 90
MAX_TITLE_WORDS = 12

_NUMBERED_EN = re.compile(
    r"^(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+([A-Z][A-Za-z0-9 ,&/()\-]{1,70})$")
_NUMBERED_CN = re.compile(
    r"^第([一二三四五六七八九十百零〇\d]{1,4})[章节篇部]\s*(.{0,60})$")
_CN_ENUM = re.compile(r"^[一二三四五六七八九十]{1,3}[、.．]\s*(.{1,60})$")
_ENDS_SENTENCE = ("。", "；", "，", ",", ";", "！", "？", "!", "?", ":", "：", ".")
_PAGE_NOISE = re.compile(
    r"^(?:arxiv:\S+|preprint|under review|published as|page\s*\d+|\d{1,3})$|"
    r"^(?:figure|table)\s*\d+\b|^see\s+https?://|^©|^copyright", re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z]{2,}")

# 顺序有意义：“experimental results”应归 results，而不是 methods。
_KINDS = (
    ("results", r"result|evaluation|experiment|ablation|analysis|benchmark|"
                r"结果|实验|评估|消融"),
    ("methods", r"method|approach|methodolog|model architecture|architecture|"
                r"implementation|materials and methods|experimental setup|"
                r"training details|方法|模型|实现"),
    ("abstract", r"abstract|摘要"),
    ("introduction", r"introduction|background|引言|背景"),
    ("related", r"related work|literature review|相关工作"),
    ("discussion", r"discussion|limitation|讨论|局限"),
    ("conclusion", r"conclusion|summary|结论|总结"),
    ("references", r"references|bibliography|参考文献"),
    ("appendix", r"appendix|supplementary|附录"),
)


def classify(title: str) -> str:
    """章节名 → 语义类型；不认识时返回 other。"""
    value = re.sub(r"^\d{1,2}(?:\.\d{1,2}){0,3}\.?\s*", "", (title or "").strip())
    value = re.sub(r"^第[一二三四五六七八九十百零〇\d]{1,4}[章节篇部]\s*", "", value)
    low = value.lower()
    for kind, pattern in _KINDS:
        if re.search(pattern, low):
            return kind
    return "other"


def detect_heading(text: str, max_lines: int = 40) -> tuple[int, str] | None:
    """从 chunk 的前若干行里找论文标题行；找不到返回 None。"""
    lines = [line.strip() for line in (text or "").splitlines()]
    lines = [line for line in lines if line]
    for line in lines[:max_lines]:
        if len(line) > MAX_TITLE_CHARS or "|" in line or "=" in line:
            continue
        if _PAGE_NOISE.match(line):
            continue
        if line.endswith(_ENDS_SENTENCE) and not _NUMBERED_CN.match(line):
            continue
        words = _WORD.findall(line)
        if len(words) > MAX_TITLE_WORDS:
            continue
        match = _NUMBERED_EN.match(line)
        if match:
            body = match.group(2).strip()
            if len(body) < 3 or body[0].islower():
                continue
            level = min(6, match.group(1).count(".") + 1)
            return level, body
        match = _NUMBERED_CN.match(line)
        if match:
            return 1, match.group(2).strip() or line
        match = _CN_ENUM.match(line)
        if match:
            return 1, match.group(1).strip() or line
        kind = classify(line)
        if kind != "other":
            # 纯章节名（可带编号）才认：不能是句子片段、不能带逗号、首字母大写。
            bare = re.sub(r"^\d{1,2}(?:\.\d{1,2}){0,3}\.?\s*", "", line)
            if "," in bare or not bare[:1].isupper():
                continue
            if len(_WORD.findall(bare)) <= 4:
                return 1, bare
    return None


def build(chunks: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """输入按页/序号排好的 chunk，输出 (sections, chunk_id→section_id)。

    chunk 需要字段：chunk_id、text、page、ordinal。
    """
    sections: list[dict] = []
    mapping: dict[str, str] = {}
    current: dict | None = None
    for chunk in chunks:
        heading = detect_heading(chunk.get("text") or "")
        if heading is not None:
            title = heading[1].strip()
            if current is None or current["title"] != title:
                current = {
                    "section_id": f"ps_{len(sections):03d}",
                    "title": title,
                    "kind": classify(title),
                    "level": heading[0],
                    "page_start": chunk.get("page"),
                    "page_end": chunk.get("page"),
                    "chunks": [],
                    "ordinals": [],
                }
                sections.append(current)
        if current is None:
            current = {
                "section_id": "ps_front",
                "title": "Front Matter",
                "kind": "other",
                "level": 0,
                "page_start": chunk.get("page"),
                "page_end": chunk.get("page"),
                "chunks": [],
                "ordinals": [],
            }
            sections.append(current)
        current["chunks"].append(chunk.get("chunk_id"))
        current["ordinals"].append(int(chunk.get("ordinal") or 0))
        page = chunk.get("page")
        if page is not None:
            if current["page_start"] is None:
                current["page_start"] = page
            current["page_end"] = page
        mapping[chunk.get("chunk_id")] = current["section_id"]
    return sections, mapping


def by_kind(sections: list[dict], kind: str) -> list[dict]:
    return [section for section in sections if section.get("kind") == kind]


def neighbours(sections: list[dict], mapping: dict[str, str],
               chunk_id: str, radius: int = 1) -> list[str]:
    """同一章节内，目标 chunk 前后各 radius 个 chunk（不含自身）。"""
    section_id = mapping.get(chunk_id)
    if not section_id:
        return []
    section = next((item for item in sections
                    if item["section_id"] == section_id), None)
    if section is None:
        return []
    chunks = section["chunks"]
    try:
        index = chunks.index(chunk_id)
    except ValueError:
        return []
    low = max(0, index - radius)
    high = min(len(chunks), index + radius + 1)
    return [item for item in chunks[low:high] if item != chunk_id]
