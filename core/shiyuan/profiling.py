"""轻量分阶段计时：只在显式传入 profile 字典时记录，默认零开销。"""

from __future__ import annotations

from time import perf_counter


def now() -> float:
    return perf_counter()


def add_ms(profile: dict | None, key: str, started: float) -> None:
    """把 started 到现在的耗时累加到 profile[key]（毫秒）。"""
    if profile is None:
        return
    profile[key] = round(profile.get(key, 0.0) + (perf_counter() - started) * 1000, 2)
