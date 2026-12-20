import asyncio
import json
import secrets
import time
from collections import defaultdict, deque

from redis.asyncio import Redis

from nexora.core.config import get_settings
from nexora.core.exceptions import RateLimitExceededError


class RateLimiter:
    """Hybrid Redis sliding-window rate limiter with in-memory fallback."""

    def __init__(self) -> None:
        self._redis: Redis | None = None
        self._local_windows: dict[str, deque[float]] = defaultdict(deque)
        self._local_ws_tickets: dict[str, tuple[float, dict[str, str]]] = {}
        self._lock = asyncio.Lock()

    async def init_redis(self) -> None:
        settings = get_settings()
        if not settings.redis_enabled:
            return
        try:
            client = Redis.from_url(settings.redis_url, decode_responses=True)
            await client.ping()
            self._redis = client
        except Exception:
            self._redis = None

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def check_and_increment(self, key: str, limit: int, window_seconds: int = 60) -> int:
        """Increment request counter for key; raise RateLimitExceededError if limit exceeded."""
        if self._redis is not None:
            try:
                redis_key = f"nexora:rl:{key}:{int(time.time() // window_seconds)}"
                count = await self._redis.incr(redis_key)
                if count == 1:
                    await self._redis.expire(redis_key, window_seconds + 5)
                if count > limit:
                    raise RateLimitExceededError(retry_after_seconds=window_seconds)
                return int(count)
            except RateLimitExceededError:
                raise
            except Exception:
                # Fallback to local limiter if Redis temporarily drops
                pass

        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            q = self._local_windows[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                raise RateLimitExceededError(retry_after_seconds=window_seconds)
            q.append(now)
            return len(q)

    async def get_recent_count(self, key: str, window_seconds: int = 60) -> int:
        """Inspect current count in window without blocking (used by risk velocity checks)."""
        if self._redis is not None:
            try:
                redis_key = f"nexora:vel:{key}:{int(time.time() // window_seconds)}"
                val = await self._redis.get(redis_key)
                return int(val) if val else 0
            except Exception:
                pass
        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            q = self._local_windows[f"vel:{key}"]
            while q and q[0] < cutoff:
                q.popleft()
            return len(q)

    async def record_velocity_event(self, key: str, window_seconds: int = 300) -> int:
        if self._redis is not None:
            try:
                redis_key = f"nexora:vel:{key}:{int(time.time() // window_seconds)}"
                count = await self._redis.incr(redis_key)
                if count == 1:
                    await self._redis.expire(redis_key, window_seconds + 10)
                return int(count)
            except Exception:
                pass
        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            q = self._local_windows[f"vel:{key}"]
            while q and q[0] < cutoff:
                q.popleft()
            q.append(now)
            return len(q)

    async def issue_ws_ticket(self, *, user_id: str, session_id: str, ttl_seconds: int = 30) -> str:
        """Issue a short-lived, single-use opaque ticket for WebSocket authentication."""
        ticket = secrets.token_urlsafe(32)
        payload = json.dumps({"user_id": user_id, "session_id": session_id})
        if self._redis is not None:
            try:
                await self._redis.setex(f"nexora:wsticket:{ticket}", ttl_seconds, payload)
                return ticket
            except Exception:
                pass
        now = time.monotonic()
        async with self._lock:
            expired = [k for k, (exp, _) in self._local_ws_tickets.items() if exp <= now]
            for k in expired:
                del self._local_ws_tickets[k]
            self._local_ws_tickets[ticket] = (now + ttl_seconds, {"user_id": user_id, "session_id": session_id})
        return ticket

    async def consume_ws_ticket(self, ticket: str) -> dict[str, str] | None:
        """Atomically validate and consume a single-use WebSocket ticket."""
        clean = (ticket or "").strip()
        if not clean:
            return None
        if self._redis is not None:
            try:
                raw = await self._redis.getdel(f"nexora:wsticket:{clean}")
                if raw:
                    return json.loads(raw)
                return None
            except Exception:
                pass
        now = time.monotonic()
        async with self._lock:
            entry = self._local_ws_tickets.pop(clean, None)
        if entry is None:
            return None
        exp, data = entry
        if exp <= now:
            return None
        return data


rate_limiter = RateLimiter()
