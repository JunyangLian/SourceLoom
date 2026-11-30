"""Query–Knowledge Alignment（v0.7 Task 46）。

只做确定性查询约束抽取与知识适配，不做硬路由：
- 约束只用于过滤、排序、状态判断与不确定性表达；
- 无法解析的约束保持为空，不强行构造查询意图；
- 只有 direct_support 进入默认直接事实区。
"""

from __future__ import annotations

import re

from . import query

_YEAR = re.compile(r"(?:19|20)\d{2}")
_PREDICATES = (
    ("definition", re.compile(r"(?:是什么|定义|指什么|含义|什么意思|做什么的)")),
    ("count", re.compile(r"(?:多少|几个|数量|总数|个数|样本量|数目|几次|几条|几份)")),
    ("measurement", re.compile(
        r"(?:长度|重量|深度|浓度|温度|比例|百分比|占比|金额|费用|大小|多大|多久|多长)")),
    ("relation", re.compile(r"(?:关系|相关|关联|之间|区别|差异)")),
    ("version", re.compile(r"(?:版本|最新|历史|第几版|初稿|终稿|修订)")),
    ("identifier", re.compile(r"(?:编号|登录号|doi|序列号|id)")),
)
_QUALIFIERS = (
    ("sex", ("雌性", "雄性", "男性", "女性", "母", "公")),
    ("group", ("实验组", "对照组", "处理组", "质控组", "病例组")),
    ("stage", ("质控后", "质控前", "处理前", "处理后", "成体", "幼体", "幼苗", "成年")),
)
_VALUE_TYPE = {
    "definition": "string",
    "count": "number",
    "measurement": "number",
    "relation": "string",
    "version": "string",
    "identifier": "string",
}


def compact(text: str) -> str:
    return "".join((text or "").split()).lower()


def extract(text: str) -> dict:
    """从问题中抽取可解释的约束；无法识别的字段保持空。"""
    text = (text or "").strip()
    analysis = query.analyze(text)
    subject_terms: list[str] = []
    for concept in analysis.get("concepts") or []:
        term = (concept.get("term") or "").strip()
        if concept.get("phrase") and len(term) >= 2 and term not in subject_terms:
            subject_terms.append(term)
    if not subject_terms:
        subject_terms = [term for term in analysis.get("variants") or []
                         if len(term) >= 2][:8]
    # 短语之外的 2/3-gram 也用于主体匹配，避免“采集了样本”这种疑问结构
    # 因多一个“了”而完全匹配不到原文。
    for term in analysis.get("variants") or []:
        if len(term) >= 2 and term not in subject_terms:
            subject_terms.append(term)
        if len(subject_terms) >= 16:
            break
    requested = [
        name for name, pattern in _PREDICATES if pattern.search(analysis["normalized"])
    ]
    value_types: list[str] = []
    for name in requested:
        value_type = _VALUE_TYPE.get(name)
        if value_type and value_type not in value_types:
            value_types.append(value_type)
    years = sorted(set(_YEAR.findall(analysis["normalized"])))
    relative = [word for word in ("最新", "当前", "历史", "去年", "今年", "前年")
                if word in analysis["normalized"]]
    qualifiers: dict[str, list[str]] = {}
    for key, words in _QUALIFIERS:
        found = [word for word in words if word in analysis["normalized"]]
        if found:
            qualifiers[key] = found
    entities = []
    for term in re.findall(r"[A-Za-z][A-Za-z0-9_.-]{2,}", text):
        if term not in entities:
            entities.append(term)
    return {
        "query": text,
        "entities": entities[:10],
        "subject_terms": subject_terms[:12],
        "requested_predicates": requested,
        "expected_value_types": value_types,
        "time_constraints": {"years": years, "relative": relative},
        "scope_constraints": [],
        "qualifiers": qualifiers,
        "unknown_constraints": [],
        "extraction_method": "deterministic",
    }


def _predicate_matches(requested: list[str], atom: dict) -> bool:
    if not requested:
        return True
    knowledge_type = atom.get("knowledge_type")
    value_type = atom.get("value_type")
    value = atom.get("value")
    numeric = value_type == "number" or isinstance(value, (int, float))
    for name in requested:
        if name in {"count", "measurement"} and (knowledge_type in
                                                 {"measurement", "parameter"}
                                                 or numeric):
            return True
        if name == "definition" and knowledge_type == "definition":
            return True
        if name == "relation" and knowledge_type == "relation":
            return True
        if name == "identifier" and knowledge_type in {"relation", "fact"}:
            return True
        if name == "version":
            return True
    return False


def align_atom(constraints: dict, atom: dict) -> tuple[str, list[str]]:
    """返回知识匹配状态与未满足约束；不修改生产排序。"""
    haystack = compact(f"{atom.get('subject') or ''} {atom.get('statement') or ''}")
    subjects = [compact(term) for term in constraints.get("subject_terms") or []]
    if not subjects or not any(term in haystack for term in subjects):
        return "related_context", ["subject_not_matched"]

    for key, values in (constraints.get("qualifiers") or {}).items():
        if not any(compact(value) in haystack for value in values):
            return "constraint_mismatch", [f"qualifier:{key}"]

    years = (constraints.get("time_constraints") or {}).get("years") or []
    if years:
        atom_years = set(_YEAR.findall(atom.get("statement") or ""))
        if not atom_years:
            return "partial_support", ["time_missing"]
        if not set(years) & atom_years:
            return "constraint_mismatch", ["time_mismatch"]

    requested = constraints.get("requested_predicates") or []
    if not _predicate_matches(requested, atom):
        return "constraint_mismatch", ["predicate_mismatch"]

    expected = constraints.get("expected_value_types") or []
    value = atom.get("value")
    if "number" in expected and not (
            atom.get("value_type") == "number" or isinstance(value, (int, float))):
        return "constraint_mismatch", ["value_type_mismatch"]
    return "direct_support", []
