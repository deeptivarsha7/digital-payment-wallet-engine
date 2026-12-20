import asyncio
import ipaddress
import json
import secrets
import time
from collections import defaultdict, deque

from fastapi import Request
from redis.asyncio import Redis

from nexora.core.config import get_settings
from nexora.core.exceptions import RateLimitExceededError, ServiceUnavailableError
from nexora.core.metrics import RATE_LIMIT_REDIS_DEGRADED_TOTAL

_SLIDING_LIMIT_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
    return -1
end
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms + 5000)
return count + 1
"""

_SLIDING_RECORD_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local member = ARGV[3]
local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms + 10000)
return redis.call('ZCARD', key)
"""


class RateLimiter:
    """True sliding-window rate limiter using Redis sorted sets (Lua) with in-memory fallback."""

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

    async def get_health_status(self) -> str:
        """Public Redis health probe helper returning disabled | connected | degraded."""
        if self._redis is None:
            return "disabled"
        try:
            await self._redis.ping()
            return "connected"
        except Exception:
            return "degraded"

    async def check_and_increment(
        self,
        key: str,
        limit: int,
        window_seconds: int = 60,
        *,
        fail_closed: bool = False,
    ) -> int:
        """
        Atomic true sliding-window counter.
        When `fail_closed=True`, `redis_enabled=True`, `app_env=='production'`, and
        `rate_limit_fail_closed_auth=True`, Redis outages reject rather than silently
        degrading distributed auth/OTP rate protection.
        """
        settings = get_settings()
        strict_fail_closed = (
            fail_closed
            and settings.redis_enabled
            and settings.rate_limit_fail_closed_auth
            and settings.is_non_dev
        )
        if self._redis is not None:
            try:
                now_ms = int(time.time() * 1000)
                member = f"{now_ms}:{secrets.token_hex(6)}"
                result = await self._redis.eval(
                    _SLIDING_LIMIT_LUA,
                    1,
                    f"nexora:rl:z:{key}",
                    str(now_ms),
                    str(window_seconds * 1000),
                    str(limit),
                    member,
                )
                count_val = int(result)
                if count_val < 0:
                    raise RateLimitExceededError(retry_after_seconds=window_seconds)
                return count_val
            except RateLimitExceededError:
                raise
            except Exception as exc:
                RATE_LIMIT_REDIS_DEGRADED_TOTAL.labels(fail_closed=str(strict_fail_closed).lower()).inc()
                if strict_fail_closed:
                    raise ServiceUnavailableError(
                        code="RATE_LIMITER_UNAVAILABLE",
                        message="Security rate limiter unavailable; retry shortly.",
                    ) from exc
        elif strict_fail_closed:
            RATE_LIMIT_REDIS_DEGRADED_TOTAL.labels(fail_closed="true").inc()
            raise ServiceUnavailableError(
                code="RATE_LIMITER_UNAVAILABLE",
                message="Security rate limiter unavailable; retry shortly.",
            )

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
        """Inspect current sliding-window event count without incrementing."""
        if self._redis is not None:
            try:
                now_ms = int(time.time() * 1000)
                cutoff_ms = now_ms - (window_seconds * 1000)
                redis_key = f"nexora:vel:z:{key}"
                await self._redis.zremrangebyscore(redis_key, "-inf", cutoff_ms)
                return int(await self._redis.zcard(redis_key))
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
                now_ms = int(time.time() * 1000)
                member = f"{now_ms}:{secrets.token_hex(6)}"
                count = await self._redis.eval(
                    _SLIDING_RECORD_LUA,
                    1,
                    f"nexora:vel:z:{key}",
                    str(now_ms),
                    str(window_seconds * 1000),
                    member,
                )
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
        """Issue a short-lived, single-use opaque hex ticket compatible with Sec-WebSocket-Protocol."""
        ticket = secrets.token_hex(24)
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


def _is_trusted_proxy(ip_str: str, trusted_cidrs: list[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    for cidr in trusted_cidrs:
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


def get_client_ip(request: Request) -> str:
    """Resolve real client IP when behind a trusted reverse proxy (Nginx), preventing spoofed headers."""
    peer = request.client.host if request.client and request.client.host else "unknown"
    settings = get_settings()
    if peer == "unknown" or not _is_trusted_proxy(peer, settings.trusted_proxy_cidrs):
        return peer

    xff = request.headers.get("x-forwarded-for")
    if xff:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        for hop in reversed(hops):
            if not _is_trusted_proxy(hop, settings.trusted_proxy_cidrs):
                try:
                    ipaddress.ip_address(hop)
                    return hop
                except ValueError:
                    break
        if hops:
            try:
                ipaddress.ip_address(hops[0])
                return hops[0]
            except ValueError:
                pass

    x_real = request.headers.get("x-real-ip")
    if x_real:
        try:
            ipaddress.ip_address(x_real.strip())
            return x_real.strip()
        except ValueError:
            pass
    return peer


rate_limiter = RateLimiter()
