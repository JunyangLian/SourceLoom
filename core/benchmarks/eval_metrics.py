"""评测指标：Hit@K、Recall@K、Evidence Recall@K、All Evidence Recall@K、MRR、Fact Coverage。

v0.5 任务书要求明确区分这些指标；历史 `recall@K` 实际等价于 Hit@K，
保留旧字段时必须在报告里标注为 legacy alias，不能继续混用。

所有函数只处理已经召回的条目（search 返回的 items）与标注字段，不访问数据库，
便于单元测试和离线复算。
"""

from __future__ import annotations

import re

_WS = re.compile(r"\s+")


def compact(text: str) -> str:
    return _WS.sub("", (text or "")).lower()


def haystack(entry: dict) -> str:
    return f"{entry.get('name') or ''}\n{entry.get('path') or ''}".replace("\\", "/")


def entry_matches_asset(entry: dict, token: str) -> bool:
    token = (token or "").replace("\\", "/").strip()
    if not token:
        return False
    return token in haystack(entry)


def candidate_entries(item: dict) -> list[dict]:
    """结果条目本身 + 家族里可展开的其他版本都算可见证据。"""
    return [item, *(item.get("family_versions") or [])]


def asset_rank(items: list[dict], token: str) -> int:
    for rank, item in enumerate(items, start=1):
        if any(entry_matches_asset(entry, token) for entry in candidate_entries(item)):
            return rank
    return 0


def first_hit_rank(items: list[dict], gold_assets: list[str]) -> int:
    ranks = [rank for rank in (asset_rank(items, token) for token in gold_assets) if rank]
    return min(ranks) if ranks else 0


def hit_at(items: list[dict], gold_assets: list[str], k: int) -> float:
    return 1.0 if 0 < first_hit_rank(items[:k], gold_assets) else 0.0


def recall_at(items: list[dict], gold_assets: list[str], k: int) -> float:
    """多目标题的 Recall@K：前 K 条覆盖了多少比例的目标文件。"""
    targets = [token for token in gold_assets if token]
    if not targets:
        return 0.0
    found = sum(
        1 for token in targets
        if any(entry_matches_asset(entry, token)
               for item in items[:k] for entry in candidate_entries(item))
    )
    return found / len(targets)


def _range_overlap(entry: dict, evidence: dict) -> bool:
    here = entry.get("range") or {}
    start, end = evidence.get("char_start"), evidence.get("char_end")
    if start is None or end is None:
        return False
    theirs = here.get("startOffset"), here.get("endOffset")
    if theirs[0] is None or theirs[1] is None:
        return False
    return int(start) < int(theirs[1]) and int(theirs[0]) < int(end)


def evidence_match(entry: dict, evidence: dict) -> bool:
    """证据匹配：文件必须一致；页码 / 字符区间 / 引文任一可用即校验。"""
    token = (evidence.get("asset") or evidence.get("path")
             or evidence.get("file") or "")
    if token and not entry_matches_asset(entry, token):
        return False
    page = evidence.get("page")
    if page is not None:
        if entry.get("page") is None or int(entry["page"]) != int(page):
            return False
    sheet = evidence.get("sheet")
    if sheet is not None and entry.get("sheet") is not None:
        if str(entry["sheet"]) != str(sheet):
            return False
    quote = (evidence.get("quote") or "").strip()
    if quote:
        if compact(quote) in compact(entry.get("snippet")):
            return True
        if _range_overlap(entry, evidence):
            return True
        return False
    if evidence.get("char_start") is not None and evidence.get("char_end") is not None:
        return _range_overlap(entry, evidence)
    return True


def evidence_ranks(items: list[dict], gold_evidence: list[dict]) -> list[int]:
    ranks: list[int] = []
    for evidence in gold_evidence:
        rank = 0
        for position, item in enumerate(items, start=1):
            if any(evidence_match(entry, evidence)
                   for entry in candidate_entries(item)):
                rank = position
                break
        ranks.append(rank)
    return ranks


def evidence_recall_at(items: list[dict], gold_evidence: list[dict], k: int) -> float | None:
    if not gold_evidence:
        return None
    ranks = evidence_ranks(items[:k], gold_evidence)
    return sum(1 for rank in ranks if rank) / len(ranks)


def all_evidence_at(items: list[dict], gold_evidence: list[dict], k: int) -> float | None:
    if not gold_evidence:
        return None
    ranks = evidence_ranks(items[:k], gold_evidence)
    return 1.0 if all(ranks) else 0.0


def fact_coverage(items: list[dict], gold_assets: list[str],
                  required_facts: list[str], k: int) -> float | None:
    """所需事实在命中片段的覆盖比例；没有标注事实时返回 None。"""
    facts = [fact for fact in required_facts if str(fact).strip()]
    if not facts:
        return None
    pool = [
        compact(f"{item.get('snippet') or ''}")
        for item in items[:k]
        if not gold_assets or any(
            entry_matches_asset(entry, token)
            for token in gold_assets for entry in candidate_entries(item))
    ]
    if not pool:
        # 没命中目标文件时退而检查前 K 条片段，避免把「文件没命中」重复算成事实缺失。
        pool = [compact(item.get("snippet") or "") for item in items[:k]]
    blob = "\n".join(pool)
    return sum(1 for fact in facts if compact(str(fact)) in blob) / len(facts)


def evaluate_items(item: dict, items: list[dict], k: int) -> dict:
    gold_assets = [token for token in (
        item.get("gold_assets") or item.get("expect") or []) if token]
    gold_evidence = item.get("gold_evidence") or []
    facts = item.get("required_facts") or []
    rank = first_hit_rank(items, gold_assets)
    return {
        "gold_assets": gold_assets,
        "rank": rank,
        "hit@1": hit_at(items, gold_assets, 1),
        f"hit@{k}": hit_at(items, gold_assets, k),
        f"recall@{k}": round(recall_at(items, gold_assets, k), 4),
        f"evidence_recall@{k}": evidence_recall_at(items, gold_evidence, k),
        f"all_evidence_recall@{k}": all_evidence_at(items, gold_evidence, k),
        "mrr": round(1 / rank, 4) if rank else 0.0,
        "fact_coverage": fact_coverage(items, gold_assets, facts, k),
        "evidence_count": len(gold_evidence),
    }
