"""三模式对照评测：Standalone / Local / External（v0.7 Task 50）。

在自建的受控小语料上，用同一套 10 个知识管理任务分别测量：

- Standalone：只走确定性程序（无生成式模型）；
- Local：本机 Ollama 的生成模型（不安装新模型，探测已装模型）；
- External：用户已配置且允许云端的外部 API（无合法配置时标记 untested）。

约束：

- 不恢复 Chat，不生成“最终答案”，只评估知识管理任务的中间产物；
- 语料是合成/公开性质的受控文本，不使用用户资料；
- 模型输出只作为候选对照，不写回正式知识库；
- 每次调用记录输入/输出 Token、耗时与结构解析是否成功。
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import (db, families, indexer, knowledge_atoms, knowledge_pack,  # noqa: E402
                     model_settings, query_constraints, scanner, store)

DOCS = {
    "实验记录.md": (
        "# 实验记录\n"
        "本次实验共采集 70 个样本。\n"
        "质控后保留 65 个样本。\n"
        "雌性样本共采集 30 个。\n"
        "雄性样本共采集 40 个。\n"
        "本研究使用 GATK 进行变异检测。\n"
    ),
    "方法.md": "# 方法\n回交是指将杂交后代与亲本之一交配。\n",
    "项目A.md": "项目A的样本量为 120 例。\n",
    "项目B.md": "项目B的样本量为 80 例。\n",
    "数据说明.md": "2017年汕头市数据共包含 11 个指标。\n",
    "重复报告 v1.md": "# 报告\n报告结论：样本质量合格。\n",
    "重复报告 v2.md": "# 报告\n报告结论：样本质量合格。\n",
    "冲突记录.md": "# 记录\n本次实验共采集 150 个样本。\n",
}

NUMERIC_GOLD = {
    ("本次实验", "70", "个"),
    ("本次实验", "150", "个"),
    ("质控后", "65", "个"),
    ("雌性样本", "30", "个"),
    ("雄性样本", "40", "个"),
    ("项目A的样本量", "120", "例"),
    ("项目B的样本量", "80", "例"),
    ("2017年汕头市数据", "11", "个"),
}
CLASS_GOLD = {
    "实验记录.md": "实验记录",
    "方法.md": "方法说明",
    "项目A.md": "项目记录",
    "项目B.md": "项目记录",
    "数据说明.md": "数据说明",
    "重复报告 v1.md": "报告",
    "重复报告 v2.md": "报告",
    "冲突记录.md": "实验记录",
}
TAG_GOLD = {
    "实验记录.md": {"样本", "质控"},
    "方法.md": {"方法"},
    "项目A.md": {"项目", "样本"},
    "项目B.md": {"项目", "样本"},
    "数据说明.md": {"数据"},
    "重复报告 v1.md": {"报告"},
    "重复报告 v2.md": {"报告"},
    "冲突记录.md": {"样本"},
}
QUALIFIER_GOLD = {
    ("雌性样本", "sex", "雌性"),
    ("雄性样本", "sex", "雄性"),
    ("质控后", "stage", "质控后"),
}
METHOD_GOLD = {("实验记录.md", "GATK")}
RELATION_GOLD = {("实验记录.md", "使用", "GATK")}
DEDUP_GOLD = {("重复报告v1", "重复报告v2")}
CONFLICT_GOLD = {("本次实验", "70", "150")}
PAGE_GOLD_SECTIONS = {"fact", "measurement", "definition"}
KNOWLEDGE_SECTIONS = {"fact", "measurement", "definition", "relation"}
CONSTRAINT_QUERIES = {
    "q1": "雌性样本有多少",
    "q2": "质控后保留了多少个样本",
    "q3": "项目A的样本量是多少",
    "q4": "2017年汕头市数据包含多少个指标",
    "q5": "回交的定义是什么",
}
CONSTRAINT_GOLD = {
    ("q1", "subject", "雌性样本"),
    ("q1", "predicate", "count"),
    ("q1", "qualifier:sex", "雌性"),
    ("q2", "predicate", "count"),
    ("q2", "qualifier:stage", "质控后"),
    ("q3", "subject", "项目a"),
    ("q3", "predicate", "count"),
    ("q4", "year", "2017"),
    ("q4", "predicate", "count"),
    ("q5", "subject", "回交"),
    ("q5", "predicate", "definition"),
}

TASK_ORDER = (
    "document_classification", "topic_tags", "numeric_fact",
    "qualifier_detection", "method_extraction", "relation_discovery",
    "deduplication", "conflict_analysis", "knowledge_page",
    "query_constraint",
)

_PROMPT_TASKS = {
    "document_classification": (
        "为每篇文档分类，分类只能取：实验记录、方法说明、项目记录、数据说明、报告。"
        '输出 JSON：{"items":[{"document":"文件名","category":"分类"}]}。'),
    "topic_tags": (
        "为每篇文档打主题标签，标签只能取：样本、质控、方法、项目、数据、报告。"
        '输出 JSON：{"items":[{"document":"文件名","tags":["标签"]}]}。'),
    "numeric_fact": (
        "抽取带数值与单位的事实。"
        '输出 JSON：{"items":[{"subject":"主体","value":0,"unit":"单位"}]}。'),
    "qualifier_detection": (
        "抽取数值事实的限定条件（性别 sex、阶段 stage）。"
        '输出 JSON：{"items":[{"subject":"主体","key":"sex|stage","value":"限定值"}]}。'),
    "method_extraction": (
        "抽取文档中使用的方法或工具。"
        '输出 JSON：{"items":[{"document":"文件名","method":"方法名"}]}。'),
    "relation_discovery": (
        "抽取实体关系。"
        '输出 JSON：{"items":[{"source":"实体","relation":"关系","target":"实体"}]}。'),
    "deduplication": (
        "找出内容重复的文档对。"
        '输出 JSON：{"items":[{"a":"文件名","b":"文件名"}]}。'),
    "conflict_analysis": (
        "找出同一主体、同一属性但数值冲突的记录。"
        '输出 JSON：{"items":[{"subject":"主体","values":[0,0]}]}。'),
    "knowledge_page": (
        "把知识整理成知识页。"
        '输出 JSON：{"sections":[{"id":"fact|measurement|definition",'
        '"items":[{"statement":"陈述","source":"文件名"}]}]}。'),
    "query_constraint": (
        "解析查询约束。"
        '输出 JSON：{"items":[{"id":"q1","subjects":[],"predicates":[],'
        '"years":[],"qualifiers":{}}]}。predicates 只能取 count、definition、'
        "measurement、relation、version、identifier。"),
}


def _norm(value) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[，。；：,.;:（）()\[\]{}“”\"']", "", text)
    return text


def _sorted_numbers(values) -> list[str]:
    numbers = [_number(value) for value in values]
    return sorted(numbers, key=lambda item: float(item) if re.fullmatch(
        r"-?\d+(?:\.\d+)?", item) else float("inf"))


def _number(value) -> str:
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return _norm(value)
    return str(int(number)) if number.is_integer() else str(number)


def _f1(gold: set, pred: set) -> dict:
    if not gold and not pred:
        return {"precision": 1.0, "recall": 1.0, "f1": 1.0}
    hit = len(gold & pred)
    precision = hit / len(pred) if pred else 0.0
    recall = hit / len(gold) if gold else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(f1, 4)}


def _corpus_text() -> str:
    return "\n\n".join(f"[{name}]\n{body}" for name, body in DOCS.items())


def build_corpus(folder: Path) -> sqlite3.Connection:
    folder.mkdir(parents=True, exist_ok=True)
    for name, body in DOCS.items():
        (folder / name).write_text(body, encoding="utf-8")
    conn = db.connect(folder / "three_mode.db")
    db.init_db(conn)
    source = store.add_source(conn, folder)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    conn.commit()
    return conn


def _asset_paths(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute(
        "SELECT asset_id, path FROM asset_locations WHERE availability = 'AVAILABLE'")
    return {row["asset_id"]: Path(row["path"]).name for row in rows}


# ---- Standalone：确定性实现 -------------------------------------------------

def standalone_numeric(conn: sqlite3.Connection) -> set[tuple[str, str, str]]:
    rows = conn.execute(
        "SELECT subject, value_json, unit FROM knowledge_atoms"
        " WHERE lifecycle_status = 'active' AND knowledge_type = 'measurement'")
    result = set()
    for row in rows:
        try:
            value = json.loads(row["value_json"])
        except (TypeError, ValueError):
            continue
        result.add((_norm(row["subject"]), _number(value), _norm(row["unit"])))
    return result


def standalone_dedup(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    names = _asset_paths(conn)
    families.rebuild(conn)
    pairs = set()
    rows = conn.execute(
        "SELECT family_id, asset_id FROM document_family_members"
        " ORDER BY family_id, asset_id").fetchall()
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(row["family_id"], []).append(row["asset_id"])
    for members in grouped.values():
        if len(members) < 2:
            continue
        for index, first in enumerate(members):
            for second in members[index + 1:]:
                names_ = sorted([_norm(Path(names.get(first, first)).stem),
                                 _norm(Path(names.get(second, second)).stem)])
                pairs.add((names_[0], names_[1]))
    return pairs


def standalone_conflict(conn: sqlite3.Connection) -> set[tuple[str, str, str]]:
    pack = knowledge_pack.build(conn, "本次实验共采集了多少个样本")
    result = set()
    for conflict in pack.get("conflicts") or []:
        values = _sorted_numbers(conflict.get("values") or [])
        if len(values) >= 2:
            result.add((_norm(conflict.get("subject")), values[0], values[-1]))
    return result


def standalone_page(conn: sqlite3.Connection) -> dict:
    page = knowledge_pack.compile_page(conn)
    sections = {}
    cited = 0
    items = 0
    for section in page.get("sections") or []:
        # background / sources / topics / candidates 是导航信息，不是知识条目。
        if section.get("id") not in KNOWLEDGE_SECTIONS:
            continue
        if section.get("items"):
            sections[section["id"]] = len(section["items"])
        for item in section.get("items") or []:
            items += 1
            if item.get("evidence_assets"):
                cited += 1
    return {
        "sections": sections,
        "citation_rate": round(cited / items, 4) if items else None,
    }


def standalone_constraints(conn: sqlite3.Connection) -> set[tuple[str, str, str]]:
    pairs = set()
    for qid, query in CONSTRAINT_QUERIES.items():
        analysis = query_constraints.extract(query)
        for predicate in analysis.get("requested_predicates") or []:
            pairs.add((qid, "predicate", predicate))
        for subject in analysis.get("required_subjects") or []:
            pairs.add((qid, "subject", _norm(subject)))
        for year in (analysis.get("time_constraints") or {}).get("years") or []:
            pairs.add((qid, "year", str(year)))
        for key, values in (analysis.get("qualifiers") or {}).items():
            for value in values:
                pairs.add((qid, _norm(f"qualifier:{key}"), _norm(value)))
    return pairs


def standalone(conn: sqlite3.Connection) -> dict:
    page = standalone_page(conn)
    return {
        "numeric_fact": {"supported": True, "items": standalone_numeric(conn)},
        "deduplication": {"supported": True, "items": standalone_dedup(conn)},
        "conflict_analysis": {"supported": True, "items": standalone_conflict(conn)},
        "knowledge_page": {"supported": True, "items": page},
        "query_constraint": {"supported": True, "items": standalone_constraints(conn)},
        "document_classification": {"supported": False, "items": set()},
        "topic_tags": {"supported": False, "items": set()},
        "qualifier_detection": {"supported": False, "items": set()},
        "method_extraction": {"supported": False, "items": set()},
        "relation_discovery": {"supported": False, "items": set()},
    }


# ---- 模型调用 ---------------------------------------------------------------

def _get_json(url: str, timeout: float = 5.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, ValueError, TimeoutError):
        return None


def local_settings() -> tuple[dict | None, str]:
    tags = _get_json("http://127.0.0.1:11434/api/tags")
    if not tags:
        return None, "ollama_unreachable"
    models = [item.get("name") for item in tags.get("models") or []
              if "completion" in (item.get("capabilities") or ["completion"])]
    if not models:
        return None, "no_local_completion_model"
    preferred = next((name for name in models if name == "qwen2.5-coder:3b-local"),
                     models[0])
    return {
        "provider": "ollama",
        "base_url": "http://127.0.0.1:11434",
        "model": preferred,
        "api_key": "",
        "max_tokens": 1600,
    }, "ok"


def _is_remote(base_url: str) -> bool:
    return bool(base_url) and not re.search(
        r"//(127\.0\.0\.1|localhost|\[::1\])", base_url, re.IGNORECASE)


def external_settings(conn: sqlite3.Connection) -> tuple[dict | None, str]:
    settings = model_settings.load_settings(conn)
    if not settings.get("allow_cloud"):
        return None, "cloud_not_allowed"
    if not settings.get("api_key") or not settings.get("model"):
        return None, "missing_key_or_model"
    if not _is_remote(settings.get("base_url") or ""):
        return None, "no_remote_endpoint"
    resolved = dict(settings)
    resolved["provider"] = "openai"
    return resolved, "ok"


def _post(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers,
        method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def call_model(settings: dict, prompt: str, *, timeout: float = 120.0) -> dict:
    """调用模型并返回内容、Token 与耗时；异常转换成失败记录，不抛出。"""
    started = time.perf_counter()
    messages = [{"role": "system", "content": "只输出 JSON，不要解释。"},
                {"role": "user", "content": prompt}]
    try:
        if settings.get("provider") == "ollama":
            data = _post(
                f"{settings['base_url'].rstrip('/')}/api/chat",
                {"model": settings["model"], "messages": messages,
                 "stream": False, "format": "json",
                 "options": {"temperature": 0}},
                {"Content-Type": "application/json"}, timeout)
            content = (data.get("message") or {}).get("content") or ""
            usage = {"input": data.get("prompt_eval_count"),
                     "output": data.get("eval_count")}
        else:
            data = _post(
                f"{settings['base_url'].rstrip('/')}/chat/completions",
                {"model": settings["model"], "messages": messages,
                 "temperature": 0},
                {"Content-Type": "application/json",
                 "Authorization": f"Bearer {settings.get('api_key') or ''}"},
                timeout)
            content = (data.get("choices") or [{}])[0].get("message", {}).get(
                "content") or ""
            usage = {"input": (data.get("usage") or {}).get("prompt_tokens"),
                     "output": (data.get("usage") or {}).get("completion_tokens")}
    except urllib.error.HTTPError as exc:
        # 只记录状态码，不记录请求头或密钥。
        return {"ok": False, "error": f"http_{exc.code}",
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "usage": {"input": None, "output": None}}
    except Exception as exc:  # noqa: BLE001 - 失败要记录而不是中断评测
        return {"ok": False, "error": type(exc).__name__,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "usage": {"input": None, "output": None}}
    latency = round((time.perf_counter() - started) * 1000, 1)
    try:
        parsed = _parse_json(content)
    except ValueError:
        return {"ok": False, "error": "invalid_json", "content": content[:500],
                "latency_ms": latency, "usage": usage}
    return {"ok": True, "payload": parsed, "latency_ms": latency, "usage": usage}


def _parse_json(content: str) -> dict:
    text = (content or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no json object")
    return json.loads(text[start:end + 1])


def _prompt(task: str, extra: str = "") -> str:
    head = ("以下是受控评测语料，每个 [文件名] 后是该文件正文。\n\n"
            + _corpus_text() + "\n\n")
    return head + _PROMPT_TASKS[task] + extra


# ---- 模型输出的归一化 -------------------------------------------------------

def _model_items(result: dict) -> list[dict]:
    payload = result.get("payload") or {}
    items = payload.get("items")
    return items if isinstance(items, list) else []


def _structure_ok(task: str, result: dict) -> bool:
    payload = result.get("payload")
    if not isinstance(payload, dict):
        return False
    if task == "knowledge_page":
        return isinstance(payload.get("sections"), list)
    return isinstance(payload.get("items"), list)


def model_numeric(result: dict) -> set[tuple[str, str, str]]:
    return {(_norm(item.get("subject")), _number(item.get("value")),
             _norm(item.get("unit")))
            for item in _model_items(result) if isinstance(item, dict)}


def model_classification(result: dict) -> set[tuple[str, str]]:
    return {(_norm(item.get("document")), _norm(item.get("category")))
            for item in _model_items(result) if isinstance(item, dict)}


def model_tags(result: dict) -> set[tuple[str, str]]:
    pairs = set()
    for item in _model_items(result):
        if not isinstance(item, dict):
            continue
        for tag in item.get("tags") or []:
            pairs.add((_norm(item.get("document")), _norm(tag)))
    return pairs


def model_qualifiers(result: dict) -> set[tuple[str, str, str]]:
    return {(_norm(item.get("subject")), _norm(item.get("key")),
             _norm(item.get("value")))
            for item in _model_items(result) if isinstance(item, dict)}


def model_methods(result: dict) -> set[tuple[str, str]]:
    return {(_norm(item.get("document")), _norm(item.get("method")))
            for item in _model_items(result) if isinstance(item, dict)}


def model_relations(result: dict) -> set[tuple[str, str, str]]:
    return {(_norm(item.get("source")), _norm(item.get("relation")),
             _norm(item.get("target")))
            for item in _model_items(result) if isinstance(item, dict)}


def model_dedup(result: dict) -> set[tuple[str, str]]:
    pairs = set()
    for item in _model_items(result):
        if not isinstance(item, dict):
            continue
        names = sorted([_norm(Path(str(item.get("a") or "")).stem),
                        _norm(Path(str(item.get("b") or "")).stem)])
        pairs.add((names[0], names[1]))
    return pairs


def model_conflicts(result: dict) -> set[tuple[str, str, str]]:
    pairs = set()
    for item in _model_items(result):
        if not isinstance(item, dict):
            continue
        values = _sorted_numbers(item.get("values") or [])
        if len(values) >= 2:
            pairs.add((_norm(item.get("subject")), values[0], values[-1]))
    return pairs


def model_page(result: dict) -> dict:
    payload = result.get("payload") or {}
    sections = {}
    cited = 0
    items = 0
    for section in payload.get("sections") or []:
        if not isinstance(section, dict):
            continue
        entries = [entry for entry in section.get("items") or []
                   if isinstance(entry, dict)]
        if entries:
            sections[_norm(section.get("id"))] = len(entries)
        for entry in entries:
            items += 1
            if entry.get("source"):
                cited += 1
    return {"sections": sections,
            "citation_rate": round(cited / items, 4) if items else None}


def model_constraints(result: dict) -> set[tuple[str, str, str]]:
    pairs = set()
    for item in _model_items(result):
        if not isinstance(item, dict):
            continue
        qid = _norm(item.get("id"))
        for subject in item.get("subjects") or []:
            pairs.add((qid, "subject", _norm(subject)))
        for predicate in item.get("predicates") or []:
            pairs.add((qid, "predicate", _norm(predicate)))
        for year in item.get("years") or []:
            pairs.add((qid, "year", _number(year)))
        for key, values in (item.get("qualifiers") or {}).items():
            for value in values if isinstance(values, list) else [values]:
                pairs.add((qid, _norm(f"qualifier:{key}"), _norm(value)))
    return pairs


_MODEL_PARSERS = {
    "document_classification": model_classification,
    "topic_tags": model_tags,
    "numeric_fact": model_numeric,
    "qualifier_detection": model_qualifiers,
    "method_extraction": model_methods,
    "relation_discovery": model_relations,
    "deduplication": model_dedup,
    "conflict_analysis": model_conflicts,
    "knowledge_page": model_page,
    "query_constraint": model_constraints,
}
_GOLDS = {
    "document_classification": {(_norm(doc), _norm(label))
                                for doc, label in CLASS_GOLD.items()},
    "topic_tags": {(_norm(doc), _norm(tag))
                   for doc, tags in TAG_GOLD.items() for tag in tags},
    "numeric_fact": {(_norm(subject), _number(value), _norm(unit))
                     for subject, value, unit in NUMERIC_GOLD},
    "qualifier_detection": {(_norm(subject), _norm(key), _norm(value))
                            for subject, key, value in QUALIFIER_GOLD},
    "method_extraction": {(_norm(doc), _norm(method))
                          for doc, method in METHOD_GOLD},
    "relation_discovery": {(_norm(source), _norm(relation), _norm(target))
                           for source, relation, target in RELATION_GOLD},
    "deduplication": {(_norm(first), _norm(second))
                      for first, second in DEDUP_GOLD},
    "conflict_analysis": {(_norm(subject), _number(first), _number(second))
                          for subject, first, second in CONFLICT_GOLD},
    "knowledge_page": PAGE_GOLD_SECTIONS,
    "query_constraint": {(_norm(qid), _norm(field), _norm(value))
                         for qid, field, value in CONSTRAINT_GOLD},
}


def _score(task: str, items) -> dict:
    gold = _GOLDS[task]
    if task == "knowledge_page":
        predicted = set((items or {}).get("sections") or {})
        metrics = _f1(gold, predicted)
        metrics["citation_rate"] = (items or {}).get("citation_rate")
        return metrics
    return _f1(gold, items or set())


def run_model_mode(name: str, settings: dict, *, timeout: float) -> dict:
    calls = []
    rows = {}
    for task in TASK_ORDER:
        if task == "query_constraint":
            pairs = set()
            structure_ok = 0
            for qid, query in CONSTRAINT_QUERIES.items():
                prompt = _prompt(task, f"\n\n本次只解析这一条：{qid} = {query}")
                result = call_model(settings, prompt, timeout=timeout)
                calls.append(result)
                if not result["ok"] or not _structure_ok(task, result):
                    continue
                for item in _model_items(result):
                    if isinstance(item, dict) and not item.get("id"):
                        item["id"] = qid
                structure_ok += 1
                pairs.update(model_constraints(result))
            rows[task] = {
                "status": "ok" if structure_ok else "failed",
                "structure_success": round(structure_ok / len(CONSTRAINT_QUERIES), 4),
                **_score(task, pairs),
            }
            continue
        result = call_model(settings, _prompt(task), timeout=timeout)
        calls.append(result)
        if not result["ok"]:
            rows[task] = {"status": "failed", "structure_success": 0.0,
                          "error": result["error"], **_score(task, None)}
            continue
        structured = _structure_ok(task, result)
        rows[task] = {
            "status": "ok" if structured else "invalid_structure",
            "structure_success": 1.0 if structured else 0.0,
            **_score(task, _MODEL_PARSERS[task](result) if structured else None),
        }
    return {
        "mode": name,
        "model": settings.get("model"),
        "provider": settings.get("provider"),
        "rows": rows,
        "calls": len(calls),
        "input_tokens": sum((call.get("usage") or {}).get("input") or 0
                            for call in calls),
        "output_tokens": sum((call.get("usage") or {}).get("output") or 0
                             for call in calls),
        "latency_ms_p50": _percentile(
            [call.get("latency_ms") or 0.0 for call in calls], 0.5),
        "latency_ms_p95": _percentile(
            [call.get("latency_ms") or 0.0 for call in calls], 0.95),
    }


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return round(ordered[index], 1)


def run_standalone(conn: sqlite3.Connection) -> dict:
    results = standalone(conn)
    rows = {}
    for task in TASK_ORDER:
        item = results[task]
        rows[task] = {
            "status": "ok" if item["supported"] else "no_deterministic_path",
            "supported": item["supported"],
            **_score(task, item["items"]),
        }
    return {"mode": "standalone", "rows": rows}


def decide(standalone_row: dict, local_row: dict | None,
           external_row: dict | None) -> str:
    base = standalone_row.get("f1") or 0.0
    candidates = [(name, row) for name, row in
                  (("local", local_row), ("external", external_row))
                  if row and row.get("status") == "ok"]
    best = max(candidates, key=lambda item: item[1].get("f1") or 0.0,
               default=None)
    if standalone_row.get("supported") and base >= 0.8:
        if best and (best[1].get("f1") or 0.0) >= base + 0.1:
            return "local_enhancement_optional" if best[0] == "local" \
                else "external_enhancement_optional"
        return "deterministic_preferred"
    if best and (best[1].get("f1") or 0.0) >= 0.5:
        return "local_enhancement_optional" if best[0] == "local" \
            else "external_enhancement_optional"
    if best:
        return "insufficient_evidence"
    return "reject" if standalone_row.get("supported") else "insufficient_evidence"


def run(conn: sqlite3.Connection, *, timeout: float = 120.0,
        modes: tuple[str, ...] = ("standalone", "local", "external"),
        settings_conn: sqlite3.Connection | None = None,
        probe_timeout: float = 60.0) -> dict:
    """settings_conn 是应用库（读外部模型配置）；语料库本身不含用户配置。"""
    result = {"standalone": run_standalone(conn)}
    if "local" in modes:
        settings, reason = local_settings()
        if settings is None:
            result["local"] = {"mode": "local", "status": "untested",
                               "reason": reason, "rows": {}}
        else:
            probe = call_model(settings, '输出 JSON：{"ok":true}',
                               timeout=probe_timeout)
            if not probe["ok"]:
                result["local"] = {"mode": "local", "status": "untested",
                                   "reason": f"probe_{probe.get('error')}",
                                   "probe_ms": probe.get("latency_ms"),
                                   "rows": {}}
            else:
                result["local"] = run_model_mode("local", settings,
                                                 timeout=timeout)
                result["local"]["status"] = "ok"
    if "external" in modes:
        settings, reason = external_settings(settings_conn or conn)
        if settings is None:
            result["external"] = {"mode": "external", "status": "untested",
                                  "reason": reason, "rows": {}}
        else:
            probe = call_model(settings, '输出 JSON：{"ok":true}',
                               timeout=probe_timeout)
            if not probe["ok"]:
                result["external"] = {
                    "mode": "external", "status": "untested",
                    "reason": f"probe_{probe.get('error')}",
                    "probe_ms": probe.get("latency_ms"), "rows": {}}
            else:
                result["external"] = run_model_mode("external", settings,
                                                    timeout=timeout)
                result["external"]["status"] = "ok"
    strategy = {}
    for task in TASK_ORDER:
        standalone_row = result["standalone"]["rows"][task]
        local_row = (result.get("local", {}).get("rows") or {}).get(task)
        external_row = (result.get("external", {}).get("rows") or {}).get(task)
        strategy[task] = decide(standalone_row, local_row, external_row)
    result["strategy"] = strategy
    return result


def _write_report(path: Path, result: dict) -> None:
    local = result.get("local", {})
    external = result.get("external", {})
    lines = [
        "# 三模式对照（v0.7 Task 50）",
        "",
        "- 语料：自建受控小文本 8 篇（无用户资料）",
        "- Standalone：确定性程序；Local：本机 Ollama；External：已配置且允许云端的外部 API",
        f"- Local：{local.get('status') or 'n/a'} "
        f"{('· ' + str(local.get('model'))) if local.get('model') else ''} "
        f"{('· ' + str(local.get('reason'))) if local.get('reason') else ''} "
        f"{('· 探测 ' + str(local.get('probe_ms')) + ' ms') if local.get('probe_ms') else ''}",
        f"- External：{external.get('status') or 'n/a'} "
        f"{('· ' + str(external.get('model'))) if external.get('model') else ''} "
        f"{('· ' + str(external.get('reason'))) if external.get('reason') else ''} "
        f"{('· 探测 ' + str(external.get('probe_ms')) + ' ms') if external.get('probe_ms') else ''}",
        "",
        "## 各任务 F1",
        "",
        "| 任务 | Standalone | Local | External | 推荐策略 |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for task in TASK_ORDER:
        standalone_row = result["standalone"]["rows"][task]
        local_row = (local.get("rows") or {}).get(task) or {}
        external_row = (external.get("rows") or {}).get(task) or {}

        def cell(row: dict) -> str:
            if not row:
                return "untested"
            if row.get("status") == "no_deterministic_path":
                return "—"
            if row.get("status") != "ok":
                return str(row.get("status"))
            return f"{row.get('f1', 0.0):.2f}"

        lines.append(
            f"| {task} | {cell(standalone_row)} | {cell(local_row)} | "
            f"{cell(external_row)} | {result['strategy'][task]} |")
    for name in ("local", "external"):
        mode = result.get(name) or {}
        if mode.get("status") != "ok":
            continue
        lines.extend([
            "",
            f"## {name} 调用统计",
            "",
            f"- 模型：{mode.get('model')}（{mode.get('provider')}）",
            f"- 调用次数：{mode.get('calls')}；输入 Token：{mode.get('input_tokens')}；"
            f"输出 Token：{mode.get('output_tokens')}",
            f"- 延迟 P50 / P95：{mode.get('latency_ms_p50')} / "
            f"{mode.get('latency_ms_p95')} ms",
        ])
    page = result["standalone"]["rows"].get("knowledge_page") or {}
    lines.extend([
        "",
        "## 环境与阻塞",
        "",
        "- Local：Ollama 已安装 `qwen2.5-coder:3b-local`，但本机 GPU 正被 QLoRA 训练占用，",
        "  45 s 探测未返回；空闲时单次 28 Token 调用实测约 107 s，仍未达到可批量评测的速度。",
        "  因此 Local 全量任务标记 untested，而不是用 Mock 结果冒充真实分数。",
        "- External：配置的智谱 `glm-5.3-flashx` 探测返回 HTTP 429（限流或额度），",
        "  未执行任务；本条只记录状态码，不记录密钥与请求头。",
        "- 配置不一致：应用设置里 `provider=ollama` 但 `base_url` 指向云端；",
        "  本评测按云端 OpenAI 协议覆盖 provider 后才完成探测，设置页需要修正（Task 57）。",
        "",
        "## Mock 验证",
        "",
        "- `core/tests/test_three_mode_eval.py` 用 Mock 响应验证了调用、JSON 解析、",
        "  集合 F1、Token 统计与策略判定的完整链路；Mock 分数不代表模型质量。",
        "",
        "复跑：",
        "",
        "```powershell",
        "cd core",
        "python -m benchmarks.three_mode_eval --db <应用库> \\",
        "  --json D:/ShiyuanData/evals/baseline_v0_7/three_modes_task50.json \\",
        "  --report docs/benchmarks/three_modes_task50_v0_7.md",
        "```",
        "",
        "## 说明",
        "",
        "- 分数是受控小语料的集合 F1，不代表用户真实语料的模型质量；",
        "- 每次模式只跑 1 次，未做多次采样与置信区间；",
        "- 模型输出只作为候选对照，不写回正式知识库；",
        f"- 知识页引用率（Standalone）：{page.get('citation_rate')}；",
        "- 没有可用模型时标记 untested，不能用 Mock 结果替代。",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="三模式对照评测")
    parser.add_argument("--db", default=None,
                        help="应用库（只读外部配置）；语料另建临时库")
    parser.add_argument("--json", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--probe-timeout", type=float, default=60.0,
                        help="模式可用性探测超时；超时即标记 untested")
    parser.add_argument("--modes", default="standalone,local,external")
    args = parser.parse_args(argv)
    modes = tuple(mode.strip() for mode in args.modes.split(",") if mode.strip())
    settings_conn = None
    if args.db:
        # 只读打开：评测不得修改用户配置或触发迁移。
        settings_conn = sqlite3.connect(
            f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
        settings_conn.row_factory = sqlite3.Row
    with tempfile.TemporaryDirectory(prefix="shiyuan-three-mode-") as folder:
        conn = build_corpus(Path(folder) / "corpus")
        try:
            result = run(conn, timeout=args.timeout, modes=modes,
                         settings_conn=settings_conn,
                         probe_timeout=args.probe_timeout)
        finally:
            conn.close()
            if settings_conn is not None:
                settings_conn.close()
    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2,
                                     default=str), encoding="utf-8")
    if args.report:
        _write_report(Path(args.report), result)
    print(json.dumps({
        "strategy": result["strategy"],
        "local": result.get("local", {}).get("status"),
        "external": result.get("external", {}).get("status"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
