"""Pages, redirects, 404s, robots/noindex, Search Console, login safety and the wording ban."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.main import create_app
from tests.conftest import ORIGIN, PASSWORD, create, make_settings

APP_DIR = Path(__file__).resolve().parent.parent / "app"
FOOT = "Feedback is an independent tool run by Victor Abizeyimana."
BANNED = ["training", "trainer", "workshop", "ministry", "government", "institution", "district",
          "attendance", "sign in", "sign-in"]
BANNED_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in BANNED) + r")\b",
    re.IGNORECASE)
SCANNED = {".py", ".html", ".js", ".css"}
SKIPPED = {APP_DIR / "static" / "app.css"}


def _is_html(res: object) -> bool:
    return res.headers["content-type"].startswith("text/html")  # type: ignore[attr-defined]


def test_neutral_wording() -> None:
    hits: list[str] = []
    for path in sorted(APP_DIR.rglob("*")):
        if (path.suffix not in SCANNED or path in SKIPPED or "fonts" in path.parts
                or "__pycache__" in path.parts or not path.is_file()):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for match in BANNED_RE.finditer(line):
                hits.append(f"{path.relative_to(APP_DIR.parent)}:{number}: {match.group(0)}")
    assert not hits, "banned wording:\n" + "\n".join(hits)


HEX_RE = re.compile(r"#([0-9a-fA-F]{6})\b")
BRAND_RE = re.compile(r"--color-(?:primary|accent):\s*(#[0-9a-fA-F]{6})")


def _is_blue(colour: str) -> bool:
    """True for a saturated blue: the hue of Facebook, Messenger, Microsoft or bank logins."""
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    high, low = max(r, g, b), min(r, g, b)
    if high - low < 0.25 or high != b:
        return False
    hue = (60 * ((r - g) / (high - low)) + 240) % 360
    return 190 <= hue <= 260


def test_brand_colours_are_not_blue() -> None:
    # A blue tile plus a blue button is the look-alike that got the old site flagged as
    # phishing, so the theme and the favicon keep clear of blue. Presenters may still
    # pick their own accent per presentation.
    theme = BRAND_RE.findall((APP_DIR / "styles" / "app.css").read_text(encoding="utf-8"))
    favicon = ["#" + h for h in HEX_RE.findall(
        (APP_DIR / "static" / "favicon.svg").read_text(encoding="utf-8"))]
    assert len(theme) == 4 and favicon
    assert not [c for c in theme + favicon if _is_blue(c)]
    assert _is_blue("#1a4be0") and _is_blue("#5b84ff") and not _is_blue("#b3401b")


def test_wording_pattern_catches_variants() -> None:
    for text in ("Sign In", "sign-in", "TRAINING", "the Ministry app", "Government  office"):
        assert BANNED_RE.search(text), text
    for text in ("constraint", "signing", "grimace", "sign into"):
        assert not BANNED_RE.search(text), text


def test_public_pages_are_served(admin: TestClient) -> None:
    code = create(admin)["code"]
    for path in ("/", "/privacy", f"/{code}", f"/present/{code}", "/admin"):
        res = admin.get(path, follow_redirects=False)
        assert res.status_code == 200, path
        assert _is_html(res), path
        assert res.headers["cache-control"] == "no-cache, no-transform", path


def test_html_pages_forbid_proxy_rewrites(admin: TestClient, client: TestClient) -> None:
    # Cloudflare's Web Analytics injects a third-party beacon into HTML unless the page says
    # no-transform. The privacy page promises no tracking, so every HTML page says it.
    code = create(admin)["code"]
    pages = [admin.get(path, follow_redirects=False)
             for path in ("/", "/privacy", f"/{code}", f"/present/{code}", "/admin", "/no-such-page")]
    pages += [client.get("/admin/login"),
              client.post("/admin/login", data={"password": "nope"}, follow_redirects=False)]
    for res in pages:
        assert _is_html(res), res.url
        directives = {d.strip() for d in res.headers["cache-control"].split(",")}
        assert {"no-cache", "no-transform"} <= directives, (res.url, directives)


def test_home_has_no_code_box(client: TestClient) -> None:
    # A lone code box on a bare page was auto-reported as a phishing kit; people join by link or QR.
    res = client.get("/")
    body = res.text.lower()
    assert res.status_code == 200 and _is_html(res)
    assert "<input" not in body and "<form" not in body and "<button type=\"submit\"" not in body
    assert "M21 12a8 8 0 0 1-11.6 7.1" not in res.text
    assert "enter the code" not in body and "enter a code" not in body
    assert "Scan the QR code" in res.text
    assert 'data-testid="home-error"' in res.text and 'role="status"' in res.text
    assert 'class="site-foot"' in res.text and FOOT in res.text and 'href="/privacy"' in res.text
    assert "admin" not in body


def test_no_speech_bubble_mark_anywhere() -> None:
    for path in sorted((APP_DIR / "static").glob("*.*")):
        if path.suffix in {".html", ".js", ".svg"}:
            assert "M21 12a8 8 0 0 1-11.6 7.1" not in path.read_text(encoding="utf-8"), path.name


def test_participant_pages_never_mention_passwords(admin: TestClient, phone: TestClient) -> None:
    # Phishing classifiers read page text; "password" or "payment" on a page people reach by QR
    # is a trigger even in a reassurance. Only the admin login may talk about a password.
    code = create(admin)["code"]
    for path in ("/", "/privacy", f"/{code}", "/nothing/here"):
        body = phone.get(path).text.lower()
        for word in ("password", "payment", "ijambobanga"):
            assert word not in body, (path, word)


def test_not_found_page_does_not_ask_for_a_code(client: TestClient) -> None:
    body = client.get("/nothing/here").text.lower()
    assert "<input" not in body and "enter a code" not in body and "enter the code" not in body


def test_unknown_code_redirects_home(client: TestClient) -> None:
    res = client.get("/123456", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "/?missing=123456"


def test_presenter_and_admin_need_login(admin: TestClient, phone: TestClient) -> None:
    code = create(admin)["code"]
    res = phone.get(f"/present/{code}", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == f"/admin/login?next=/present/{code}"
    res = phone.get("/admin", follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/admin/login"
    assert admin.get("/present/999999").status_code == 404
    assert admin.get("/present/abc").status_code == 404


@pytest.mark.parametrize("path", ["/old-event", "/e/123456", "/qr.png", "/qr/event.svg", "/qr/event.png",
                                  "/admin/photo/1.jpg", "/12345", "/1234567", "/nothing/here"])
def test_old_and_unknown_routes_are_html_404(client: TestClient, path: str) -> None:
    res = client.get(path, follow_redirects=False)
    assert res.status_code == 404
    assert _is_html(res)
    assert 'href="/"' in res.text and FOOT in res.text


@pytest.mark.parametrize("path", ["/api/events/old", "/api/p/123456", "/api/nothing",
                                  "/admin/api/nothing"])
def test_api_404_is_json(admin: TestClient, path: str) -> None:
    res = admin.get(path)
    assert res.status_code == 404
    assert res.json() == {"detail": "not_found"}
    assert res.headers["cache-control"] == "no-store"


def test_qr_codes(client: TestClient, admin: TestClient) -> None:
    code = create(admin)["code"]
    svg = client.get(f"/qr/{code}.svg")
    assert svg.status_code == 200 and svg.headers["content-type"] == "image/svg+xml"
    assert svg.text.startswith("<svg")
    png = client.get(f"/qr/{code}.png")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    assert client.get("/qr/999999.svg").status_code == 404


def test_favicon_is_served_and_linked(client: TestClient) -> None:
    res = client.get("/favicon.ico")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("image/svg+xml")
    assert client.get("/static/favicon.svg").status_code == 200
    for path in ("/", "/privacy", "/admin/login"):
        assert 'rel="icon" href="/static/favicon.svg"' in client.get(path).text, path


def test_robots_keeps_organiser_pages_out(client: TestClient) -> None:
    res = client.get("/robots.txt")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/plain")
    lines = res.text.splitlines()
    assert lines[0] == "User-agent: *"
    for rule in ("Disallow: /admin", "Disallow: /api/", "Disallow: /present/"):
        assert rule in lines


@pytest.mark.parametrize("path", ["/admin/login", "/admin", "/api/p/123456", "/present/123456",
                                  "/admin/api/meta"])
def test_organiser_pages_and_api_are_noindex(client: TestClient, path: str) -> None:
    res = client.get(path, follow_redirects=False)
    assert res.headers["x-robots-tag"] == "noindex, nofollow"


def test_participant_pages_stay_indexable(admin: TestClient) -> None:
    code = create(admin)["code"]
    for path in ("/", "/privacy", f"/{code}"):
        assert "x-robots-tag" not in admin.get(path).headers


def test_security_headers(client: TestClient) -> None:
    res = client.get("/")
    csp = res.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["referrer-policy"] == "same-origin"
    assert client.get("/static/probe.css").headers["cache-control"] == "no-cache"


def test_healthz(client: TestClient) -> None:
    res = client.get("/healthz")
    assert res.status_code == 200 and res.text == "ok"


def test_login_page_and_footer(client: TestClient) -> None:
    res = client.get("/admin/login")
    assert res.status_code == 200 and _is_html(res)
    assert '<meta name="robots" content="noindex,nofollow">' in res.text
    assert '<form method="post" action="/admin/login"' in res.text
    assert 'class="site-foot"' in res.text and FOOT in res.text and 'href="/privacy"' in res.text
    assert "form-action 'self'" in res.headers["content-security-policy"]


def test_wrong_password(client: TestClient) -> None:
    res = client.post("/admin/login", data={"password": "nope"}, follow_redirects=False)
    assert res.status_code == 401
    assert "Wrong password." in res.text and 'aria-invalid="true"' in res.text
    assert "fb_admin" not in res.headers.get("set-cookie", "")


def test_failed_login_log_has_no_address(client: TestClient,
                                         caplog: pytest.LogCaptureFixture) -> None:
    # The privacy page promises that IP addresses never reach disk, and logs do.
    with caplog.at_level(logging.WARNING, logger="app.main"):
        client.post("/admin/login", data={"password": "nope"}, follow_redirects=False)
    assert "failed admin login" in caplog.text
    assert "testclient" not in caplog.text


def test_login_rate_limit(client: TestClient) -> None:
    for _ in range(10):
        client.post("/admin/login", data={"password": "nope"})
    res = client.post("/admin/login", data={"password": PASSWORD}, follow_redirects=False)
    assert res.status_code == 429 and "Too many attempts" in res.text


@pytest.mark.parametrize(("given", "expected"), [
    ("/present/123456", "/present/123456"),
    ("/admin", "/admin"),
    ("", "/admin"),
    ("//evil.example", "/admin"),
    ("/\\evil.example", "/admin"),
    ("https://evil.example", "/admin"),
    ("evil", "/admin"),
    ("/x\r\nSet-Cookie: a=b", "/admin"),
    ("javascript:alert(1)", "/admin"),
])
def test_login_next_is_local_only(client: TestClient, given: str, expected: str) -> None:
    res = client.post("/admin/login", data={"password": PASSWORD, "next": given},
                      follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == expected


def test_login_form_keeps_safe_next_only(client: TestClient) -> None:
    assert 'name="next" value="/present/123456"' in client.get(
        "/admin/login", params={"next": "/present/123456"}).text
    assert 'name="next" value=""' in client.get(
        "/admin/login", params={"next": "//evil.example"}).text
    res = client.get("/admin/login", params={"next": '/"><script>'})
    assert "<script>" not in res.text


def test_logout(admin: TestClient) -> None:
    # A link (GET) or another site's form can no longer end the session.
    assert admin.get("/admin/logout", follow_redirects=False).status_code == 405
    for headers in ({"origin": "https://elsewhere.example"}, {"origin": ""}):
        res = admin.post("/admin/logout", headers=headers, follow_redirects=False)
        assert res.status_code == 403 and res.json() == {"detail": "cross_site"}
    del admin.headers["origin"]
    res = admin.post("/admin/logout", follow_redirects=False)
    assert res.status_code == 403 and res.json() == {"detail": "cross_site"}
    assert admin.get("/admin", follow_redirects=False).status_code == 200
    res = admin.post("/admin/logout", headers={"origin": ORIGIN}, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/admin/login"
    assert admin.get("/admin", follow_redirects=False).status_code == 303


def test_logout_form_posts_same_origin(admin: TestClient) -> None:
    res = admin.get("/admin")
    assert '<form method="post" action="/admin/logout"><button class="btn btn-ghost btn-sm" ' \
           'type="submit">Log out</button></form>' in res.text
    assert 'href="/admin/logout"' not in res.text
    assert "form-action 'self'" in res.headers["content-security-policy"]
    del admin.headers["origin"]
    res = admin.post("/admin/logout", headers={"sec-fetch-site": "same-origin"},
                     follow_redirects=False)
    assert res.status_code == 303


def test_login_is_a_plain_form_post(client: TestClient) -> None:
    assert "origin" not in client.headers
    res = client.post("/admin/login", data={"password": PASSWORD}, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/admin"


def test_password_change_ends_every_session(tmp_path: Path) -> None:
    with TestClient(create_app(make_settings(tmp_path))) as client:
        client.post("/admin/login", data={"password": PASSWORD}, follow_redirects=False)
        cookie = client.cookies.get("fb_admin")
    assert cookie
    same = make_settings(tmp_path)
    changed = make_settings(tmp_path, admin_password="another-password-for-pytest")
    for settings, status in ((same, 200), (changed, 401)):
        with TestClient(create_app(settings)) as client:
            client.cookies.set("fb_admin", cookie)
            assert client.get("/admin/api/presentations").status_code == status


def test_hsts_only_behind_https(tmp_path: Path, client: TestClient) -> None:
    assert "strict-transport-security" not in client.get("/").headers
    settings = make_settings(tmp_path, public_url="https://feedback.example")
    with TestClient(create_app(settings)) as secure:
        for path in ("/", "/healthz", "/api/p/123456", "/no-such-page"):
            res = secure.get(path, follow_redirects=False)
            assert res.headers["strict-transport-security"] == "max-age=31536000", path


def test_settings_repr_hides_secrets(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, admin_password="hunter2-but-much-longer",
                             session_secret="very-secret-session-key-0123456789")
    text = repr(settings)
    assert "hunter2" not in text and "very-secret-session-key" not in text
    assert "admin_password" not in text and "session_secret" not in text
    assert "public_url" in text


@pytest.mark.parametrize(("password", "warned"), [("x" * 15, True), ("x" * 16, False),
                                                   ("x" * 27, False)])
def test_short_password_warns(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
                              tmp_path: Path, password: str, warned: bool) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", password)
    monkeypatch.setenv("SESSION_SECRET", "s" * 48)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = load_settings()
    assert settings.admin_password == password
    assert ("shorter than 16 characters" in caplog.text) is warned
    assert password not in caplog.text


def test_no_verification_by_default(client: TestClient) -> None:
    assert "google-site-verification" not in client.get("/").text
    assert client.get("/google1234abcd5678.html").status_code == 404


def test_verification_file(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, site_verification="google1234abcd5678.html")
    with TestClient(create_app(settings)) as client:
        res = client.get("/google1234abcd5678.html")
        assert res.status_code == 200
        assert res.text == "google-site-verification: google1234abcd5678.html"
        assert "google-site-verification" not in client.get("/").text
        assert client.get("/google0000000000.html").status_code == 404


def test_verification_meta_tag(tmp_path: Path) -> None:
    token = "AbC-123_xyzTokenFromSearchConsole"
    settings = make_settings(tmp_path, site_verification=token)
    with TestClient(create_app(settings)) as client:
        res = client.get("/")
        assert res.status_code == 200 and _is_html(res)
        tag = f'<meta name="google-site-verification" content="{token}">'
        assert res.text.count(tag) == 1
        head = res.text.lower().split("</head>")[0]
        assert tag.lower() in head
        assert res.headers["cache-control"] == "no-cache, no-transform"
        assert "google-site-verification" not in client.get("/privacy").text


def test_invalid_verification_value_serves_nothing(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, site_verification='"><script>alert(1)</script>')
    with TestClient(create_app(settings)) as client:
        body = client.get("/").text
        assert "google-site-verification" not in body and "<script>alert" not in body
