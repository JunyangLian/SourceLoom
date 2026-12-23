"""pgvector 0.8.7 (halfvec + HNSW) vs 旧 int8 内存矩阵对照基准（默认 50k × 384 维）。

用法：
  python core/scripts/bench_pgvector_vs_int8.py
  python core/scripts/bench_pgvector_vs_int8.py --rows 50000 --dim 384 --queries 30
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import numpy as np

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "core"))

PG_BIN = pathlib.Path(r"C:\ProgramData\ShiyuanPG\installation\18.7.0\bin")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    arr = sorted(values)
    idx = min(len(arr) - 1, int(round((p / 100.0) * (len(arr) - 1))))
    return round(arr[idx], 3)


def _generate_clustered_vectors(rows: int, dim: int, seed: int = 42, n_clusters: int = 40):
    rng = np.random.default_rng(seed)
    centers = rng.normal(0.0, 1.0, size=(n_clusters, dim)).astype(np.float32)
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)
    assign = rng.integers(0, n_clusters, size=rows)
    noise = rng.normal(0.0, 0.08, size=(rows, dim)).astype(np.float32)
    vecs = centers[assign] + noise
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs, centers


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=50000)
    parser.add_argument("--dim", type=int, default=384)
    parser.add_argument("--queries", type=int, default=30)
    parser.add_argument("--topk", type=int, default=10)
    args = parser.parse_args()

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="shiyuan_bench50k_"))
    pg_dir = tmp / "pgdata"
    home_dir = tmp / "home"
    home_dir.mkdir()
    port = _free_port()
    started = False

    try:
        subprocess.run(
            [str(PG_BIN / "initdb.exe"), "-D", str(pg_dir), "-U", "postgres", "-A", "trust", "--encoding=UTF8", "--locale=C"],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                str(PG_BIN / "pg_ctl.exe"),
                "-D",
                str(pg_dir),
                "-l",
                str(tmp / "pg.log"),
                "-o",
                f"-h 127.0.0.1 -p {port} -c fsync=off -c synchronous_commit=off -c maintenance_work_mem=256MB -c shared_buffers=256MB",
                "start",
            ],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        started = True

        os.environ["SHIYUAN_HOME"] = str(home_dir)
        os.environ["SHIYUAN_DATABASE_URL"] = f"postgresql://postgres@127.0.0.1:{port}/postgres"
        os.environ["SHIYUAN_DATABASE_SCHEMA"] = "bench_pgv"

        from shiyuan import db, embeddings

        conn = db.connect()
        db.init_db(conn)
        if not embeddings.pgvector_available(conn):
            raise RuntimeError("pgvector 未就绪")

        print(f"[GEN] Generating {args.rows} x {args.dim} clustered float32 vectors...", flush=True)
        vecs, centers = _generate_clustered_vectors(args.rows, args.dim)
        rng = np.random.default_rng(123)
        q_idx = rng.integers(0, centers.shape[0], size=args.queries)
        queries = centers[q_idx] + rng.normal(0.0, 0.06, size=(args.queries, args.dim)).astype(np.float32)
        queries /= np.linalg.norm(queries, axis=1, keepdims=True)

        # Ground truth exact float32 cosine top-k
        gt_sims = queries @ vecs.T
        gt_topk = [set(np.argpartition(-gt_sims[i], args.topk)[: args.topk].tolist()) for i in range(args.queries)]

        print("[LOAD] Bulk inserting via psycopg COPY...", flush=True)
        t_load0 = time.perf_counter()
        raw_conn = conn._conn  # noqa: SLF001
        with raw_conn.cursor() as cur:
            with cur.copy(
                "COPY chunk_embeddings (chunk_id, asset_id, model, dim, vector, embedding, updated_at) FROM STDIN"
            ) as copy:
                for i in range(args.rows):
                    v = vecs[i]
                    lit = "[" + ",".join(f"{float(x):.5f}" for x in v) + "]"
                    copy.write_row((f"c{i}", f"a{i % 500}", "bench-m", args.dim, v.tobytes(), lit, "2026-12-22T00:00:00Z"))
        raw_conn.commit()
        load_s = time.perf_counter() - t_load0
        print(f"[LOAD] Done in {load_s:.2f}s", flush=True)

        print("[INDEX] Building partial HNSW halfvec_cosine_ops index (m=16, ef_construction=64)...", flush=True)
        t_idx0 = time.perf_counter()
        conn.execute(
            f"CREATE INDEX idx_bench_hnsw ON chunk_embeddings"
            f" USING hnsw ((embedding::halfvec({args.dim})) halfvec_cosine_ops)"
            f" WITH (m = 16, ef_construction = 64)"
            f" WHERE model = 'bench-m' AND dim = {args.dim} AND embedding IS NOT NULL"
        )
        conn.commit()
        hnsw_build_s = time.perf_counter() - t_idx0
        idx_size_row = conn.execute("SELECT pg_size_pretty(pg_relation_size('idx_bench_hnsw')) AS sz, pg_relation_size('idx_bench_hnsw') AS bytes").fetchone()
        print(f"[INDEX] Done in {hnsw_build_s:.2f}s size={idx_size_row['sz']}", flush=True)

        # 1. Benchmark pgvector HNSW (ef_search=64 & 100)
        pgv_results = {}
        for ef_search in (64, 100, 200):
            conn.execute(f"SET hnsw.ef_search = {ef_search}")
            conn.execute("SET hnsw.iterative_scan = relaxed_order")
            latencies: list[float] = []
            recalls: list[float] = []
            for i in range(args.queries):
                q_lit = "[" + ",".join(f"{float(x):.5f}" for x in queries[i]) + "]"
                t0 = time.perf_counter()
                rows = conn.execute(
                    f"SELECT chunk_id FROM chunk_embeddings"
                    f" WHERE model = 'bench-m' AND dim = {args.dim} AND embedding IS NOT NULL"
                    f" ORDER BY embedding::halfvec({args.dim}) <=> ?::halfvec({args.dim}) LIMIT {args.topk}",
                    (q_lit,),
                ).fetchall()
                latencies.append((time.perf_counter() - t0) * 1000.0)
                got = {int(str(r["chunk_id"])[1:]) for r in rows}
                recalls.append(len(got & gt_topk[i]) / float(args.topk))
            pgv_results[f"ef_{ef_search}"] = {
                "recall_at_10": round(sum(recalls) / len(recalls), 4),
                "p50_ms": _pct(latencies, 50),
                "p95_ms": _pct(latencies, 95),
                "python_cache_mb": 0.0,
            }

        # 2. Benchmark legacy int8 matrix cache
        t_build0 = time.perf_counter()
        cache = embeddings._build_cache(conn, "bench-m")  # noqa: SLF001
        int8_build_ms = (time.perf_counter() - t_build0) * 1000.0
        int8_bytes = (
            cache["matrix"][: cache["rows"]].nbytes
            + cache["scales"][: cache["rows"]].nbytes
            + cache["norms"][: cache["rows"]].nbytes
        )
        int8_mb = round(int8_bytes / (1024 * 1024), 2)

        int8_latencies: list[float] = []
        int8_recalls: list[float] = []
        matrix = cache["matrix"][: cache["rows"]]
        norms = cache["norms"][: cache["rows"]]
        ids = cache["ids"]
        for i in range(args.queries):
            qv = queries[i]
            t0 = time.perf_counter()
            q_norm = float(np.linalg.norm(qv))
            q_peak = float(np.max(np.abs(qv)))
            q_scale = q_peak / 127.0
            qq = np.clip(np.rint(qv / q_scale), -127, 127).astype(np.float32)
            scores = np.empty(cache["rows"], dtype=np.float32)
            for start in range(0, cache["rows"], 16384):
                scores[start : start + 16384] = matrix[start : start + 16384].astype(np.float32) @ qq
            scores *= (q_scale / q_norm)
            scores /= norms
            top_idx = np.argpartition(-scores, args.topk)[: args.topk]
            int8_latencies.append((time.perf_counter() - t0) * 1000.0)
            got = {int(str(ids[j])[1:]) for j in top_idx}
            int8_recalls.append(len(got & gt_topk[i]) / float(args.topk))

        summary = {
            "rows": args.rows,
            "dim": args.dim,
            "queries": args.queries,
            "topk": args.topk,
            "load_s": round(load_s, 2),
            "hnsw_build_s": round(hnsw_build_s, 2),
            "hnsw_index_size": idx_size_row["sz"],
            "hnsw_index_mb": round(int(idx_size_row["bytes"]) / (1024 * 1024), 2),
            "pgvector": pgv_results,
            "int8_cache": {
                "cold_build_ms": round(int8_build_ms, 2),
                "python_cache_mb": int8_mb,
                "recall_at_10": round(sum(int8_recalls) / len(int8_recalls), 4),
                "p50_ms": _pct(int8_latencies, 50),
                "p95_ms": _pct(int8_latencies, 95),
            },
        }
        print("\n=== BENCHMARK_SUMMARY ===")
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        conn.close()
        return 0
    finally:
        if started:
            subprocess.run(
                [str(PG_BIN / "pg_ctl.exe"), "-D", str(pg_dir), "-m", "fast", "stop"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.5)
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"CLEANUP_OK: {not tmp.exists()}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
