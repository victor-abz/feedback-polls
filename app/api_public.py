"""Public JSON API for phones: presentation summary, live state, own answer, respond."""

from __future__ import annotations

import json
import logging
import re
import threading
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from . import db, store
from .security import guard_lookup, record_miss
from .slides import Invalid, clean_answer, is_int, is_quiz

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def as_uuid(value: Any) -> str | None:
    """A canonical UUID string (lowercased), or None."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if UUID_RE.match(value) else None


class StateCache:
    """Encoded phone state per presentation, valid while (code, v) is unchanged.

    About a hundred phones poll the same presentation every two seconds; between two
    organiser changes they all get the same bytes.
    """

    def __init__(self, size: int = 512) -> None:
        self.size = size
        self._items: dict[int, tuple[str, int, bytes]] = {}
        self._lock = threading.Lock()

    def get(self, pid: int, code: str, v: int) -> bytes | None:
        with self._lock:
            item = self._items.get(pid)
        if item is None or item[0] != code or item[1] != v:
            return None
        return item[2]

    def put(self, pid: int, code: str, v: int, body: bytes) -> None:
        with self._lock:
            if len(self._items) >= self.size and pid not in self._items:
                self._items.clear()
            self._items[pid] = (code, v, body)

    def drop(self, pid: int) -> None:
        with self._lock:
            self._items.pop(pid, None)


def _find(request: Request, conn: Any, code: str, ip: str) -> Any:
    """The presentation for a code; an unknown code counts as a miss for this address."""
    row = store.by_code(conn, code)
    if row is None:
        record_miss(request, ip)
        raise HTTPException(404, "not_found")
    return row


@router.get("/p/{code}")
def presentation(code: str, request: Request) -> dict[str, Any]:
    ip = guard_lookup(request)
    with db.reading() as conn:
        return store.summary(_find(request, conn, code, ip))


@router.get("/p/{code}/state")
def state(code: str, request: Request, d: str | None = None) -> Response:
    ip = guard_lookup(request)
    cache: StateCache = request.app.state.state_cache
    with db.reading() as conn:
        row = _find(request, conn, code, ip)
        pid = row["id"]
        body = cache.get(pid, row["code"], row["v"])
        if body is None:
            body = json.dumps(store.phone_state(conn, row), ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8")
            cache.put(pid, row["code"], row["v"], body)
    device = as_uuid(d)
    if device is not None:
        request.app.state.presence.touch(pid, device)
    return Response(body, media_type="application/json")


@router.get("/p/{code}/mine")
def mine(code: str, request: Request, slide: int, d: str = "") -> dict[str, Any]:
    ip = guard_lookup(request)
    with db.reading() as conn:
        row = _find(request, conn, code, ip)
        owner = conn.execute("SELECT presentation_id FROM slides WHERE id = ?", (slide,)).fetchone()
        if owner is None or owner[0] != row["id"]:
            raise HTTPException(404, "not_found")
        device = as_uuid(d)
        if device is None:
            raise HTTPException(422, "invalid")
        answer = conn.execute("SELECT value FROM responses WHERE slide_id = ? AND device = ?",
                              (slide, device)).fetchone()
    return {"value": db.loads(answer["value"], None) if answer else None}


@router.post("/p/{code}/respond")
def respond(code: str, request: Request, payload: Any = Body(None)) -> dict[str, Any]:
    ip = guard_lookup(request)
    if not request.app.state.write_limiter.allow(ip):
        raise HTTPException(429, "rate_limited")
    if not isinstance(payload, dict):
        raise HTTPException(422, "invalid")
    rid, device, sid = as_uuid(payload.get("uuid")), as_uuid(payload.get("device")), \
        payload.get("slide_id")
    if rid is None or device is None or not is_int(sid) or "value" not in payload:
        raise HTTPException(422, "invalid")
    assert isinstance(sid, int)  # narrowed by is_int above
    with db.writing() as conn:
        row = _find(request, conn, code, ip)
        if conn.execute("SELECT 1 FROM requests WHERE uuid = ?", (rid,)).fetchone():
            return {"ok": True, "duplicate": True}
        if row["status"] != "open":
            raise HTTPException(403, "closed")
        # Live: only the presenter's current slide takes answers. Self-paced: any of its slides.
        self_paced = row["mode"] == "self"
        item = store.slide(conn, sid) if self_paced or row["current_slide_id"] == sid else None
        if item is None or item["presentation_id"] != row["id"]:
            raise HTTPException(409, "not_current")
        if self_paced and is_quiz(item) and store.submitted(conn, row["id"], device):
            raise HTTPException(409, "submitted")
        if not item["voting_open"]:
            raise HTTPException(409, "voting_closed")
        try:
            value = clean_answer(item, payload["value"])
        except Invalid as exc:
            raise HTTPException(422, "invalid") from exc
        known = conn.execute("SELECT 1 FROM responses WHERE slide_id = ? AND device = ?",
                             (sid, device)).fetchone()
        # A device token new to this slide counts against its address; changing an answer never
        # does. Stops one script inventing devices to stuff the vote.
        if known is None and not request.app.state.device_limiter.allow(f"{ip}|{sid}"):
            raise HTTPException(429, "rate_limited")
        stamp = db.now()
        conn.execute(
            "INSERT INTO responses (slide_id, device, value, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (slide_id, device) DO UPDATE SET "
            "value = excluded.value, updated_at = excluded.updated_at",
            (sid, device, db.dumps(value), stamp, stamp))
        conn.execute("INSERT INTO requests (uuid, created_at) VALUES (?, ?)", (rid, stamp))
    return {"ok": True, "duplicate": False}


def _self_paced(request: Request, conn: Any, code: str, ip: str) -> Any:
    row = _find(request, conn, code, ip)
    if row["mode"] != "self":
        raise HTTPException(409, "not_self_paced")
    return row


@router.get("/p/{code}/answers")
def answers(code: str, request: Request, d: str = "") -> dict[str, Any]:
    """Everything this device answered in a self-paced presentation, and its test result once
    handed in. A phone that reloads or comes back picks up where it was."""
    ip = guard_lookup(request)
    device = as_uuid(d)
    if device is None:
        raise HTTPException(422, "invalid")
    with db.reading() as conn:
        row = _self_paced(request, conn, code, ip)
        rows = conn.execute(
            "SELECT r.slide_id, r.value FROM responses r JOIN slides s ON s.id = r.slide_id "
            "WHERE s.presentation_id = ? AND r.device = ?", (row["id"], device)).fetchall()
        done = store.submitted(conn, row["id"], device)
        result = store.score(conn, row["id"], device) if done else None
    return {"answers": {str(r["slide_id"]): db.loads(r["value"], None) for r in rows},
            "submitted": done, "score": result}


@router.post("/p/{code}/submit")
def submit(code: str, request: Request, payload: Any = Body(None)) -> dict[str, Any]:
    """Hand in the test: its answers lock and the score is returned. Safe to repeat."""
    ip = guard_lookup(request)
    if not request.app.state.write_limiter.allow(ip):
        raise HTTPException(429, "rate_limited")
    device = as_uuid(payload.get("device")) if isinstance(payload, dict) else None
    if device is None:
        raise HTTPException(422, "invalid")
    with db.writing() as conn:
        row = _self_paced(request, conn, code, ip)
        if row["status"] != "open" and not store.submitted(conn, row["id"], device):
            raise HTTPException(403, "closed")
        conn.execute("INSERT OR IGNORE INTO handins (presentation_id, device, created_at) "
                     "VALUES (?, ?, ?)", (row["id"], device, db.now()))
        return store.score(conn, row["id"], device)
