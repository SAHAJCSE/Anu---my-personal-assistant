"""Optional Redis coordination & TTL cache with automatic in-memory fallback.

Anu never depends on Redis for local desktop actions or SQLite memory.
When SKYDIVE_REDIS_URL / REDIS_URL is set and reachable, TTL caching,
rate-limiting, and ephemeral task state use Redis; otherwise everything
falls back transparently to an in-process thread-safe store.
"""
from __future__ import annotations

import collections
import json
import os
import threading
import time
from typing import Any


class OptionalRedisStore:
    """Optional Redis client with fast-fail timeouts and in-memory fallback."""

    def __init__(self, url: str | None = None, connect_timeout: float = 0.5):
        self.url = (url if url is not None else (os.getenv("SKYDIVE_REDIS_URL") or os.getenv("REDIS_URL") or "")).strip()
        self.connect_timeout = connect_timeout
        self._client = None
        self._enabled = False
        self._lock = threading.Lock()
        self._mem_cache: dict[str, tuple[float, Any]] = {}
        self._mem_rates: dict[str, collections.deque[float]] = collections.defaultdict(collections.deque)

        if self.url:
            self._try_connect()

    def _try_connect(self) -> None:
        try:
            import redis
            cli = redis.Redis.from_url(
                self.url,
                socket_connect_timeout=self.connect_timeout,
                socket_timeout=self.connect_timeout,
                decode_responses=True,
            )
            cli.ping()
            self._client = cli
            self._enabled = True
        except Exception:
            self._client = None
            self._enabled = False

    @property
    def enabled(self) -> bool:
        return self._enabled and self._client is not None

    def cache_set(self, key: str, value: Any, ttl_sec: int = 60) -> None:
        payload = json.dumps(value)
        if self.enabled:
            try:
                self._client.setex(f"anu:cache:{key}", max(1, int(ttl_sec)), payload)
                return
            except Exception:
                pass
        with self._lock:
            self._mem_cache[key] = (time.monotonic() + max(1, int(ttl_sec)), value)

    def cache_get(self, key: str, default: Any = None) -> Any:
        if self.enabled:
            try:
                raw = self._client.get(f"anu:cache:{key}")
                return json.loads(raw) if raw is not None else default
            except Exception:
                pass
        with self._lock:
            item = self._mem_cache.get(key)
            if not item:
                return default
            exp, val = item
            if time.monotonic() > exp:
                self._mem_cache.pop(key, None)
                return default
            return val

    def set_task_state(self, req_id: str, state: dict[str, Any], ttl_sec: int = 300) -> None:
        self.cache_set(f"task:{req_id}", state, ttl_sec=ttl_sec)

    def get_task_state(self, req_id: str) -> dict[str, Any] | None:
        val = self.cache_get(f"task:{req_id}")
        return val if isinstance(val, dict) else None

    def allow_rate_limit(self, bucket: str, limit: int = 30, window_sec: int = 60) -> bool:
        now = time.time()
        if self.enabled:
            try:
                k = f"anu:rl:{bucket}"
                pipe = self._client.pipeline()
                pipe.zremrangebyscore(k, 0, now - window_sec)
                pipe.zcard(k)
                pipe.zadd(k, {f"{now}:{threading.get_ident()}": now})
                pipe.expire(k, max(1, int(window_sec)))
                _, count, _, _ = pipe.execute()
                return int(count) < limit
            except Exception:
                pass
        with self._lock:
            dq = self._mem_rates[bucket]
            cutoff = now - window_sec
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            return True


redis_store = OptionalRedisStore()
