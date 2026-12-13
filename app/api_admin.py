"""Admin JSON API: presentations and their slides."""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import Response

from . import db, store
from .config import Settings
from .security import require_admin
from .slides import LIMITS, TYPES, Invalid, clean_slide, is_quiz

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/api", dependencies=[Depends(require_admin)])

CONFLICTS = frozenset({"type_locked", "wrong_type"})


def fail(exc: Invalid) -> HTTPException:
    return HTTPException(409 if exc.code in CONFLICTS else 422, exc.code)


def body(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(422, "invalid")
    return payload


def get_presentation(conn: sqlite3.Connection, pid: int) -> sqlite3.Row:
    row = store.by_id(conn, pid)
    if row is None:
        raise HTTPException(404, "not_found")
    return row


def get_slide(conn: sqlite3.Connection, sid: int) -> dict[str, Any]:
    item = store.slide(conn, sid)
    if item is None:
        raise HTTPException(404, "not_found")
    return item


def config(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def _admin_slide(conn: sqlite3.Connection, sid: int) -> dict[str, Any]:
    item = get_slide(conn, sid)
    count = conn.execute("SELECT COUNT(*) FROM responses WHERE slide_id = ?", (sid,)).fetchone()[0]
    return store.admin_slide(item, count)


# --- presentations --------------------------------------------------------------------------

@router.get("/meta")
def meta(request: Request) -> dict[str, Any]:
    return {"types": [{"type": kind, "label": label} for kind, label in TYPES.items()],
            "limits": LIMITS, "public_url": config(request).public_url}


@router.get("/presentations")
def list_presentations() -> list[dict[str, Any]]:
    with db.reading() as conn:
        rows = conn.execute(
            "SELECT p.id, p.code, p.title, p.status, p.created_at, p.updated_at,"
            " (SELECT COUNT(*) FROM slides s WHERE s.presentation_id = p.id) AS slides,"
            " (SELECT COUNT(*) FROM responses r JOIN slides s ON s.id = r.slide_id"
            "  WHERE s.presentation_id = p.id) AS responses "
            "FROM presentations p ORDER BY p.created_at DESC, p.id DESC").fetchall()
    return [dict(row) for row in rows]


@router.post("/presentations", status_code=201)
def create_presentation(request: Request, payload: Any = Body(None)) -> dict[str, Any]:
    data = body(payload)
    try:
        title = store.clean_title(data.get("title"))
        langs = store.clean_languages(data.get("languages") or "en,rw")
        accent = store.clean_accent(data.get("accent"))
    except Invalid as exc:
        raise fail(exc) from exc
    with db.writing() as conn:
        stamp = db.now()
        code = store.new_code(conn)
        cur = conn.execute(
            "INSERT INTO presentations (code, title, languages, accent, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)", (code, title, langs, accent, stamp, stamp))
        pid = int(cur.lastrowid or 0)
        out = store.presentation(conn, get_presentation(conn, pid), config(request))
    request.app.state.state_cache.drop(pid)
    logger.info("presentation %d created with code %s", pid, code)
    return out


@router.get("/presentations/{pid}")
def read_presentation(pid: int, request: Request) -> dict[str, Any]:
    with db.reading() as conn:
        return store.presentation(conn, get_presentation(conn, pid), config(request))


@router.get("/presentations/{pid}/scores")
def read_scores(pid: int) -> dict[str, Any]:
    """How the handed-in tests scored: a count per mark, no device ids."""
    with db.reading() as conn:
        get_presentation(conn, pid)
        return store.scores(conn, pid)


@router.put("/presentations/{pid}")
def update_presentation(pid: int, request: Request, payload: Any = Body(None)) -> dict[str, Any]:
    data = body(payload)
    checks = {"title": store.clean_title, "languages": store.clean_languages,
              "accent": store.clean_accent, "status": store.clean_status,
              "mode": store.clean_mode}
    with db.writing() as conn:
        row = get_presentation(conn, pid)
        try:
            changes = {key: check(data[key]) for key, check in checks.items() if key in data}
        except Invalid as exc:
            raise fail(exc) from exc
        changes = {key: value for key, value in changes.items() if row[key] != value}
        if changes:
            sets = ", ".join(f"{key} = ?" for key in changes)
            conn.execute(f"UPDATE presentations SET {sets} WHERE id = ?", (*changes.values(), pid))
            store.bump(conn, pid)
            logger.info("presentation %d updated: %s", pid, sorted(changes))
        return store.presentation(conn, get_presentation(conn, pid), config(request))


@router.delete("/presentations/{pid}", status_code=204)
def delete_presentation(pid: int, request: Request) -> Response:
    with db.writing() as conn:
        get_presentation(conn, pid)
        conn.execute("DELETE FROM presentations WHERE id = ?", (pid,))
    request.app.state.state_cache.drop(pid)
    request.app.state.presence.forget(pid)
    logger.info("presentation %d deleted", pid)
    return Response(status_code=204)


@router.post("/presentations/{pid}/duplicate", status_code=201)
def duplicate_presentation(pid: int, request: Request) -> dict[str, Any]:
    with db.writing() as conn:
        row = get_presentation(conn, pid)
        stamp = db.now()
        code = store.new_code(conn)
        title = row["title"][: LIMITS["title"] - len(" (copy)")].rstrip() + " (copy)"
        cur = conn.execute(
            "INSERT INTO presentations (code, title, languages, accent, mode, results_visible,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (code, title, row["languages"], row["accent"], row["mode"], row["results_visible"],
             stamp, stamp))
        new_id = int(cur.lastrowid or 0)
        for item in store.slides_of(conn, pid):
            store.insert_slide(conn, new_id, item["position"], item)
        out = store.presentation(conn, get_presentation(conn, new_id), config(request))
    request.app.state.state_cache.drop(new_id)
    logger.info("presentation %d duplicated as %d (code %s)", pid, new_id, code)
    return out


@router.post("/presentations/{pid}/reset")
def reset_presentation(pid: int, request: Request) -> dict[str, Any]:
    with db.writing() as conn:
        get_presentation(conn, pid)
        gone = conn.execute("DELETE FROM responses WHERE slide_id IN "
                            "(SELECT id FROM slides WHERE presentation_id = ?)", (pid,)).rowcount
        conn.execute("DELETE FROM handins WHERE presentation_id = ?", (pid,))
        conn.execute("UPDATE slides SET voting_open = 1 WHERE presentation_id = ?", (pid,))
        conn.execute("UPDATE presentations SET current_slide_id = NULL WHERE id = ?", (pid,))
        store.bump(conn, pid)
        logger.info("presentation %d reset: %d responses deleted", pid, gone)
        return store.presentation(conn, get_presentation(conn, pid), config(request))


# --- slides ---------------------------------------------------------------------------------

@router.post("/presentations/{pid}/slides", status_code=201)
def create_slide(pid: int, payload: Any = Body(None)) -> dict[str, Any]:
    data = body(payload)
    with db.writing() as conn:
        get_presentation(conn, pid)
        try:
            clean = clean_slide(data)
        except Invalid as exc:
            raise fail(exc) from exc
        count, last = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(position), 0) FROM slides WHERE presentation_id = ?",
            (pid,)).fetchone()
        if count >= LIMITS["slides"]:
            raise HTTPException(422, "too_many_slides")
        sid = store.insert_slide(conn, pid, last + 1, clean)
        store.bump(conn, pid)
        return _admin_slide(conn, sid)


@router.put("/slides/{sid}")
def update_slide(sid: int, payload: Any = Body(None)) -> dict[str, Any]:
    data = body(payload)
    with db.writing() as conn:
        item = get_slide(conn, sid)
        try:
            clean = clean_slide(data, item)
        except Invalid as exc:
            raise fail(exc) from exc
        fields = (clean["text"]["en"], clean["text"]["rw"], clean["help"]["en"],
                  clean["help"]["rw"], db.dumps(clean["options"]), db.dumps(clean["settings"]))
        before = (item["text"]["en"], item["text"]["rw"], item["help"]["en"], item["help"]["rw"],
                  db.dumps(item["options"]), db.dumps(item["settings"]))
        if fields != before:
            conn.execute("UPDATE slides SET text_en = ?, text_rw = ?, help_en = ?, help_rw = ?,"
                         " options = ?, settings = ? WHERE id = ?", (*fields, sid))
            store.bump(conn, item["presentation_id"])
        return _admin_slide(conn, sid)


@router.delete("/slides/{sid}", status_code=204)
def delete_slide(sid: int) -> Response:
    with db.writing() as conn:
        pid = get_slide(conn, sid)["presentation_id"]
        conn.execute("DELETE FROM slides WHERE id = ?", (sid,))
        conn.execute("UPDATE presentations SET current_slide_id = NULL "
                     "WHERE id = ? AND current_slide_id = ?", (pid, sid))
        store.renumber(conn, pid)
        store.bump(conn, pid)
    return Response(status_code=204)


@router.post("/slides/{sid}/move")
def move_slide(sid: int, request: Request, payload: Any = Body(None)) -> dict[str, Any]:
    direction = body(payload).get("dir")
    if direction not in ("up", "down"):
        raise HTTPException(422, "invalid_dir")
    with db.writing() as conn:
        pid = get_slide(conn, sid)["presentation_id"]
        order = [item["id"] for item in store.slides_of(conn, pid)]
        here = order.index(sid)
        there = here - 1 if direction == "up" else here + 1
        if 0 <= there < len(order):
            order[here], order[there] = order[there], order[here]
            for position, slide_id in enumerate(order, start=1):
                conn.execute("UPDATE slides SET position = ? WHERE id = ?", (position, slide_id))
            store.bump(conn, pid)
        return store.presentation(conn, get_presentation(conn, pid), config(request))


@router.post("/slides/{sid}/reset")
def reset_slide(sid: int) -> dict[str, Any]:
    with db.writing() as conn:
        item = get_slide(conn, sid)
        pid = item["presentation_id"]
        conn.execute("DELETE FROM responses WHERE slide_id = ?", (sid,))
        if is_quiz(item):
            # The test question starts over, so hand-ins made before it no longer hold.
            conn.execute("DELETE FROM handins WHERE presentation_id = ?", (pid,))
        store.bump(conn, pid)
        return _admin_slide(conn, sid)
