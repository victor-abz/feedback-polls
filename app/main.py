"""Application factory, page routes, security headers and error pages.

The login and not-found pages live here on purpose: Tailwind scans this file for classes.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import io
import logging
import re
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import quote

import segno
from fastapi import FastAPI, Form, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint

from . import db, store
from .api_admin import router as admin_router
from .api_live import router as live_router
from .api_public import StateCache
from .api_public import router as public_router
from .config import Settings, load_settings
from .exports import router as export_router
from .presence import Presence
from .security import (
    COOKIE,
    MAX_BODY,
    SESSION_SECONDS,
    BodyLimit,
    RateLimiter,
    client_ip,
    guard_lookup,
    is_admin,
    make_session,
    password_ok,
    record_miss,
    require_same_origin,
    safe_next,
    session_key,
)

logger = logging.getLogger(__name__)

# Rate limiters on app.state, and how often idle addresses are dropped from them.
LIMITERS = ("write_limiter", "login_limiter", "device_limiter", "miss_limiter")
SWEEP_SECONDS = 60

CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
       "base-uri 'none'")
# Organiser pages and the JSON API stay out of search results.
NOINDEX_PREFIXES = ("/admin", "/api/", "/present/")
API_PREFIXES = ("/api/", "/admin/api/")
ROBOTS = "User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /present/\n"
VERIFY_FILE_RE = re.compile(r"^google[0-9a-z]{6,64}\.html$")
VERIFY_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{10,128}$")
CHARSET_RE = re.compile(r"<meta\s+charset=[\"']?utf-8[\"']?\s*/?>", re.IGNORECASE)
HEAD_RE = re.compile(r"<head(\s[^>]*)?>", re.IGNORECASE)
ERROR_CODE_RE = re.compile(r"^[a-z][a-z_]{1,40}$")
# HTTPS only, for a year; subdomains are left alone.
HSTS = "max-age=31536000"
STATUS_CODES = {400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
                405: "method_not_allowed", 409: "conflict", 413: "too_large", 422: "invalid",
                429: "rate_limited"}

# Who runs the site, on every public page.
FOOTER = """<footer class="site-foot"><p>Feedback is an independent tool run by Victor Abizeyimana.
Answers are anonymous and no personal details are collected.
· <a href="/privacy">Privacy</a></p></footer>"""

HEAD = """<!doctype html><html lang="en" data-theme="feedback"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="theme-color" content="#f6f6f7">
<meta name="robots" content="noindex,nofollow"><title>{title} · Feedback</title>
<link rel="stylesheet" href="/static/app.css">
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml"></head><body class="login bg-base-200">
<main class="login-main"><div class="card card-border bg-base-100 w-full max-w-sm">"""

LOGIN_PAGE = HEAD.replace("{title}", "Organiser login") + """
<p class="text-sm text-muted">Feedback admin</p><h1>Organiser login</h1>
<p class="login-note">For the person running a presentation. People answering never need a password.</p>
<form method="post" action="/admin/login" class="mt-6"><input type="hidden" name="next" value="{next}">
<label for="pw" class="field-label">Password</label>
<input id="pw" name="password" type="password" class="input w-full" autocomplete="current-password" required autofocus{invalid}>
<div id="pw-error" class="login-error alert alert-error alert-soft mt-3 empty:hidden" role="alert" aria-live="assertive">{error}</div>
<button class="btn btn-primary btn-block mt-6" type="submit">Log in</button></form></div>
""" + FOOTER + """</main></body></html>"""

NOT_FOUND_PAGE = HEAD.replace("{title}", "Page not found") + """
<h1>Page not found</h1>
<p class="login-note">Nothing lives at this address. To answer a presentation, scan the QR code on the screen or type the address shown under it.</p>
<a class="btn btn-primary btn-block mt-6" href="/">Back to start</a></div>
""" + FOOTER + """</main></body></html>"""


def _login_page(next_url: str = "", error: str = "") -> str:
    invalid = ' aria-invalid="true" aria-describedby="pw-error"' if error else ""
    return LOGIN_PAGE.format(next=html.escape(safe_next(next_url, "")), error=html.escape(error),
                             invalid=invalid)


def _page(static: Path, name: str) -> Response:
    path = static / name
    if not path.is_file():
        logger.error("page %s is missing from %s", name, static)
        return PlainTextResponse("This page is not available right now.", status_code=503)
    return FileResponse(path, media_type="text/html", headers={"Cache-Control": "no-cache"})


def _home(static: Path, token: str) -> Response:
    """The landing page, with the Search Console meta tag when a token is configured."""
    path = static / "home.html"
    if not token or not path.is_file():
        return _page(static, "home.html")
    body = path.read_text(encoding="utf-8")
    tag = f'<meta name="google-site-verification" content="{html.escape(token)}">'
    anchor = CHARSET_RE.search(body) or HEAD_RE.search(body)
    if anchor is None:
        body = tag + "\n" + body
    else:
        body = f"{body[:anchor.end()]}\n  {tag}{body[anchor.end():]}"
    return HTMLResponse(body, headers={"Cache-Control": "no-cache"})


def _verification(value: str) -> tuple[str, str]:
    """Split GOOGLE_SITE_VERIFICATION into (file name, meta token); at most one is set."""
    if not value:
        return "", ""
    if VERIFY_FILE_RE.match(value):
        return value, ""
    if VERIFY_TOKEN_RE.match(value):
        return "", value
    logger.warning("GOOGLE_SITE_VERIFICATION ignored: not a googleXXXX.html name or a meta token")
    return "", ""


def _qr(url: str, kind: str) -> Response:
    code = segno.make(url, error="m")
    buf = io.BytesIO()
    headers = {"Cache-Control": "public, max-age=3600"}
    if kind == "png":
        code.save(buf, kind="png", scale=16, border=4, dark="#111111")
        return Response(buf.getvalue(), media_type="image/png", headers=headers)
    code.save(buf, kind="svg", scale=10, border=4, dark="#111111", xmldecl=False)
    return Response(buf.getvalue(), media_type="image/svg+xml", headers=headers)


def _exists(code: str) -> bool:
    with db.reading() as conn:
        return store.by_code(conn, code) is not None


def _known(request: Request, code: str) -> bool:
    """A public lookup by code: 429 while this address is guessing codes; a miss counts."""
    ip = guard_lookup(request)
    if _exists(code):
        return True
    record_miss(request, ip)
    return False


def _install_errors(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        if exc.status_code == 404 and not request.url.path.startswith(API_PREFIXES):
            return HTMLResponse(NOT_FOUND_PAGE, status_code=404,
                                headers={"Cache-Control": "no-cache"})
        detail = exc.detail if isinstance(exc.detail, str) and ERROR_CODE_RE.match(exc.detail) \
            else STATUS_CODES.get(exc.status_code, "error")
        return JSONResponse({"detail": detail}, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> Response:
        return JSONResponse({"detail": "invalid"}, status_code=422)

    @app.middleware("http")
    async def headers(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        path = request.url.path
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", CSP)
        if request.app.state.settings.public_url.startswith("https://"):
            response.headers.setdefault("Strict-Transport-Security", HSTS)
        if path.startswith(API_PREFIXES):
            response.headers.setdefault("Cache-Control", "no-store")
        elif path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        if response.headers.get("content-type", "").startswith("text/html"):
            # no-transform: a CDN may not rewrite the page. Without it Cloudflare's Web Analytics
            # injects a third-party beacon, and the privacy page promises no tracking.
            cache = response.headers.get("Cache-Control", "no-cache")
            if "no-transform" not in cache:
                response.headers["Cache-Control"] = f"{cache}, no-transform"
        if path.startswith(NOINDEX_PREFIXES):
            response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
        return response


def sweep_limiters(app: FastAPI) -> None:
    """Forget every address idle past its limiter's window. The longest window is an hour, so
    an address leaves memory about an hour after its last request, as the privacy page says."""
    for name in LIMITERS:
        getattr(app.state, name).forget_idle()


async def _sweep_forever(app: FastAPI) -> None:
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            sweep_limiters(app)
        except Exception:  # keep sweeping; one bad pass must not end the task
            logger.exception("rate limiter sweep failed")


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(_sweep_forever(app))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    db.init(settings.db_path, settings.data_dir / "uploads")
    static = settings.static_dir
    app = FastAPI(title="Feedback", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=_lifespan)
    app.state.settings = settings
    app.state.write_limiter = RateLimiter(settings.write_limit_per_minute, 60)
    app.state.login_limiter = RateLimiter(settings.login_limit_per_5min, 300)
    app.state.device_limiter = RateLimiter(settings.new_devices_per_ip_per_slide, 3600)
    # Unknown codes looked up per address per minute; past it, every lookup by code is refused.
    app.state.miss_limiter = RateLimiter(60, 60)
    app.state.presence = Presence(settings.presence_seconds)
    app.state.state_cache = StateCache()
    # Added before the headers middleware, so it sits inside it and a 413 gets those headers too.
    app.add_middleware(BodyLimit, limit=MAX_BODY)
    _install_errors(app)
    for router in (public_router, admin_router, live_router, export_router):
        app.include_router(router)
    app.mount("/static", StaticFiles(directory=static), name="static")
    verify_file, verify_token = _verification(settings.site_verification)

    @app.get("/healthz", response_class=PlainTextResponse)
    def healthz() -> str:
        with db.reading() as conn:
            conn.execute("SELECT 1").fetchone()
        return "ok"

    @app.get("/")
    def home() -> Response:
        return _home(static, verify_token)

    @app.get("/robots.txt", response_class=PlainTextResponse)
    def robots() -> str:
        return ROBOTS

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        # browsers ask for /favicon.ico on their own; answer with the SVG mark
        return FileResponse(static / "favicon.svg", media_type="image/svg+xml")

    @app.get("/privacy")
    def privacy() -> Response:
        return _page(static, "privacy.html")

    if verify_file:
        @app.get(f"/{verify_file}", response_class=HTMLResponse)
        def site_verification() -> str:
            return f"google-site-verification: {verify_file}"

    @app.get("/admin/login", response_class=HTMLResponse)
    def login_form(next_url: str = Query("", alias="next")) -> str:
        return _login_page(next_url)

    @app.post("/admin/login")
    def login(request: Request, password: str = Form(""),
              next_url: str = Form("", alias="next")) -> Response:
        if not app.state.login_limiter.allow(client_ip(request)):
            return HTMLResponse(_login_page(next_url, "Too many attempts. Wait five minutes, "
                                                      "then try again."), status_code=429)
        if not password_ok(settings.admin_password, password):
            # No address in the log: the privacy page says IPs never reach disk.
            logger.warning("failed admin login")
            return HTMLResponse(_login_page(next_url, "Wrong password."), status_code=401)
        response = RedirectResponse(safe_next(next_url), status_code=303)
        key = session_key(settings.session_secret, settings.admin_password)
        response.set_cookie(COOKIE, make_session(key), max_age=SESSION_SECONDS,
                            httponly=True, samesite="lax",
                            secure=settings.public_url.startswith("https://"), path="/")
        return response

    @app.post("/admin/logout")
    def logout(request: Request) -> Response:
        # POST only, from a page on this site: a link elsewhere cannot log the organiser out.
        require_same_origin(request)
        response = RedirectResponse("/admin/login", status_code=303)
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.get("/admin")
    def admin(request: Request) -> Response:
        if not is_admin(request):
            return RedirectResponse("/admin/login", status_code=303)
        return _page(static, "admin.html")

    @app.get("/present/{code}")
    def present(code: str, request: Request) -> Response:
        if not is_admin(request):
            target = quote(f"/present/{code}", safe="/")
            return RedirectResponse(f"/admin/login?next={target}", status_code=303)
        if not _exists(code):
            raise StarletteHTTPException(404)
        return _page(static, "present.html")

    @app.get("/qr/{code}.svg")
    def qr_svg(code: str, request: Request) -> Response:
        if not _known(request, code):
            raise StarletteHTTPException(404)
        return _qr(settings.join_url(code), "svg")

    @app.get("/qr/{code}.png")
    def qr_png(code: str, request: Request) -> Response:
        if not _known(request, code):
            raise StarletteHTTPException(404)
        return _qr(settings.join_url(code), "png")

    # Last: a 6-digit code opens the answer page; anything else is a 404.
    @app.get("/{code}")
    def vote(code: str, request: Request) -> Response:
        if not store.CODE_RE.match(code):
            raise StarletteHTTPException(404)
        if not _known(request, code):
            return RedirectResponse(f"/?missing={code}", status_code=303)
        return _page(static, "vote.html")

    return app


def factory() -> FastAPI:
    """Entry point for `uvicorn app.main:factory --factory`."""
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()
