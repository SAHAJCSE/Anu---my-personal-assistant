"""High-resolution latency profiler and structured request logger (time.perf_counter_ns)."""
from __future__ import annotations

import collections
import json
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "anu_metrics.log"
MAX_LOG_BYTES = 2 * 1024 * 1024  # 2 MB cap with simple rotation


def new_request_id() -> str:
    return uuid.uuid4().hex[:8]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


class LatencyTracker:
    """Thread-safe rolling latency metrics store with P50 / P90 / P95 reporting."""

    def __init__(self, maxlen: int = 200, log_to_file: bool = True):
        self._lock = threading.Lock()
        self._buckets: dict[str, collections.deque[float]] = collections.defaultdict(
            lambda: collections.deque(maxlen=maxlen)
        )
        self._log_to_file = log_to_file

    def record(self, stage: str, duration_ms: float, req_id: str = "", extra: dict[str, Any] | None = None) -> None:
        ms = round(max(0.0, float(duration_ms)), 3)
        with self._lock:
            self._buckets[stage].append(ms)
        if self._log_to_file and stage != "intent.route":
            rec = {"ts": round(time.time(), 3), "req_id": req_id, "stage": stage, "ms": ms}
            if extra:
                # Never write free-text search queries to persistent metrics logs
                rec.update({k: v for k, v in extra.items() if k != "query"})
            try:
                LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
                if LOG_PATH.exists() and LOG_PATH.stat().st_size > MAX_LOG_BYTES:
                    bak = LOG_PATH.with_suffix(".log.old")
                    LOG_PATH.replace(bak)
                with LOG_PATH.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
            except OSError:
                pass

    @contextmanager
    def measure(self, stage: str, req_id: str = "", extra: dict[str, Any] | None = None):
        t0 = time.perf_counter_ns()
        try:
            yield
        finally:
            ms = (time.perf_counter_ns() - t0) / 1_000_000.0
            self.record(stage, ms, req_id=req_id, extra=extra)

    def stats(self, stage: str) -> dict[str, float]:
        with self._lock:
            vals = list(self._buckets.get(stage, ()))
        return {
            "count": len(vals),
            "p50_ms": _percentile(vals, 50),
            "p90_ms": _percentile(vals, 90),
            "p95_ms": _percentile(vals, 95),
            "last_ms": round(vals[-1], 2) if vals else 0.0,
        }

    def report(self) -> dict[str, dict[str, float]]:
        with self._lock:
            keys = sorted(self._buckets.keys())
        return {k: self.stats(k) for k in keys}

    def format_report(self) -> str:
        rep = self.report()
        if not rep:
            return "No latency metrics recorded yet."
        lines = []
        for stage, s in rep.items():
            lines.append(
                f"{stage}: n={int(s['count'])} p50={s['p50_ms']}ms p90={s['p90_ms']}ms p95={s['p95_ms']}ms"
            )
        return "\n".join(lines)

    @staticmethod
    def snapshot_resources() -> dict[str, float]:
        """Return current process RAM (MB), CPU (%), and thread count via psutil."""
        try:
            import os
            import psutil
            proc = psutil.Process(os.getpid())
            rss_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
            cpu_pct = round(proc.cpu_percent(interval=0.0), 2)
            threads = float(proc.num_threads())
            return {"rss_mb": rss_mb, "cpu_pct": cpu_pct, "threads": threads}
        except Exception:
            return {"rss_mb": 0.0, "cpu_pct": 0.0, "threads": float(threading.active_count())}


def init_optional_monitoring(sentry_dsn: str = "") -> dict[str, bool]:
    """Initialize optional Sentry / OpenTelemetry if installed and configured."""
    status = {"sentry": False, "opentelemetry": False}
    if sentry_dsn:
        try:
            import sentry_sdk
            sentry_sdk.init(dsn=sentry_dsn, traces_sample_rate=0.1)
            status["sentry"] = True
        except Exception:
            pass
    try:
        import opentelemetry  # noqa: F401
        status["opentelemetry"] = True
    except Exception:
        pass
    return status


tracker = LatencyTracker()
