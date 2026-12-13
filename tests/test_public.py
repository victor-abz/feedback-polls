"""Phone API: summary, state and its version, presence, respond rules, mine, rate limit."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.types import Message, Receive, Scope, Send

from app.main import create_app
from app.security import MAX_BODY, BodyLimit, RateLimiter, client_ip
from tests.conftest import (
    ORIGIN,
    PASSWORD,
    FakeClock,
    add_slide,
    control,
    create,
    from_ip,
    make_settings,
    new_id,
    respond,
    state,
)


def test_summary(admin: TestClient, phone: TestClient) -> None:
    made = create(admin, "Weekly sync", languages=["rw", "en"], accent="#AA3300")
    res = phone.get(f"/api/p/{made['code']}")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    assert res.json() == {"code": made["code"], "title": "Weekly sync", "languages": ["rw", "en"],
                          "accent": "#aa3300", "status": "open"}
    assert phone.get("/api/p/000000").json() == {"detail": "not_found"}
    assert phone.get("/api/p/abc").status_code == 404


def test_state_lobby_slide_and_closed(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    code, pid = made["code"], made["id"]
    first = add_slide(admin, pid, "likert")
    second = add_slide(admin, pid, "multiple_choice", settings={"max_choices": 2})
    lobby = state(phone, code)
    assert lobby["slide"] is None and lobby["status"] == "open"
    assert set(lobby) == {"v", "status", "mode", "title", "languages", "accent", "slide"}

    control(admin, pid, slide_id=second["id"])
    view = state(phone, code)
    assert view["v"] > lobby["v"]
    slide = view["slide"]
    assert slide["id"] == second["id"] and slide["index"] == 2 and slide["total"] == 2
    assert slide["type"] == "multiple_choice" and slide["voting_open"] is True
    assert slide["settings"] == {"max_choices": 2}
    assert [o["en"] for o in slide["options"]] == ["Red", "Blue", "Green"]
    assert set(slide) == {"id", "type", "index", "total", "text", "help", "options", "settings",
                          "voting_open", "quiz"}

    control(admin, pid, slide_id=first["id"])
    assert state(phone, code)["slide"]["index"] == 1
    admin.put(f"/admin/api/presentations/{pid}", json={"status": "closed"})
    closed = state(phone, code)
    assert closed["status"] == "closed" and closed["slide"] is None


def test_state_hides_moderation_and_resolves_max_choices(admin: TestClient,
                                                         phone: TestClient) -> None:
    made = create(admin)
    cloud = add_slide(admin, made["id"], "word_cloud", settings={"max_words": 2})
    admin.post(f"/admin/api/slides/{cloud['id']}/hidden-words", json={"word": "Rude", "hidden": True})
    control(admin, made["id"], slide_id=cloud["id"])
    assert state(phone, made["code"])["slide"]["settings"] == {"max_words": 2}
    multi = add_slide(admin, made["id"], "multiple_choice")
    control(admin, made["id"], slide_id=multi["id"])
    assert state(phone, made["code"])["slide"]["settings"] == {"max_choices": 3}


def test_every_visible_change_bumps_v(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    pid, code = made["id"], made["code"]
    seen = [state(phone, code)["v"]]

    def changed() -> None:
        now = state(phone, code)["v"]
        assert now > seen[-1]
        seen.append(now)

    slide = add_slide(admin, pid, "single_choice")
    changed()
    other = add_slide(admin, pid, "open_text")
    changed()
    control(admin, pid, slide_id=slide["id"])
    changed()
    control(admin, pid, voting_open=False)
    changed()
    admin.put(f"/admin/api/slides/{slide['id']}", json={"text": {"en": "New wording"}})
    changed()
    assert state(phone, code)["slide"]["text"]["en"] == "New wording"
    admin.post(f"/admin/api/slides/{other['id']}/move", json={"dir": "up"})
    changed()
    admin.put(f"/admin/api/presentations/{pid}", json={"title": "Renamed"})
    changed()
    admin.post(f"/admin/api/presentations/{pid}/reset")
    changed()
    admin.delete(f"/admin/api/slides/{other['id']}")
    changed()
    # No-op writes leave v alone.
    control(admin, pid, slide_id=None)
    admin.put(f"/admin/api/presentations/{pid}", json={"title": "Renamed"})
    assert state(phone, code)["v"] == seen[-1]


def test_presence_counts_recent_devices(admin: TestClient, phone: TestClient,
                                        clock: FakeClock) -> None:
    made = create(admin)
    live = f"/admin/api/presentations/{made['id']}/live"
    a, b = new_id(), new_id()
    state(phone, made["code"], a)
    state(phone, made["code"], b)
    state(phone, made["code"], a.upper())
    state(phone, made["code"], "not-a-uuid")
    assert admin.get(live).json()["present"] == 2
    clock.advance(15)
    state(phone, made["code"], a)
    clock.advance(10)
    assert admin.get(live).json()["present"] == 1
    clock.advance(20)
    assert admin.get(live).json()["present"] == 0


def test_respond_upserts_one_answer_per_device(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    slide = add_slide(admin, made["id"], "star_rating")
    control(admin, made["id"], slide_id=slide["id"])
    device = new_id()
    res = respond(phone, made["code"], slide["id"], 2, device=device)
    assert res.status_code == 200 and res.json() == {"ok": True, "duplicate": False}
    assert res.headers["cache-control"] == "no-store"
    assert respond(phone, made["code"], slide["id"], 5, device=device).status_code == 200
    mine = phone.get(f"/api/p/{made['code']}/mine", params={"d": device, "slide": slide["id"]})
    assert mine.json() == {"value": 5}
    results = admin.get(f"/admin/api/presentations/{made['id']}/live").json()["slide"]["results"]
    assert results["n"] == 1 and results["counts"] == [0, 0, 0, 0, 1]


def test_respond_is_idempotent_per_uuid(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    slide = add_slide(admin, made["id"], "scale_10")
    control(admin, made["id"], slide_id=slide["id"])
    device, rid = new_id(), new_id()
    assert respond(phone, made["code"], slide["id"], 3, device=device, rid=rid).json() == \
        {"ok": True, "duplicate": False}
    again = respond(phone, made["code"], slide["id"], 9, device=device, rid=rid)
    assert again.status_code == 200 and again.json() == {"ok": True, "duplicate": True}
    mine = phone.get(f"/api/p/{made['code']}/mine", params={"d": device, "slide": slide["id"]})
    assert mine.json() == {"value": 3}
    # A retry after the presenter moved on still reports the first send as accepted.
    control(admin, made["id"], slide_id=None)
    assert respond(phone, made["code"], slide["id"], 3, device=device, rid=rid).json()["duplicate"]


def test_respond_errors(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    pid, code = made["id"], made["code"]
    on = add_slide(admin, pid, "likert")
    off = add_slide(admin, pid, "likert")
    other = create(admin, "Other")
    foreign = add_slide(admin, other["id"], "likert")
    assert respond(phone, "999999", on["id"], 3).json() == {"detail": "not_found"}
    lobby = respond(phone, code, on["id"], 3)
    assert lobby.status_code == 409 and lobby.json() == {"detail": "not_current"}
    control(admin, pid, slide_id=on["id"])
    for sid in (off["id"], foreign["id"], 999999):
        res = respond(phone, code, sid, 3)
        assert res.status_code == 409 and res.json() == {"detail": "not_current"}
    for value in (0, 6, "4", 4.0, True, None, [4]):
        res = respond(phone, code, on["id"], value)
        assert res.status_code == 422 and res.json() == {"detail": "invalid"}, value
    bad_bodies = [{"uuid": "x", "device": new_id(), "slide_id": on["id"], "value": 3},
                  {"uuid": new_id(), "device": "x", "slide_id": on["id"], "value": 3},
                  {"uuid": new_id(), "device": new_id(), "slide_id": "1", "value": 3},
                  {"uuid": new_id(), "device": new_id(), "slide_id": on["id"]}, [], "text"]
    for bad in bad_bodies:
        res = phone.post(f"/api/p/{code}/respond", json=bad)
        assert res.status_code == 422 and res.json() == {"detail": "invalid"}, bad
    res = phone.post(f"/api/p/{code}/respond", content=b"{not json",
                     headers={"content-type": "application/json"})
    assert res.status_code == 422 and res.json() == {"detail": "invalid"}
    control(admin, pid, voting_open=False)
    res = respond(phone, code, on["id"], 3)
    assert res.status_code == 409 and res.json() == {"detail": "voting_closed"}
    admin.put(f"/admin/api/presentations/{pid}", json={"status": "closed"})
    res = respond(phone, code, on["id"], 3)
    assert res.status_code == 403 and res.json() == {"detail": "closed"}


def test_mine(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    slide = add_slide(admin, made["id"], "open_text")
    other = add_slide(admin, create(admin, "Other")["id"], "open_text")
    url = f"/api/p/{made['code']}/mine"
    device = new_id()
    assert phone.get(url, params={"d": device, "slide": slide["id"]}).json() == {"value": None}
    assert phone.get(url, params={"d": device, "slide": other["id"]}).status_code == 404
    assert phone.get("/api/p/999999/mine", params={"d": device, "slide": 1}).status_code == 404
    assert phone.get(url, params={"d": "nope", "slide": slide["id"]}).json() == \
        {"detail": "invalid"}
    assert phone.get(url, params={"d": device, "slide": "x"}).status_code == 422


def test_rate_limit(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, write_limit_per_minute=3)
    with TestClient(create_app(settings)) as client:
        client.post("/admin/login", data={"password": settings.admin_password})
        client.headers["origin"] = ORIGIN
        made = create(client)
        slide = add_slide(client, made["id"], "likert")
        control(client, made["id"], slide_id=slide["id"])
        for _ in range(3):
            assert respond(client, made["code"], slide["id"], 4).status_code == 200
        res = respond(client, made["code"], slide["id"], 4)
        assert res.status_code == 429 and res.json() == {"detail": "rate_limited"}
        assert client.get(f"/api/p/{made['code']}/state").status_code == 200


def test_default_rate_limit_fits_a_room(settings: object) -> None:
    assert settings.write_limit_per_minute >= 600


def test_deleted_presentation_is_gone_for_phones(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    state(phone, made["code"])
    assert admin.delete(f"/admin/api/presentations/{made['id']}").status_code == 204
    assert phone.get(f"/api/p/{made['code']}/state").status_code == 404
    again = create(admin)
    assert state(phone, again["code"])["title"] == "Team check-in"


# --- Client address: CF-Connecting-IP only from a Cloudflare peer ---------------------------------

CF_V4, CF_V6 = "173.245.48.10", "2606:4700::6810:84e5"
VISITOR = "203.0.113.7"


def _request(peer: str | None, **headers: str) -> Request:
    raw = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"",
                    "headers": raw, "client": None if peer is None else (peer, 443)})


def test_client_ip_trusts_cloudflare_peers_only() -> None:
    assert client_ip(_request(CF_V4, cf_connecting_ip=VISITOR)) == VISITOR
    assert client_ip(_request(CF_V6, cf_connecting_ip="2001:db8::5")) == "2001:db8::5"
    assert client_ip(_request(f"::ffff:{CF_V4}", cf_connecting_ip=VISITOR)) == VISITOR
    assert client_ip(_request(CF_V4, cf_connecting_ip=f" {VISITOR} ")) == VISITOR
    # Anyone else (Traefik, a direct hit, a phone) gets its own address, whatever it claims.
    for peer in ("198.51.100.4", "172.18.0.9", "127.0.0.1", "2001:db8::1"):
        assert client_ip(_request(peer, cf_connecting_ip=VISITOR)) == peer


def test_client_ip_ignores_garbage_and_other_headers() -> None:
    for junk in ("not-an-ip", "", f"{VISITOR}, 1.2.3.4", "999.1.1.1", f"{VISITOR}:443"):
        assert client_ip(_request(CF_V4, cf_connecting_ip=junk)) == CF_V4, junk
    forged = {"x_real_ip": VISITOR, "x_forwarded_for": VISITOR, "forwarded": f"for={VISITOR}"}
    assert client_ip(_request("198.51.100.4", **forged)) == "198.51.100.4"
    assert client_ip(_request(CF_V4, **forged)) == CF_V4
    assert client_ip(_request(None, cf_connecting_ip=VISITOR)) == "unknown"


def _live_app(tmp_path: Path, **overrides: Any) -> tuple[FastAPI, dict[str, Any], int]:
    """An app with one open presentation showing a likert slide, set up by the organiser."""
    app = create_app(make_settings(tmp_path, **overrides))
    with TestClient(app) as admin:
        admin.post("/admin/login", data={"password": PASSWORD})
        admin.headers["origin"] = ORIGIN
        made = create(admin)
        slide = add_slide(admin, made["id"], "likert")
        control(admin, made["id"], slide_id=slide["id"])
    return app, made, slide["id"]


def test_write_limit_counts_the_cloudflare_visitor(tmp_path: Path) -> None:
    app, made, sid = _live_app(tmp_path, write_limit_per_minute=2)
    with TestClient(from_ip(app, "172.64.0.10")) as edge:
        for visitor in ("203.0.113.1", "203.0.113.2"):
            edge.headers["cf-connecting-ip"] = visitor
            assert [respond(edge, made["code"], sid, 4).status_code for _ in range(3)] == \
                [200, 200, 429], visitor
    with TestClient(from_ip(app, "198.51.100.4")) as direct:
        # Not Cloudflare: a new forged header each time still counts against the peer.
        codes = []
        for n in range(3):
            direct.headers["cf-connecting-ip"] = f"203.0.113.{10 + n}"
            codes.append(respond(direct, made["code"], sid, 4).status_code)
        assert codes == [200, 200, 429]


# --- New devices per address per slide ------------------------------------------------------------

def test_new_devices_per_ip_per_slide(tmp_path: Path) -> None:
    app, made, sid = _live_app(tmp_path, new_devices_per_ip_per_slide=3)
    code = made["code"]
    with TestClient(app) as client:
        client.post("/admin/login", data={"password": PASSWORD})
        client.headers["origin"] = ORIGIN
        devices = [new_id() for _ in range(3)]
        for device in devices:
            assert respond(client, code, sid, 4, device=device).status_code == 200
        res = respond(client, code, sid, 4)
        assert res.status_code == 429 and res.json() == {"detail": "rate_limited"}
        # A device already counted can still change its answer, as often as it likes.
        for value in (2, 5, 1):
            assert respond(client, code, sid, value, device=devices[0]).status_code == 200
        mine = client.get(f"/api/p/{code}/mine", params={"d": devices[0], "slide": sid})
        assert mine.json() == {"value": 1}
        with TestClient(from_ip(app, "198.51.100.9")) as neighbour:
            assert respond(neighbour, code, sid, 3).status_code == 200
        assert control(client, made["id"])["slide"]["results"]["n"] == 4
        # The next slide has its own count.
        other = add_slide(client, made["id"], "likert")
        control(client, made["id"], slide_id=other["id"])
        for _ in range(3):
            assert respond(client, code, other["id"], 4).status_code == 200
        assert respond(client, code, other["id"], 4).status_code == 429


def test_default_device_cap_fits_a_room(settings: object) -> None:
    assert settings.new_devices_per_ip_per_slide == 200


# --- Guessing codes -------------------------------------------------------------------------------

def test_blocked_is_a_read_only_peek(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    monkeypatch.setattr("app.security.time.monotonic", clock)
    limiter = RateLimiter(2, 60)
    for _ in range(5):
        assert not limiter.blocked("a")
    assert limiter.allow("a") and not limiter.blocked("a")
    assert limiter.allow("a") and limiter.blocked("a") and limiter.blocked("a")
    assert not limiter.allow("a") and not limiter.blocked("b")
    clock.advance(61)
    assert not limiter.blocked("a") and limiter.allow("a")



def test_idle_addresses_are_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    """The privacy page promises an address leaves memory within about an hour."""
    clock = FakeClock()
    monkeypatch.setattr("app.security.time.monotonic", clock)
    limiter = RateLimiter(5, 60)
    limiter.allow("198.51.100.7")
    limiter.forget_idle()
    assert limiter.tracked() == 1
    clock.advance(61)
    limiter.forget_idle()
    assert limiter.tracked() == 0


def test_the_app_sweeps_its_limiters(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    swept: list[int] = []
    monkeypatch.setattr(RateLimiter, "forget_idle", lambda self: swept.append(id(self)))
    from app.main import sweep_limiters
    sweep_limiters(app)
    limiters = {id(app.state.write_limiter), id(app.state.login_limiter),
                id(app.state.device_limiter), id(app.state.miss_limiter)}
    assert set(swept) == limiters

def test_unknown_codes_are_limited_per_ip(app: FastAPI, admin: TestClient) -> None:
    made = create(admin)
    code, pid = made["code"], made["id"]
    slide = add_slide(admin, pid, "likert")
    control(admin, pid, slide_id=slide["id"])
    miss = "000000" if code != "000000" else "111111"
    device = new_id()

    def calls(target: str) -> list[Callable[[TestClient], httpx.Response]]:
        params = {"d": device, "slide": slide["id"]}
        return [lambda c: c.get(f"/api/p/{target}"),
                lambda c: c.get(f"/api/p/{target}/state"),
                lambda c: c.get(f"/api/p/{target}/mine", params=params),
                lambda c: respond(c, target, slide["id"], 4, device=device),
                lambda c: c.get(f"/{target}", follow_redirects=False),
                lambda c: c.get(f"/qr/{target}.svg"),
                lambda c: c.get(f"/qr/{target}.png")]

    for _ in range(15):  # hits never count
        assert [call(admin).status_code for call in calls(code)] == [200] * 7
    for _ in range(80):  # nor do paths that are not codes at all
        assert admin.get("/apple-touch-icon.png").status_code == 404
    misses = calls(miss)
    for n in range(60):
        assert misses[n % 7](admin).status_code in (303, 404), n
    for call in calls(code) + misses:
        res = call(admin)
        assert res.status_code == 429 and res.json() == {"detail": "rate_limited"}
    assert admin.get("/admin/api/presentations").status_code == 200
    assert admin.get(f"/present/{code}").status_code == 200
    with TestClient(from_ip(app, "198.51.100.30")) as other:
        assert [call(other).status_code for call in calls(code)] == [200] * 7


# --- Body size ------------------------------------------------------------------------------------

def test_large_bodies_are_refused(admin: TestClient, phone: TestClient) -> None:
    made = create(admin)
    pid, code = made["id"], made["code"]
    slide = add_slide(admin, pid, "open_text")
    control(admin, pid, slide_id=slide["id"])
    url = f"/api/p/{code}/respond"
    json_type = {"content-type": "application/json"}

    res = phone.post(url, content=b"x" * (MAX_BODY + 1), headers=json_type)
    assert res.status_code == 413 and res.json() == {"detail": "too_large"}
    assert res.headers["x-content-type-options"] == "nosniff"
    res = admin.put(f"/admin/api/presentations/{pid}", content=b" " * (MAX_BODY + 1),
                    headers=json_type)
    assert res.status_code == 413

    def chunks(total: int) -> Iterator[bytes]:
        for start in range(0, total, 4096):
            yield b" " * min(4096, total - start)

    res = phone.post(url, content=chunks(MAX_BODY + 4096), headers=json_type)
    assert res.status_code == 413 and res.json() == {"detail": "too_large"}

    def answer(text: str) -> bytes:
        return json.dumps({"uuid": new_id(), "device": new_id(), "slide_id": slide["id"],
                           "value": text}).encode()

    near = answer("x" * (MAX_BODY - 200))
    assert len(near) <= MAX_BODY
    assert phone.post(url, content=near, headers=json_type).json() == {"detail": "invalid"}
    body = answer("fine")
    padded = body + b" " * (MAX_BODY - len(body))
    assert phone.post(url, content=padded, headers=json_type).status_code == 200
    streamed = phone.post(url, content=iter([answer("streamed")]), headers=json_type)
    assert streamed.status_code == 200 and streamed.json()["duplicate"] is False
    texts = [i["text"] for i in control(admin, pid)["slide"]["results"]["items"]]
    assert texts == ["streamed", "fine"]


def _drive(messages: list[Message], *, method: str = "POST",
           headers: tuple[tuple[bytes, bytes], ...] = (),
           limit: int = 10) -> tuple[list[Message], int, deque[Message]]:
    """Run BodyLimit around an app that reads the whole body; return what the app read, the
    status sent, and the messages never read from the server."""
    queue: deque[Message] = deque(messages)
    seen: list[Message] = []
    sent: list[Message] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        while True:
            message = await receive()
            seen.append(message)
            if message["type"] != "http.request" or not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def receive() -> Message:
        return queue.popleft()

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "method": method, "headers": list(headers)}
    asyncio.run(BodyLimit(inner, limit=limit)(scope, receive, send))
    return seen, sent[0]["status"], queue


def _chunk(body: bytes, more: bool = True) -> Message:
    return {"type": "http.request", "body": body, "more_body": more}


def test_body_limit_replays_a_chunked_body() -> None:
    parts = [_chunk(b"abc"), _chunk(b"def"), _chunk(b"ghij", more=False)]
    seen, status, left = _drive(parts)
    assert status == 200 and seen == parts and not left
    gone = [_chunk(b"abc"), {"type": "http.disconnect"}]
    seen, status, _ = _drive(gone)
    assert status == 200 and seen == gone


def test_body_limit_stops_reading_at_the_limit() -> None:
    parts = [_chunk(b"abcd"), _chunk(b"efgh"), _chunk(b"ijkl"), _chunk(b"mnop", more=False)]
    seen, status, left = _drive(parts)
    assert status == 413 and seen == [] and list(left) == parts[3:]
    seen, status, left = _drive([_chunk(b"x" * 11, more=False)],
                                headers=((b"content-length", b"abc"),))
    assert status == 413 and seen == []


def test_body_limit_trusts_content_length_up_front() -> None:
    big = [_chunk(b"x" * 11, more=False)]
    seen, status, left = _drive(big, headers=((b"content-length", b"11"),))
    assert status == 413 and seen == [] and list(left) == big  # nothing was read
    seen, status, left = _drive(big[:], headers=((b"content-length", b"10"),))
    assert status == 200 and seen == big
    for method in ("GET", "HEAD", "OPTIONS"):
        seen, status, _ = _drive(big[:], method=method)
        assert status == 200 and seen == big, method
