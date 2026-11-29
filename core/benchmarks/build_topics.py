"""重建文档主题索引（Task 17）。

主题来自文件夹、重复出现的文件名/章节主题词与版本家族，不调用模型。
可重复执行；主题 ID 稳定，成员按当前可用文档重算。

用法：
    cd core
    python -m benchmarks.build_topics --db D:/.../shiyuan.db
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiyuan import db, derived, topics  # noqa: E402


def build(db_path: Path) -> dict:
    conn = db.connect(db_path)
    db.init_db(conn)
    started = time.perf_counter()
    try:
        result = topics.rebuild(conn)
        derived.clear_topics(conn)
        conn.commit()
        result["coverage"] = topics.coverage(conn)
    finally:
        conn.close()
    result["seconds"] = round(time.perf_counter() - started, 1)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重建文档主题索引")
    parser.add_argument("--db", required=True)
    args = parser.parse_args(argv)
    path = Path(args.db)
    if not path.exists():
        raise SystemExit(f"数据库不存在：{path}")
    print(json.dumps(build(path), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
