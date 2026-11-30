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
# 查询明确点名的属性：只有 atom 原文也出现该属性，才可能成为直接支持。
_PROPERTY_TERMS = (
    "深度", "经费", "标准差", "体重", "平台", "负责人", "长度", "比例",
    "年龄", "身高", "浓度", "温度", "金额", "费用", "质量", "结论",
    "方法", "背景", "流程", "结果", "指标", "样本量", "日期",
)
_GENERIC_SUBJECTS = {
    "项目", "样本", "数据", "指标", "数量", "数值", "实验", "本次",
    "质控", "处理", "保留", "采集", "包含", "多少", "年份", "结果",
    "方法", "结论", "背景", "流程", "质量", "经费", "深度", "平台",
    "负责人", "长度", "比例", "体重", "标准差", "日期", "定义", "关系",
    "版本", "指标数", "数据量",
}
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
    property_terms = [term for term in _PROPERTY_TERMS
                      if term in analysis["normalized"]]
    required_subjects: list[str] = []
    core = analysis.get("core") or ""
    leading = re.match(r"^([\u4e00-\u9fffA-Za-z0-9]{2,8}?)(?=的|年|\d{4})", core)
    if leading:
        token = leading.group(1)
        if _subject_token(token, property_terms):
            required_subjects.append(_clean_subject(token))
    for concept in analysis.get("concepts") or []:
        term = (concept.get("term") or "").strip()
        if (concept.get("phrase") and _subject_token(term, property_terms)
                and _clean_subject(term) not in required_subjects):
            required_subjects.append(_clean_subject(term))
    required_subjects = required_subjects[:4]
    for match in re.findall(r"(?:项目|课题|方案|组)[A-Za-z0-9]+", core):
        if match not in required_subjects:
            required_subjects.append(match)
    required_subjects = required_subjects[:6]
    entities = []
    for term in re.findall(r"[A-Za-z][A-Za-z0-9_.-]{2,}", text):
        if term not in entities:
            entities.append(term)
    return {
        "query": text,
        "entities": entities[:10],
        "subject_terms": subject_terms[:12],
        "required_subjects": required_subjects,
        "requested_predicates": requested,
        "expected_value_types": value_types,
        "time_constraints": {"years": years, "relative": relative},
        "scope_constraints": [],
        "qualifiers": qualifiers,
        "property_terms": property_terms,
        "unknown_constraints": [],
        "extraction_method": "deterministic",
    }


_ACTION_WORDS = (
    "采集", "包含", "保留", "检测", "使用", "采用", "处理", "质控",
    "分析", "设计", "研究", "共有", "共包含",
)


def _clean_subject(token: str) -> str:
    value = (token or "").strip()
    for suffix in ("包含", "采集", "保留", "达到", "使用", "有", "是", "为", "共", "达", "的"):
        if value.endswith(suffix) and len(value) > len(suffix) + 1:
            value = value[: -len(suffix)]
    return value.strip()


def _subject_token(token: str, property_terms: list[str]) -> bool:
    value = _clean_subject(token)
    if len(value) < 2 or value in _GENERIC_SUBJECTS or value in property_terms:
        return False
    if any(term in value for term in property_terms):
        return False
    if value[0] in "年月日第":
        return False
    if re.fullmatch(r"(?:19|20)\d{2}", value):
        return False
    if any(word in value for word in _ACTION_WORDS):
        return False
    return True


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

    required = [compact(term) for term in constraints.get("required_subjects") or []]
    if required and not all(term in haystack for term in required):
        return "related_context", ["required_subject_not_matched"]

    years = (constraints.get("time_constraints") or {}).get("years") or []
    if years:
        atom_years = set(_YEAR.findall(atom.get("statement") or ""))
        if not atom_years:
            return "partial_support", ["time_missing"]
        if not set(years) & atom_years:
            return "constraint_mismatch", ["time_mismatch"]

    requested = constraints.get("requested_predicates") or []
    for term in constraints.get("property_terms") or []:
        if compact(term) in haystack:
            continue
        # “样本量”是计数类请求，数值型 measurement 即可满足，不要求原文出现该词。
        if term == "样本量" and _predicate_matches(["count"], atom):
            continue
        return "constraint_mismatch", [f"property:{term}"]
    if not _predicate_matches(requested, atom):
        return "constraint_mismatch", ["predicate_mismatch"]

    expected = constraints.get("expected_value_types") or []
    value = atom.get("value")
    if "number" in expected and not (
            atom.get("value_type") == "number" or isinstance(value, (int, float))):
        return "constraint_mismatch", ["value_type_mismatch"]
    return "direct_support", []
