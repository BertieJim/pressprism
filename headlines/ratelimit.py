"""Per-client-IP rate limiting for the public /api/ surface.

Purely defensive against bulk pulls: the defaults sit far above what the UI
generates (map init fires ~4 fetches, trends compare one per scope, 90s
polling), so a human browsing never trips them — a sustained programmatic
scrape does. In-memory only, which matches the deployment (single uvicorn
worker); an exact sliding-window log per client, thread-safe.

Memory stays bounded two ways: only ALLOWED requests are recorded, so one
client's log can never exceed the hour limit however hard it hammers, and a
periodic sweep drops clients idle past the hour window (with a hard cap on
tracked clients as a fail-open backstop against key-rotation floods —
availability beats perfect limiting).
"""

import ipaddress
import json
import math
import os
import threading
import time
from collections import deque

DEFAULT_PER_MIN = 150
DEFAULT_PER_HOUR = 2500
MINUTE = 60.0
HOUR = 3600.0
SWEEP_EVERY = 60.0        # how often (at most) the idle-client sweep runs
MAX_TRACKED = 20_000      # hard cap on tracked clients; excess = fail open

# Never throttled: the relay's bearer-token-authed ingest surface, and
# Stripe's webhook (HMAC-signature authed; 429s would only churn Stripe's
# multi-day retry queue).
EXEMPT = ("/api/ingest", "/api/stripe/webhook")


def _env_flag(name: str) -> bool:
    return str(os.environ.get(name, "")).strip().lower() in ("1", "true", "yes", "on")


def client_key(peer_host: str | None, xff: str | None) -> str:
    """Rate-limit bucket for a request. X-Forwarded-For is client-forgeable,
    so its first (originating-client) entry is trusted only when the direct
    peer is our own loopback/private nginx gateway; a public peer is always
    its own bucket. Peerless or non-IP transports (TestClient) collapse into
    one shared bucket — there is nothing finer to key on."""
    if not peer_host:
        return "unknown"
    try:
        peer = ipaddress.ip_address(peer_host)
    except ValueError:
        return peer_host
    if (peer.is_loopback or peer.is_private) and xff:
        first = xff.split(",", 1)[0].strip()
        try:
            return str(ipaddress.ip_address(first))
        except ValueError:
            pass
    return str(peer)


class SlidingWindowLimiter:
    """Exact sliding-window log: allow(key) records the hit and returns None,
    or returns the whole-seconds wait until a slot frees (hit NOT recorded,
    so rejected floods cost no memory and can't extend their own ban)."""

    def __init__(self, per_min: int = DEFAULT_PER_MIN, per_hour: int = DEFAULT_PER_HOUR):
        self.per_min = per_min
        self.per_hour = per_hour
        self._hits: dict[str, deque] = {}   # key -> monotonic timestamps of allowed hits
        # key -> count of rejections while the key stays tracked (admin-page
        # visibility only). Rejections happen only to keys sitting at a limit,
        # so every key here is also in _hits — the sweep keeps them in step.
        self._rejected: dict[str, int] = {}
        self._lock = threading.Lock()
        self._next_sweep = 0.0

    def allow(self, key: str, now: float | None = None) -> int | None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if now >= self._next_sweep:
                self._sweep(now)
                self._next_sweep = now + SWEEP_EVERY
            dq = self._hits.get(key)
            if dq is None:
                dq = self._hits[key] = deque()
            while dq and dq[0] <= now - HOUR:
                dq.popleft()
            # Hour window: only allowed hits are stored, so len(dq) is exact
            # and can't exceed per_hour — at the cap the oldest hit is the one
            # whose expiry frees a slot.
            if len(dq) >= self.per_hour:
                self._rejected[key] = self._rejected.get(key, 0) + 1
                return max(1, math.ceil(dq[0] + HOUR - now))
            # Minute window: scan newest-first; at most per_min entries can be
            # this recent (same only-allowed-hits invariant), so this is O(limit).
            cutoff = now - MINUTE
            in_minute, oldest_in_minute = 0, now
            for ts in reversed(dq):
                if ts <= cutoff:
                    break
                in_minute += 1
                oldest_in_minute = ts
            if in_minute >= self.per_min:
                self._rejected[key] = self._rejected.get(key, 0) + 1
                return max(1, math.ceil(oldest_in_minute + MINUTE - now))
            dq.append(now)
            return None

    def _sweep(self, now: float):
        # Idle keys never self-prune (pruning happens on access), so drop any
        # whose newest hit has left the hour window. Caller holds the lock.
        for key in [k for k, dq in self._hits.items() if not dq or dq[-1] <= now - HOUR]:
            del self._hits[key]
        if len(self._hits) > MAX_TRACKED:
            # Rotating-key flood: keep the most recently active clients and
            # fail open for the rest rather than grow without bound.
            by_recency = sorted(self._hits, key=lambda k: self._hits[k][-1], reverse=True)
            for key in by_recency[MAX_TRACKED:]:
                del self._hits[key]
        self._rejected = {k: n for k, n in self._rejected.items() if k in self._hits}

    def snapshot(self, top: int = 20) -> dict:
        """Point-in-time view for the admin page: how many clients are being
        tracked and the busiest ones — allowed hits in the last minute/hour
        plus rejections accumulated while each client stays tracked."""
        now = time.monotonic()
        with self._lock:
            clients = []
            for key, dq in self._hits.items():
                while dq and dq[0] <= now - HOUR:
                    dq.popleft()
                if not dq:
                    continue
                cutoff = now - MINUTE
                last_min = 0
                for ts in reversed(dq):
                    if ts <= cutoff:
                        break
                    last_min += 1
                clients.append({"client": key, "last_min": last_min,
                                "last_hour": len(dq),
                                "rejected": self._rejected.get(key, 0)})
            clients.sort(key=lambda c: (-c["last_hour"], -c["rejected"]))
            return {"per_min": self.per_min, "per_hour": self.per_hour,
                    "tracked_clients": len(clients), "top": clients[:top]}


# The middleware instance serving this process, set at construction — lets the
# admin surface read live limiter state. One app per process in every
# deployment mode, so "most recently constructed" is the serving one.
CURRENT = None


def status(top: int = 20) -> dict | None:
    """Live limiter state for the admin overview; None before any middleware
    exists in this process (e.g. a bare-router test app)."""
    mw = CURRENT
    if mw is None:
        return None
    if mw.disabled:
        return {"disabled": True}
    return {"disabled": False, **mw.limiter.snapshot(top)}


class RateLimitMiddleware:
    """Pure-ASGI middleware (no BaseHTTPMiddleware buffering) limiting only
    /api/ paths, minus the exempt /api/ingest surface. Limits come from the
    environment (RATE_LIMIT_PER_MIN / RATE_LIMIT_PER_HOUR, and
    RATE_LIMIT_DISABLED=1 to switch off) at middleware-stack build time;
    constructor args override for tests."""

    def __init__(self, app, per_min: int | None = None, per_hour: int | None = None,
                 disabled: bool | None = None):
        self.app = app
        self.disabled = _env_flag("RATE_LIMIT_DISABLED") if disabled is None else disabled
        self.limiter = SlidingWindowLimiter(
            per_min if per_min is not None
            else int(os.environ.get("RATE_LIMIT_PER_MIN", DEFAULT_PER_MIN)),
            per_hour if per_hour is not None
            else int(os.environ.get("RATE_LIMIT_PER_HOUR", DEFAULT_PER_HOUR)),
        )
        global CURRENT
        CURRENT = self

    @staticmethod
    def _limited(path: str) -> bool:
        return (path.startswith("/api/")
                and not any(path == e or path.startswith(e + "/")
                            for e in EXEMPT))

    async def __call__(self, scope, receive, send):
        if (self.disabled or scope["type"] != "http"
                or not self._limited(scope.get("path", ""))):
            await self.app(scope, receive, send)
            return
        xff = None
        for name, value in scope.get("headers") or ():
            if name == b"x-forwarded-for":
                xff = value.decode("latin-1")
                break
        peer = scope.get("client")
        retry = self.limiter.allow(client_key(peer[0] if peer else None, xff))
        if retry is None:
            await self.app(scope, receive, send)
            return
        body = json.dumps(
            {"detail": f"rate limit exceeded, retry in {retry}s"}).encode()
        await send({"type": "http.response.start", "status": 429, "headers": [
            (b"content-type", b"application/json"),
            (b"retry-after", str(retry).encode()),
            (b"content-length", str(len(body)).encode()),
        ]})
        await send({"type": "http.response.body", "body": body})
