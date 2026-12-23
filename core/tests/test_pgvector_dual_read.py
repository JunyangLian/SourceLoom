"""Track C 集成测试：pgvector 0.8.7 双写、渐进回填、部分 HNSW 索引与双读回退。"""
from __future__ import annotations

import math

import pytest

from shiyuan import db, embeddings, indexer, scanner, store

pytestmark = pytest.mark.pg


def _vec_from_text(text: str) -> list[float]:
    """确定性 8 维合成向量，避免测试访问外部模型。"""
    t = text.lower()
    features = [
        ("专利", "创新", "patent"),
        ("采购", "付款", "验收"),
        ("气候", "碳排", "排放"),
        ("基因", "染色体", "序列"),
        ("财务", "预算", "审计"),
        ("合同", "租约", "保修"),
        ("模型", "算法", "网络"),
        ("实验", "样本", "对照"),
    ]
    vec = [0.05 + sum(1.0 for kw in grp if kw in t) for grp in features]
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _setup_corpus(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(
        embeddings,
        "embed_texts",
        lambda settings, texts: [_vec_from_text(t) for t in texts],
    )
    embeddings.update_settings(
        conn,
        {"provider": "ollama", "model": "fake-embed-8d", "base_url": "http://127.0.0.1:11434"},
    )
    root_a = tmp_path / "lib_a"
    root_b = tmp_path / "lib_b"
    root_a.mkdir()
    root_b.mkdir()
    (root_a / "采购规则.md").write_text("远帆采购第一批付款与验收流程说明。", encoding="utf-8")
    (root_a / "专利创新.txt").write_text("发明专利的创新点在于全局比对算法。", encoding="utf-8")
    (root_b / "碳排研究.md").write_text("碳排放与气候政策的实证模型分析。", encoding="utf-8")
    (root_b / "基因记录.md").write_text("性染色体基因序列与样本实验对照。", encoding="utf-8")

    sid_a = store.add_source(conn, root_a)["source_id"]
    sid_b = store.add_source(conn, root_b)["source_id"]
    for sid in (sid_a, sid_b):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)
    return sid_a, sid_b


def test_pgvector_v22_dual_write_and_hnsw_index(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "pgv.db")
    try:
        db.init_db(conn)
        assert db.SCHEMA_VERSION >= 22
        if not embeddings.pgvector_available(conn):
            pytest.skip("当前 PostgreSQL 实例未安装 pgvector 扩展")

        _setup_corpus(conn, tmp_path, monkeypatch)
        res = embeddings.index_pending(conn, limit=100)
        assert res["indexed"] == 4

        st = embeddings.pgvector_status(conn, "fake-embed-8d")
        assert st["available"] is True
        assert st["total"] == 4
        assert st["pgvector_ready"] == 4
        assert st["pending_backfill"] == 0

        idx_rows = conn.execute(
            "SELECT indexname FROM pg_indexes"
            " WHERE schemaname = current_schema()"
            " AND tablename = 'chunk_embeddings'"
            " AND indexname LIKE 'idx_ce_hnsw_%'"
        ).fetchall()
        assert idx_rows, "双写完成后应自动创建部分 HNSW 索引"
    finally:
        conn.close()


def test_pgvector_dual_read_parity_and_scope_pushdown(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "pgv_parity.db")
    try:
        db.init_db(conn)
        if not embeddings.pgvector_available(conn):
            pytest.skip("当前 PostgreSQL 实例未安装 pgvector 扩展")

        sid_a, sid_b = _setup_corpus(conn, tmp_path, monkeypatch)
        embeddings.index_pending(conn, limit=100)

        # 全库对照：pgvector ON vs OFF（BYTEA/int8）
        monkeypatch.delenv("SHIYUAN_PGVECTOR", raising=False)
        hits_pgv = embeddings.semantic_chunks(conn, "采购 付款 验收", top_k=4)
        assert hits_pgv and hits_pgv[0]["path"].endswith("采购规则.md")

        monkeypatch.setenv("SHIYUAN_PGVECTOR", "off")
        hits_legacy = embeddings.semantic_chunks(conn, "采购 付款 验收", top_k=4)
        assert [h["chunk_id"] for h in hits_pgv] == [h["chunk_id"] for h in hits_legacy]
        for a, b in zip(hits_pgv, hits_legacy):
            assert abs(a["similarity"] - b["similarity"]) < 1e-2

        # 作用域下推：source_id / ext / allowed_assets / excluded_assets
        monkeypatch.delenv("SHIYUAN_PGVECTOR", raising=False)
        hits_src = embeddings.semantic_chunks(conn, "碳排放 模型", source_id=sid_b, top_k=4)
        assert hits_src and hits_src[0]["path"].endswith("碳排研究.md")
        assert all("lib_b" in h["path"] for h in hits_src)

        hits_ext = embeddings.semantic_chunks(conn, "专利 创新", ext="txt", top_k=4)
        assert len(hits_ext) == 1 and hits_ext[0]["path"].endswith("专利创新.txt")

        allowed = {hits_src[0]["asset_id"]}
        hits_allow = embeddings.semantic_chunks(conn, "采购 付款", allowed_assets=allowed, top_k=4)
        assert all(h["asset_id"] in allowed for h in hits_allow)

        hits_excl = embeddings.semantic_chunks(conn, "采购 付款", excluded_assets={hits_pgv[0]["asset_id"]}, top_k=4)
        assert all(h["asset_id"] != hits_pgv[0]["asset_id"] for h in hits_excl)
    finally:
        conn.close()


def test_pgvector_backfill_and_graceful_fallback(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "pgv_backfill.db")
    try:
        db.init_db(conn)
        if not embeddings.pgvector_available(conn):
            pytest.skip("当前 PostgreSQL 实例未安装 pgvector 扩展")

        _setup_corpus(conn, tmp_path, monkeypatch)
        embeddings.index_pending(conn, limit=100)

        # 模拟迁移前的旧 BYTEA-only 数据（embedding 为 NULL）
        conn.execute("UPDATE chunk_embeddings SET embedding = NULL")
        conn.commit()
        assert embeddings.pgvector_status(conn, "fake-embed-8d")["pending_backfill"] == 4

        # 未回填完时自动回退到 BYTEA，不丢召回
        fallback_hits = embeddings.semantic_chunks(conn, "专利 创新", top_k=4)
        assert fallback_hits and fallback_hits[0]["path"].endswith("专利创新.txt")

        # 回填后切回 pgvector 路径
        bf = embeddings.backfill_pgvector(conn, model="fake-embed-8d", limit=100)
        assert bf["available"] is True and bf["backfilled"] == 4 and bf["remaining"] == 0
        pgv_hits = embeddings.semantic_chunks(conn, "专利 创新", top_k=4)
        assert pgv_hits and pgv_hits[0]["path"].endswith("专利创新.txt")

        # 模拟无 pgvector 扩展的外部 PG：写和查均正常走回退路径
        monkeypatch.setattr(embeddings, "pgvector_available", lambda _c: False)
        no_ext_hits = embeddings.semantic_chunks(conn, "基因 染色体", top_k=4)
        assert no_ext_hits and no_ext_hits[0]["path"].endswith("基因记录.md")
    finally:
        conn.close()


def test_warm_cache_auto_backfills_and_skips_int8_cache(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "pgv_warm.db")
    try:
        db.init_db(conn)
        if not embeddings.pgvector_available(conn):
            pytest.skip("当前 PostgreSQL 实例未安装 pgvector 扩展")

        _setup_corpus(conn, tmp_path, monkeypatch)
        embeddings.index_pending(conn, limit=100)
        # 模拟遗留 BYTEA-only 数据
        conn.execute("UPDATE chunk_embeddings SET embedding = NULL")
        conn.commit()
        assert embeddings.pgvector_status(conn, "fake-embed-8d")["pending_backfill"] == 4

        # 清空进程级 int8 缓存后执行 warm_cache：应自动回填并跳过重建 int8 缓存
        with embeddings._VECTOR_CACHE_LOCK:
            embeddings._VECTOR_CACHE.clear()
            embeddings._VECTOR_CACHE.update(embeddings._new_cache())

        monkeypatch.setattr(embeddings, "embed_texts", lambda settings, texts: [_vec_from_text(t) for t in texts])
        real_connect = db.connect

        def _warm_conn(*a, **kw):
            return real_connect(tmp_path / "pgv_warm.db")

        monkeypatch.setattr(embeddings.db, "connect", _warm_conn)
        embeddings.warm_cache()

        st = embeddings.pgvector_status(conn, "fake-embed-8d")
        assert st["pending_backfill"] == 0 and st["pgvector_ready"] == 4
        assert embeddings._VECTOR_CACHE["rows"] == 0
    finally:
        conn.close()
