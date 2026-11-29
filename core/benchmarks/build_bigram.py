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

WATERMARK_KEY = shortwords.WATERMARK_KEY


def backfill(db_path: Path, *, batch: int = 500, limit: int = 0) -> int:
    conn = db.connect(db_path)
    db.init_db(conn)
    total = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    started = time.perf_counter()

    def progress(done: int, seconds: float) -> None:
        print(f"  {done}/{total} chunks · {seconds:.1f}s", flush=True)

    try:
        return shortwords.backfill(conn, batch=batch, limit=limit,
                                   progress=progress)
    finally:
        conn.close()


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
