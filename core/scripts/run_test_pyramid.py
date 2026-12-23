"""SourceLoom 测试金字塔与排序门禁运行器（v0.13 Track D）。

用法：
  python core/scripts/run_test_pyramid.py --tier unit      # 纯单元测试（免 PG，目标 <5s）
  python core/scripts/run_test_pyramid.py --tier ranking   # 排序与召回回归门禁（隔离临时 PG 18）
  python core/scripts/run_test_pyramid.py --tier pg_core   # 核心 RAG / PA / pgvector 集成回归
  python core/scripts/run_test_pyramid.py --tier all       # 全量运行 unit + ranking + pg_core
"""
from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
CORE_ROOT = REPO_ROOT / "core"

DEFAULT_PG_BINS = (
    pathlib.Path(r"C:\ProgramData\ShiyuanPG\installation\18.7.0\bin"),
)

RANKING_FILES = [
    "core/tests/test_recall.py",
    "core/tests/test_retrieval_benchmark.py",
    "core/tests/test_query_constraints.py",
    "core/tests/test_smart_search.py",
    "core/tests/test_mcp.py",
]

PG_CORE_FILES = [
    "core/tests/test_personal_agent_verification.py",
    "core/tests/test_personal_agent_loop.py",
    "core/tests/test_personal_agent_turn_traces.py",
    "core/tests/test_personal_agent_memory_layers_skills.py",
    "core/tests/test_personal_agent_table_calc_and_artifacts.py",
    "core/tests/test_personal_agent_mcp_hitl_redaction.py",
    "core/tests/test_pgvector_dual_read.py",
    "core/tests/test_agent.py",
    "core/tests/test_evaluation_integrity.py",
    "core/tests/test_personal_agent_v0111_answer_grounding.py",
    "core/tests/test_personal_agent_v0111_decision_scope.py",
    "core/tests/test_personal_agent_conversations.py",
    "core/tests/test_personal_agent_memories.py",
    "core/tests/test_personal_agent_beta54b_followups.py",
]


def _find_pg_bin() -> pathlib.Path:
    env_bin = os.environ.get("SHIYUAN_PG_BIN", "").strip()
    if env_bin:
        p = pathlib.Path(env_bin)
        if p.exists():
            return p
    for cand in DEFAULT_PG_BINS:
        if cand.exists():
            return cand
    pg_ctl = shutil.which("pg_ctl")
    if pg_ctl:
        return pathlib.Path(pg_ctl).parent
    raise RuntimeError("未找到 PostgreSQL bin 目录，请设置 SHIYUAN_PG_BIN")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run_pytest(label: str, args: list[str], env: dict[str, str]) -> int:
    print(f"\n=== {label} ===", flush=True)
    t0 = time.perf_counter()
    res = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *args],
        cwd=str(REPO_ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
    )
    elapsed = time.perf_counter() - t0
    print(f"--- {label}: rc={res.returncode} elapsed={elapsed:.2f}s ---", flush=True)
    return int(res.returncode)


def _run_with_temp_pg(tasks: list[tuple[str, list[str]]]) -> int:
    pg_bin = _find_pg_bin()
    initdb = pg_bin / ("initdb.exe" if os.name == "nt" else "initdb")
    pg_ctl = pg_bin / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="shiyuan_pyr_"))
    pg_dir = tmp / "pgdata"
    home_dir = tmp / "home"
    home_dir.mkdir()
    port = _free_port()
    started = False
    overall_rc = 0
    try:
        subprocess.run(
            [str(initdb), "-D", str(pg_dir), "-U", "postgres", "-A", "trust", "--encoding=UTF8", "--locale=C"],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                str(pg_ctl),
                "-D",
                str(pg_dir),
                "-l",
                str(tmp / "pg.log"),
                "-o",
                f"-h 127.0.0.1 -p {port} -c fsync=off -c synchronous_commit=off",
                "start",
            ],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        started = True
        env = os.environ.copy()
        env["SHIYUAN_HOME"] = str(home_dir)
        env["SHIYUAN_DATABASE_URL"] = f"postgresql://postgres@127.0.0.1:{port}/postgres"
        env["PYTHONPATH"] = str(CORE_ROOT)
        for label, args in tasks:
            rc = _run_pytest(label, args, env)
            if rc != 0 and overall_rc == 0:
                overall_rc = rc
    finally:
        if started:
            subprocess.run(
                [str(pg_ctl), "-D", str(pg_dir), "-m", "fast", "stop"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.4)
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"CLEANUP_OK: {not tmp.exists()}", flush=True)
    return overall_rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run SourceLoom test pyramid tiers.")
    parser.add_argument(
        "--tier",
        choices=("unit", "ranking", "pg_core", "all"),
        default="unit",
        help="要运行的测试层级（默认 unit）",
    )
    ns = parser.parse_args(argv)

    env_unit = os.environ.copy()
    env_unit["PYTHONPATH"] = str(CORE_ROOT)

    if ns.tier == "unit":
        return _run_pytest("TIER_UNIT", ["-c", str(CORE_ROOT / "pyproject.toml"), str(CORE_ROOT / "tests"), "-m", "unit"], env_unit)

    if ns.tier == "ranking":
        return _run_with_temp_pg([("TIER_RANKING", RANKING_FILES)])

    if ns.tier == "pg_core":
        return _run_with_temp_pg([("TIER_PG_CORE", PG_CORE_FILES)])

    rc_unit = _run_pytest("TIER_UNIT", ["-c", str(CORE_ROOT / "pyproject.toml"), str(CORE_ROOT / "tests"), "-m", "unit"], env_unit)
    rc_pg = _run_with_temp_pg([
        ("TIER_RANKING", RANKING_FILES),
        ("TIER_PG_CORE", PG_CORE_FILES),
    ])
    return rc_unit or rc_pg


if __name__ == "__main__":
    raise SystemExit(main())
