"""查询与建库共用的中文分词，以及 PostgreSQL tsquery 构造。

历史版本使用 SQLite FTS5 的 trigram / unicode61 两套倒排；迁移到 PostgreSQL 后，
正文由 jieba 预先分词写入 `chunks.search_text`，由生成列 `chunks.tsv` 建 GIN 索引。
建库与查询必须使用同一套切分，因此统一走这里的 `segment()`。
"""

from __future__ import annotations

import jieba

# 避免 jieba 启动日志污染服务输出。
jieba.setLogLevel(60)


def segment(text: str) -> str:
    """把文本切成空格分隔的词序列（搜索模式，保留子词以提升召回）。"""
    if not text:
        return ""
    words: list[str] = []
    for word in jieba.cut_for_search(text):
        token = word.strip().lower()
        if token:
            words.append(token)
    return " ".join(words)


def _quote(token: str) -> str:
    return "'" + token.replace("'", "''") + "'"


def tsquery_or(units: list[str]) -> str:
    """把多个查询单元拼成 tsquery：单元内部 AND，单元之间 OR。"""
    parts: list[str] = []
    for unit in units:
        tokens = [token for token in segment(unit).split() if token]
        if not tokens:
            continue
        parts.append("(" + " & ".join(_quote(token) for token in tokens) + ")")
    return " | ".join(parts)
