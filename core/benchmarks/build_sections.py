"""为已有库回填文档层级（Task 16）。

新解析的文件会在 indexer 中自动建 Section；这个脚本只处理升级前已有 chunk 的版本。
按版本逐个重建，可重复执行；已有层级的版本默认跳过。

用法：
    cd core
    python -m benchmarks.build_sections --db D:/.../shiyuan.db
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import db, sections  # noqa: E402


def backfill(db_path: Path, *, limit: int = 0) -> dict:
    conn = db.connect(db_path)
    db.init_db(conn)
    started = time.perf_counter()

    def progress(index: int, total: int, totals: dict) -> None:
        print(f"  {index}/{total} 版本 · {totals['sections']} 章节 · "
              f"{time.perf_counter() - started:.1f}s", flush=True)

    try:
        totals = sections.rebuild_missing(conn, limit=limit, progress=progress)
    finally:
        conn.close()
    totals["seconds"] = round(time.perf_counter() - started, 1)
    return totals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="回填文档层级（Section）")
    parser.add_argument("--db", required=True)
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 个版本，0 为全部")
    args = parser.parse_args(argv)
    path = Path(args.db)
    if not path.exists():
        raise SystemExit(f"数据库不存在：{path}")
    print(f"回填 {path}")
    totals = backfill(path, limit=max(0, args.limit))
    print(f"完成：{totals}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
