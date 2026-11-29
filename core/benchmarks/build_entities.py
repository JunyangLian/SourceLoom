"""重建确定性实体与共现关系索引（Task 18）。

不调用模型；从当前 chunk 与文件名抽取编号、版本、染色体、学名、代码与主题词。
可重复执行，重建为全量替换。

用法：
    cd core
    python -m benchmarks.build_entities --db D:/.../shiyuan.db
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

from shiyuan import db, derived, entities  # noqa: E402


def build(db_path: Path) -> dict:
    conn = db.connect(db_path)
    db.init_db(conn)
    started = time.perf_counter()

    def progress(done: int, total: int) -> None:
        print(f"  {done}/{total} 文档 · {time.perf_counter() - started:.1f}s",
              flush=True)

    try:
        result = entities.rebuild(conn, progress=progress)
        derived.clear_entities(conn)
        conn.commit()
        result["coverage"] = entities.coverage(conn)
    finally:
        conn.close()
    result["seconds"] = round(time.perf_counter() - started, 1)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重建实体与共现关系索引")
    parser.add_argument("--db", required=True)
    args = parser.parse_args(argv)
    path = Path(args.db)
    if not path.exists():
        raise SystemExit(f"数据库不存在：{path}")
    print(json.dumps(build(path), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
