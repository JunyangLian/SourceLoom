"""为已有数据库回填 chunk_bigram（两字词倒排）。

新解析的 chunk 会在 indexer 中自动写入；这个脚本只处理升级前已有的 chunk。
按 rowid 水位分批写入，可重复执行；已回填的部分不会重复插入。

用法：
    cd core
    python -m benchmarks.build_bigram --db D:/ShiyuanData/shiyuan.db
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import db, shortwords  # noqa: E402

WATERMARK_KEY = "bigram_backfill_rowid"


def backfill(db_path: Path, *, batch: int = 500, limit: int = 0) -> int:
    conn = db.connect(db_path)
    db.init_db(conn)
    total = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (WATERMARK_KEY,)).fetchone()
    start = int(row[0]) if row and str(row[0]).isdigit() else 0
    done = 0
    started = time.perf_counter()
    try:
        while True:
            rows = conn.execute(
                "SELECT rowid, text FROM chunks WHERE rowid > ?"
                " ORDER BY rowid LIMIT ?", (start, batch)).fetchall()
            if not rows:
                break
            first, last = int(rows[0][0]), int(rows[-1][0])
            conn.execute(
                "DELETE FROM chunk_bigram WHERE rowid BETWEEN ? AND ?", (first, last))
            conn.executemany(
                "INSERT INTO chunk_bigram(rowid, tokens) VALUES (?, ?)",
                [(int(row[0]), shortwords.tokens(row[1] or "")) for row in rows],
            )
            start = last
            conn.execute(
                "INSERT INTO app_settings(key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (WATERMARK_KEY, str(start)),
            )
            conn.commit()
            done += len(rows)
            print(f"  {done}/{total} chunks · {time.perf_counter() - started:.1f}s",
                  flush=True)
            if limit and done >= limit:
                break
    finally:
        conn.close()
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回填 chunk_bigram 两字词索引")
    parser.add_argument("--db", required=True)
    parser.add_argument("--batch", type=int, default=500)
    parser.add_argument("--limit", type=int, default=0, help="只回填前 N 个 chunk，0 为全部")
    args = parser.parse_args(argv)

    path = Path(args.db)
    if not path.exists():
        raise SystemExit(f"数据库不存在：{path}")
    print(f"回填 {path}")
    done = backfill(path, batch=max(1, args.batch), limit=max(0, args.limit))
    print(f"完成：{done} chunks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
