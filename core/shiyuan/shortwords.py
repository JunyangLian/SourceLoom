"""两字词倒排的共享分词：建库与查询必须使用同一套切分。"""

from __future__ import annotations

import re

CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
ASCII_SHORT = re.compile(r"[A-Za-z0-9_]{2,3}")


def tokens(text: str) -> str:
    """把正文切成 CJK 2-gram 与 2–3 字符 ASCII 词；每块只保留唯一 token。"""
    values: set[str] = set()
    for run in CJK_RUN.findall(text or ""):
        for index in range(len(run) - 1):
            values.add(run[index:index + 2])
    for word in ASCII_SHORT.findall(text or ""):
        values.add(word.lower())
    return " ".join(sorted(values))


def match_query(units: list[str]) -> str:
    """把查询短词拼成 FTS5 的 OR 匹配串；ASCII 统一小写，与建库一致。"""
    seen: list[str] = []
    for unit in units:
        value = unit.lower() if unit.isascii() else unit
        if value and value not in seen:
            seen.append(value)
    return " OR ".join('"' + unit.replace('"', '""') + '"' for unit in seen)
