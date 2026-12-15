"""Conservative literal checks. A match never certifies semantic correctness."""
from __future__ import annotations

import re
import unicodedata

_CITE = re.compile(r"\[(\d{1,3})\]")
_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?%?")
_QUOTE = re.compile(r"“([^”\n]{8,})”|「([^」\n]{8,})」")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text)
    return re.sub(r"(?<=\d)\s+%", "%", text)


_QUANTITY = re.compile(
    r"([+-]?\d+(?:\.\d+)?)\s*(亿元|万元|元|英亩|公里|千米|米|千克|毫克|公斤|克|"
    r"小时|分钟|秒|天|年|月|日|%|(?:km|kg|mg|ms|acres?|GB|MB|TB)(?![a-z]))", re.I)
_ALIASES = {"acre": "英亩", "acres": "英亩", "kg": "千克", "公斤": "千克",
            "km": "公里", "千米": "公里", "mg": "毫克"}


def quantities(text: str) -> set[tuple[str, str]]:
    """Only literal units, no guessed conversions."""
    text = re.sub(r"(?<=\d)-(?=\d)", " ", normalize(_CITE.sub("", text)))
    return {(v, _ALIASES.get(unit.lower(), unit.lower())) for v, unit in _QUANTITY.findall(text)}


def numbers(text: str) -> set[str]:
    # Avoid treating range delimiters as signs or citation labels as values.
    text = re.sub(r"(?<=\d)-(?=\d)", " ", normalize(_CITE.sub("", text)))
    return set(_NUMBER.findall(text))


def compact(text: str) -> str:
    return re.sub(r"\s+", "", normalize(text))


def check_citations(sections, windows: list[dict]) -> list[dict]:
    """Check against the actual cited windows before renumbering, never the whole file."""
    lookup = {w["n"]: w["text"] for w in windows}
    issues = []
    for _, body in sections:
        body = re.sub(r"([。！？])\s*((?:\[\d{1,3}\])+)", r"\2\1", body)
        for part in re.split(r"[。！？\n]+", body):
            refs = [int(n) for n in _CITE.findall(part)]
            if not refs:
                continue
            evidence = [lookup[n] for n in refs if n in lookup]
            clean = _CITE.sub("", part)
            if len(evidence) != len(refs):
                issues.append({"kind": "invalid_reference", "detail": "引用编号缺失或越界"})
            if not evidence:
                continue
            clean = re.sub(r"^\s*(?:[-*]|\d+[、.]\s+)", "", clean)
            missing = numbers(clean) - numbers("\n".join(evidence))
            if missing:
                issues.append({"kind": "number", "detail": "引文中未找到数值 " + "、".join(sorted(missing)[:6])})
            observed = quantities("\n".join(evidence))
            units = [(value, unit) for value, unit in quantities(clean) - observed
                     if value not in missing and any(v == value for v, _ in observed)]
            if units:
                issues.append({"kind": "unit", "detail": "引文中的单位需要核对 " +
                               "、".join(v + u for v, u in sorted(units)[:6])})
            for pair in _QUOTE.findall(clean):
                quote = compact(pair[0] or pair[1])
                if not any(quote in compact(t) for t in evidence):
                    issues.append({"kind": "quote", "detail": "引文中未找到原句「" + quote[:48] + "」"})
    return list({i["detail"]: i for i in issues}.values())[:8]
