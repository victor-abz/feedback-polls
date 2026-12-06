"""Create a presentation and its slides from a JSON file, through the admin API.

Usage:
    FB_BASE=https://host FB_ADMIN_PASSWORD=... python scripts/load_presentation.py plan/set.json

The JSON holds {"title", "languages", "slides": [...]}; each slide is the body the admin API
takes (type, text, help, options, settings). Keys starting with "_" are notes and are skipped.
Standard library only, so it runs anywhere Python 3.10+ does.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Keep the login's 303 as the answer, so a wrong password and a good one are told apart."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# Cloudflare's Browser Integrity Check answers Python's default user agent with 403 (error 1010).
USER_AGENT = "feedback-polls-loader/1.0"


def strip_notes(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: strip_notes(v) for k, v in value.items() if not k.startswith("_")}
    if isinstance(value, list):
        return [strip_notes(v) for v in value]
    return value


class Admin:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar()), NoRedirect())

    def login(self, password: str) -> None:
        body = urllib.parse.urlencode({"password": password, "next": "/admin"}).encode()
        req = urllib.request.Request(f"{self.base}/admin/login", data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded", "Origin": self.base,
            "User-Agent": USER_AGENT})
        try:
            self.opener.open(req)
        except urllib.error.HTTPError as exc:
            if exc.code != 303:
                raise SystemExit(f"login failed: HTTP {exc.code}") from None

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(f"{self.base}/admin/api{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json",
                                              "Origin": self.base, "User-Agent": USER_AGENT})
        try:
            with self.opener.open(req) as res:
                text = res.read().decode()
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"{method} {path}: HTTP {exc.code} {exc.read().decode()[:300]}") from None
        return json.loads(text) if text else None


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    base = os.environ.get("FB_BASE", "").strip()
    password = os.environ.get("FB_ADMIN_PASSWORD", "")
    if not base or not password:
        raise SystemExit("set FB_BASE and FB_ADMIN_PASSWORD")
    spec = strip_notes(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    slides = spec.pop("slides", [])
    if not slides:
        raise SystemExit("the file has no slides")

    admin = Admin(base)
    admin.login(password)
    pres = admin.call("POST", "/presentations", {"title": spec.get("title"),
                                                 "languages": spec.get("languages", "en,rw")})
    for number, slide in enumerate(slides, 1):
        admin.call("POST", f"/presentations/{pres['id']}/slides", slide)
        print(f"  slide {number}/{len(slides)}: {slide['type']}")
    made = admin.call("GET", f"/presentations/{pres['id']}")
    stored = [(s["type"], s["text"]["en"]) for s in made["slides"]]
    wanted = [(s["type"], s["text"].get("en", "")) for s in slides]
    if stored != wanted:
        raise SystemExit(f"presentation {pres['id']} does not match the file; check it in the admin")
    print(f"created presentation {pres['id']} \"{made['title']}\" with {len(stored)} slides")
    print(f"code {made['code']}  join {made['join_url']}")


if __name__ == "__main__":
    main()
