"""Rate limiting, client IP, body size, the signed admin session cookie and safe redirects."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
import threading
import time
from collections import deque

from fastapi import HTTPException, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

COOKIE = "fb_admin"
SESSION_SECONDS = 14 * 24 * 3600
MAX_BODY = 64 * 1024
BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# A local path only: one leading slash, then URL-safe characters (no scheme, no host).
_NEXT_RE = re.compile(r"^/(?![/\\])[A-Za-z0-9/._~?=&%+-]{0,199}$")
# Cloudflare's edge ranges (cloudflare.com/ips-v4 and /ips-v6). Only a request that reached the
# app from one of these may name the visitor in CF-Connecting-IP.
CLOUDFLARE_NETS = tuple(ipaddress.ip_network(net) for net in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18",
    "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22",
    "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13",
    "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32",
    "2a06:98c0::/29", "2c0f:f248::/32"))


def _parse_ip(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        addr = ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        return addr.ipv4_mapped
    return addr


def client_ip(request: Request) -> str:
    """The visitor's address, as far as it can be trusted.

    uvicorn (--proxy-headers, FORWARDED_ALLOW_IPS) has already replaced the peer with the address
    a trusted proxy saw. When that peer is a Cloudflare edge, CF-Connecting-IP names the visitor.
    X-Real-IP and X-Forwarded-For are never read here: anyone can send them.
    """
    if request.client is None:
        return "unknown"
    peer = request.client.host
    addr = _parse_ip(peer)
    if addr is not None and any(addr in net for net in CLOUDFLARE_NETS):
        visitor = _parse_ip(request.headers.get("cf-connecting-ip"))
        if visitor is not None:
            return str(visitor)
    return peer


class RateLimiter:
    """Sliding-window counter per key. Generous: a whole room can share one NAT address."""

    SWEEP_AT = 10_000

    def __init__(self, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        stamp = time.monotonic()
        with self._lock:
            if len(self._hits) >= self.SWEEP_AT:
                self._sweep(stamp)
            hits = self._hits.setdefault(key, deque())
            while hits and stamp - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(stamp)
            return True

    def blocked(self, key: str) -> bool:
        """True while `key` has used up its window. Records nothing."""
        stamp = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return False
            return sum(1 for hit in hits if stamp - hit <= self.window) >= self.limit

    def _sweep(self, stamp: float) -> None:
        idle = [key for key, hits in self._hits.items() if not hits or stamp - hits[-1] > self.window]
        for key in idle:
            del self._hits[key]

    def forget_idle(self) -> None:
        """Drop every key with no hit inside the window, so an address leaves memory soon after
        its last request instead of waiting for the table to fill."""
        stamp = time.monotonic()
        with self._lock:
            self._sweep(stamp)

    def tracked(self) -> int:
        """How many keys are held in memory right now."""
        with self._lock:
            return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def guard_lookup(request: Request) -> str:
    """The caller's address for a public lookup by code; 429 while it is guessing codes."""
    ip = client_ip(request)
    if request.app.state.miss_limiter.blocked(ip):
        raise HTTPException(status_code=429, detail="rate_limited")
    return ip


def record_miss(request: Request, ip: str) -> None:
    """Count a lookup of an unknown code. Hits never count, so a room polling a real code is
    never slowed."""
    request.app.state.miss_limiter.allow(ip)


class BodyLimit:
    """Pure ASGI middleware: 413 for a POST/PUT/PATCH/DELETE body over `limit` bytes.

    A declared Content-Length is refused before anything is read. A body without one (chunked)
    is buffered up to the limit, then replayed to the app.
    """

    def __init__(self, app: ASGIApp, limit: int = MAX_BODY) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in BODY_METHODS:
            await self.app(scope, receive, send)
            return
        lengths = [v for k, v in scope["headers"] if k == b"content-length"]
        if len(lengths) == 1 and lengths[0].strip().isdigit():
            if int(lengths[0]) > self.limit:
                await self._refuse(send)
                return
            # The server never hands over more than the declared length.
            await self.app(scope, receive, send)
            return
        buffered: deque[Message] = deque()
        size = 0
        while True:
            message = await receive()
            buffered.append(message)
            if message["type"] != "http.request":
                break
            size += len(message.get("body", b""))
            if size > self.limit:
                await self._refuse(send)
                return
            if not message.get("more_body", False):
                break

        async def replay() -> Message:
            return buffered.popleft() if buffered else await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def _refuse(send: Send) -> None:
        body = b'{"detail":"too_large"}'
        await send({"type": "http.response.start", "status": 413, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"), (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})


def _sign(secret: str, payload: str) -> str:
    mac = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def session_key(secret: str, password: str) -> str:
    """The cookie signing key, from SESSION_SECRET and ADMIN_PASSWORD together: changing the
    password ends every session."""
    return hmac.new(secret.encode(), b"admin-session\x00" + password.encode(),
                    hashlib.sha256).hexdigest()


def make_session(secret: str) -> str:
    expires = int(time.time()) + SESSION_SECONDS
    payload = f"admin.{expires}.{secrets.token_hex(8)}"
    return f"{payload}.{_sign(secret, payload)}"


def valid_session(secret: str, value: str | None) -> bool:
    if not value or value.count(".") != 3:
        return False
    payload, mac = value.rsplit(".", 1)
    if not hmac.compare_digest(_sign(secret, payload), mac):
        return False
    try:
        return int(payload.split(".")[1]) > time.time()
    except ValueError:
        return False


def password_ok(expected: str, given: str) -> bool:
    if not expected:
        return False
    return hmac.compare_digest(expected.encode(), given.encode())


def safe_next(value: str | None, default: str = "/admin") -> str:
    """Where to go after logging in: a local path, never another site."""
    if value and _NEXT_RE.match(value):
        return value
    return default


def is_admin(request: Request) -> bool:
    settings = request.app.state.settings
    key = session_key(settings.session_secret, settings.admin_password)
    return valid_session(key, request.cookies.get(COOKIE))


def same_origin(request: Request) -> bool:
    """A write from this site: Origin names this host, or, without Origin, the browser says
    Sec-Fetch-Site: same-origin."""
    origin = request.headers.get("origin")
    if origin:
        return origin.split("://", 1)[-1] == request.headers.get("host", "")
    return request.headers.get("sec-fetch-site") == "same-origin"


def require_same_origin(request: Request) -> None:
    """403 for a write that did not come from a page on this site."""
    if not same_origin(request):
        logger.warning("cross-site %s %s refused: origin %r host %r", request.method,
                       request.url.path, request.headers.get("origin"), request.headers.get("host"))
        raise HTTPException(status_code=403, detail="cross_site")


def require_admin(request: Request) -> None:
    """FastAPI dependency: 401 without a valid session, 403 for a cross-site write."""
    if not is_admin(request):
        raise HTTPException(status_code=401, detail="unauthorized")
    if request.method not in ("GET", "HEAD"):
        require_same_origin(request)
