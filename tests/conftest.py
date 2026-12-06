"""Fixtures: a real app on a temporary SQLite database, plus small API helpers."""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import STATIC_DIR, Settings
from app.main import create_app

PASSWORD = "test-password-only-for-pytest"
ORIGIN = "http://testserver"
PAGES = ("home.html", "vote.html", "present.html", "admin.html", "privacy.html")
PLACEHOLDER = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
               "<title>placeholder</title></head><body></body></html>")


def static_copy(tmp_path: Path) -> Path:
    """The real pages, copied; a placeholder for any page the frontend has not written yet."""
    target = tmp_path / "static"
    target.mkdir(exist_ok=True)
    for name in PAGES:
        source = STATIC_DIR / name
        if source.is_file():
            shutil.copyfile(source, target / name)
        else:
            (target / name).write_text(PLACEHOLDER, encoding="utf-8")
    shutil.copyfile(STATIC_DIR / "favicon.svg", target / "favicon.svg")
    (target / "probe.css").write_text("body{}", encoding="utf-8")
    return target


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "data_dir": tmp_path / "data", "public_url": "http://testserver",
        "admin_password": PASSWORD, "session_secret": "s" * 48,
        "static_dir": static_copy(tmp_path)}
    values.update(overrides)
    return Settings(**values)


class FakeClock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture()
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture()
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def admin(client: TestClient) -> TestClient:
    """The same client, logged in. Phones in a test use `client` before logging in, or `phone`."""
    res = client.post("/admin/login", data={"password": PASSWORD}, follow_redirects=False)
    assert res.status_code == 303
    # Admin writes need a same-origin Origin, as a browser sends with fetch().
    client.headers["origin"] = ORIGIN
    return client


@pytest.fixture()
def phone(app: FastAPI) -> Iterator[TestClient]:
    """A second client without the admin cookie."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def clock(app: FastAPI) -> FakeClock:
    fake = FakeClock()
    app.state.presence.clock = fake
    return fake


def from_ip(app: ASGIApp, ip: str) -> ASGIApp:
    """The app as seen from TCP peer `ip` (TestClient always connects as "testclient")."""
    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": (ip, 50000)}
        await app(scope, receive, send)
    return wrapped


def new_id() -> str:
    return str(uuid.uuid4())


def create(admin: TestClient, title: str = "Team check-in", **extra: Any) -> dict[str, Any]:
    res = admin.post("/admin/api/presentations", json={"title": title, **extra})
    assert res.status_code == 201, res.text
    return res.json()


OPTIONS = [{"en": "Red", "rw": "Umutuku"}, {"en": "Blue", "rw": "Ubururu"},
           {"en": "Green", "rw": "Icyatsi"}]


def add_slide(admin: TestClient, pid: int, kind: str, **fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"type": kind, "text": {"en": f"Question {kind}", "rw": ""}}
    if kind in ("single_choice", "multiple_choice"):
        body["options"] = OPTIONS
    body.update(fields)
    res = admin.post(f"/admin/api/presentations/{pid}/slides", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def control(admin: TestClient, pid: int, **body: Any) -> dict[str, Any]:
    res = admin.post(f"/admin/api/presentations/{pid}/control", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def respond(client: TestClient, code: str, slide_id: int, value: Any, *,
            device: str | None = None, rid: str | None = None) -> httpx.Response:
    return client.post(f"/api/p/{code}/respond", json={
        "uuid": rid or new_id(), "device": device or new_id(), "slide_id": slide_id,
        "value": value})


def state(client: TestClient, code: str, device: str | None = None) -> dict[str, Any]:
    params = {"d": device} if device else {}
    res = client.get(f"/api/p/{code}/state", params=params)
    assert res.status_code == 200, res.text
    return res.json()
