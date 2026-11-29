"""Zvec 可靠性测试（Task 22/23 补充）：增量、并发、崩溃恢复。

只测 Zvec 0.8.1 的原生行为，不接入产品链路。所有结果来自本机实测：
- 增量：新增 / 更新 / 删除后，统计与全文检索是否立即一致；
- 并发：4 个读线程持续查询，同时 1 个写线程批量插入并删除；
- 崩溃：子进程写入一部分并 flush、再写一部分后 `os._exit`，
  父进程重新打开集合并检查已提交与未 flush 的数据。

用法（在 core 目录）：
    python -m benchmarks.zvec_reliability --json D:/tmp/v05/zvec_reliability.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path


def _schema(zvec):
    return zvec.CollectionSchema(
        name="reliability",
        fields=[
            zvec.FieldSchema("id", zvec.DataType.STRING, nullable=False),
            zvec.FieldSchema(
                "content", zvec.DataType.STRING, nullable=False,
                index_param=zvec.FtsIndexParam(
                    tokenizer_name="ngram",
                    filters=["lowercase"],
                    extra_params='{"ngram_min":2,"ngram_max":3}')),
        ],
    )


def _docs(zvec, prefix: str, start: int, count: int, text: str):
    return [zvec.Doc(f"{prefix}{index:05d}",
                     fields={"id": f"{prefix}{index:05d}",
                             "content": text.format(index=index)})
            for index in range(start, start + count)]


def _insert(collection, docs: list, size: int = 1000) -> None:
    """Zvec 单次写入上限 1024，按批提交。"""
    for offset in range(0, len(docs), size):
        collection.insert(docs[offset:offset + size])


def _ids(collection, marker: str, topk: int = 10) -> list[str]:
    import zvec

    result = collection.query(
        queries=zvec.Query(field_name="content",
                           fts=zvec.Fts(match_string=marker)),
        topk=topk, output_fields=["id"])
    return [hit.fields["id"] for hit in result]


def _content(collection, doc_id: str) -> str | None:
    """按主键精确回读，不受 ngram 模糊匹配影响。"""
    found = collection.fetch([doc_id], output_fields=["content"],
                             include_vector=False)
    doc = found.get(doc_id)
    if doc is None:
        return None
    fields = doc.fields if hasattr(doc, "fields") else doc
    return fields.get("content")


def _stats(collection) -> dict:
    """CollectionStats 不是 JSON 原生类型，转成普通字典。"""
    value = collection.stats
    return {
        "doc_count": int(value.doc_count),
        "index_completeness": dict(value.index_completeness),
    }


def _p(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * ratio))], 2)


def run_incremental(zvec, workdir: Path, base_count: int) -> dict:
    path = workdir / "incremental"
    collection = zvec.create_and_open(str(path), _schema(zvec))
    try:
        started = time.perf_counter()
        _insert(collection, _docs(zvec, "base", 0, base_count,
                                  "baseline old{index:05d}x common"))
        collection.flush()
        insert_s = time.perf_counter() - started
        stats_before = _stats(collection)

        started = time.perf_counter()
        _insert(collection, _docs(zvec, "inc", 0, base_count // 2,
                                  "incremental new{index:05d}x common"))
        collection.flush()
        incremental_s = time.perf_counter() - started

        updated = collection.update([
            zvec.Doc("base00043", fields={
                "id": "base00043", "content": "changed new00043x common"})])
        collection.flush()
        deleted = collection.delete(["base00042"])
        collection.flush()
        stats_after = _stats(collection)

        checks = {
            "inserted_content": _content(collection, "inc00001"),
            "updated_content": _content(collection, "base00043"),
            "deleted_content": _content(collection, "base00042"),
            "fts_incremental_hits": _ids(collection, "incremental", topk=20),
            "deleted_status": str(deleted[0].code()) if deleted else None,
            "updated_status": str(updated[0].code()) if updated else None,
        }
        expected = base_count + base_count // 2 - 1
        passed = (
            "incremental" in (checks["inserted_content"] or "")
            and "changed" in (checks["updated_content"] or "")
            and "old00043" not in (checks["updated_content"] or "")
            and checks["deleted_content"] is None
            and stats_after["doc_count"] == expected
        )
        return {
            "passed": passed,
            "stats_before": stats_before,
            "stats_after": stats_after,
            "expected_doc_count": expected,
            "insert_seconds": round(insert_s, 2),
            "incremental_seconds": round(incremental_s, 2),
            "checks": checks,
        }
    finally:
        collection.close()


def run_concurrency(zvec, workdir: Path, base_count: int,
                    readers: int = 4) -> dict:
    path = workdir / "concurrency"
    collection = zvec.create_and_open(str(path), _schema(zvec))
    try:
        _insert(collection, _docs(zvec, "seed", 0, base_count,
                                  "seed common {index:05d}"))
        collection.flush()
        errors: list[str] = []
        latencies: list[float] = []
        stop = threading.Event()

        def reader(number: int) -> None:
            while not stop.is_set():
                started = time.perf_counter()
                try:
                    _ids(collection, "seed common", topk=5)
                except Exception as exc:  # noqa: BLE001 - 记录而不是中断
                    if len(errors) < 5:
                        errors.append(f"reader{number}: {type(exc).__name__}: {exc}")
                latencies.append((time.perf_counter() - started) * 1000)

        def writer() -> None:
            try:
                for batch in range(10):
                    _insert(collection, _docs(
                        zvec, f"writ{batch}", 0, 50, "writer marker {index:05d}"))
                    collection.flush()
                    collection.delete(
                        [f"writ{batch}{index:05d}" for index in range(25)])
                    collection.flush()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"writer: {type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=reader, args=(index,))
                   for index in range(readers)]
        for thread in threads:
            thread.start()
        writer_thread = threading.Thread(target=writer)
        started = time.perf_counter()
        writer_thread.start()
        writer_thread.join()
        stop.set()
        for thread in threads:
            thread.join()
        elapsed = time.perf_counter() - started
        expected = base_count + 10 * 50 - 10 * 25
        stats = _stats(collection)
        return {
            "passed": not errors and stats["doc_count"] == expected,
            "doc_count": stats["doc_count"],
            "expected_doc_count": expected,
            "errors": errors,
            "queries": len(latencies),
            "qps": round(len(latencies) / elapsed, 1) if elapsed else 0,
            "p50_ms": _p(latencies, 0.5),
            "p95_ms": _p(latencies, 0.95),
            "seconds": round(elapsed, 2),
        }
    finally:
        collection.close()


CHILD = r"""
import os
import sys
import zvec

path = sys.argv[1]
collection = zvec.open(path)
collection.insert([zvec.Doc(f"flushed{index:05d}",
                            fields={"id": f"flushed{index:05d}",
                                    "content": "flushed crash content"})
                   for index in range(200)])
collection.flush()
collection.insert([zvec.Doc(f"unflushed{index:05d}",
                            fields={"id": f"unflushed{index:05d}",
                                    "content": "unflushed crash content"})
                   for index in range(300)])
os._exit(7)
"""


REOPEN = r"""
import json
import sys
import zvec

collection = zvec.open(sys.argv[1])
stats = collection.stats


def ids(marker):
    result = collection.query(
        queries=zvec.Query(field_name="content",
                           fts=zvec.Fts(match_string=marker)),
        topk=10, output_fields=["id"])
    return [hit.fields["id"] for hit in result]


print(json.dumps({
    "doc_count": int(stats.doc_count),
    "flushed_hits": len(ids("flushed crash")),
    "unflushed_hits": len(ids("unflushed crash")),
}, ensure_ascii=False))
collection.close()
"""


def run_crash(zvec, workdir: Path, base_count: int = 100) -> dict:
    path = workdir / "crash"
    collection = zvec.create_and_open(str(path), _schema(zvec))
    try:
        _insert(collection, _docs(zvec, "base", 0, base_count,
                                  "baseline steady content"))
        collection.flush()
    finally:
        collection.close()

    child = workdir / "crash_child.py"
    child.write_text(CHILD, encoding="utf-8")
    started = time.perf_counter()
    result = subprocess.run([sys.executable, str(child), str(path)],
                            capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=180)
    crash_seconds = time.perf_counter() - started

    # 重新打开放在子进程，便于捕获原生层打印的崩溃残留告警。
    reopen_child = workdir / "crash_reopen.py"
    reopen_child.write_text(REOPEN, encoding="utf-8")
    reopened = subprocess.run([sys.executable, str(reopen_child), str(path)],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=180)
    opened = False
    reopen_error = None
    doc_count = flushed = unflushed = None
    try:
        payload = json.loads((reopened.stdout or "").strip().splitlines()[-1])
        opened = True
        doc_count = payload["doc_count"]
        flushed = payload["flushed_hits"]
        unflushed = payload["unflushed_hits"]
    except (ValueError, IndexError) as exc:
        reopen_error = (f"{type(exc).__name__}: {exc}; "
                        f"stderr={(reopened.stderr or '')[-300:]}")

    stderr = reopened.stderr or ""
    expected = base_count + 200 + 300
    return {
        "passed": opened and doc_count == expected,
        "child_returncode": result.returncode,
        "crash_seconds": round(crash_seconds, 2),
        "reopen_returncode": reopened.returncode,
        "reopen_ok": opened,
        "reopen_error": reopen_error,
        "doc_count": doc_count,
        "expected_doc_count": expected,
        "flushed_hits": flushed,
        "unflushed_hits": unflushed,
        "crash_residue_warning": "crash residue" in stderr,
        "stderr_tail": stderr[-400:],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zvec 增量/并发/崩溃恢复测试")
    parser.add_argument("--docs", type=int, default=2000,
                        help="增量与并发测试的基础文档数")
    parser.add_argument("--workdir", default=None)
    parser.add_argument("--json", default=None)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)

    try:
        import zvec
    except ImportError:
        print("未安装 zvec；请先 pip install zvec==0.8.1", file=sys.stderr)
        return 2

    workdir = Path(args.workdir) if args.workdir else Path(
        tempfile.mkdtemp(prefix="zvec-reliability-"))
    workdir.mkdir(parents=True, exist_ok=True)
    report = {"zvec_version": getattr(zvec, "__version__", "unknown"),
              "docs": args.docs, "tests": {}}
    try:
        for name, function in (
                ("incremental", run_incremental),
                ("concurrency", run_concurrency),
                ("crash", run_crash)):
            started = time.perf_counter()
            try:
                results = function(zvec, workdir, args.docs)
            except Exception as exc:  # noqa: BLE001 - 单测失败要继续跑其余项
                results = {"passed": False,
                           "error": f"{type(exc).__name__}: {exc}",
                           "trace": traceback.format_exc()[-800:]}
            results["seconds"] = round(time.perf_counter() - started, 2)
            report["tests"][name] = results
            print(f"[{name}] passed={results.get('passed')} "
                  f"seconds={results['seconds']}")
    finally:
        if not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"完整结果：{args.json}")
    return 0 if all(item.get("passed") for item in report["tests"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
