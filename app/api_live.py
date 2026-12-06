"""Admin JSON API for running a presentation: control, live view, results, moderation."""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from . import db, store
from .api_admin import body, get_presentation, get_slide
from .results import compute, responses_by_slide
from .security import require_admin
from .slides import LIMITS, is_int, word_key

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/api", dependencies=[Depends(require_admin)])


def _flag(data: dict[str, Any], key: str) -> bool:
    value = data[key]
    if not isinstance(value, bool):
        raise HTTPException(422, "invalid")
    return value


def live_payload(conn: sqlite3.Connection, row: sqlite3.Row, request: Request) -> dict[str, Any]:
    """What the presenter screen polls: the slide on screen with its results."""
    pid = row["id"]
    items = store.slides_of(conn, pid)
    current = next((item for item in items if item["id"] == row["current_slide_id"]), None)
    slide: dict[str, Any] | None = None
    if current is not None:
        rows = responses_by_slide(conn, [current["id"]])[current["id"]]
        slide = {**store.admin_slide(current, len(rows)), "results": compute(current, rows)}
    return {"v": row["v"], "status": row["status"], "code": row["code"],
            "join_url": request.app.state.settings.join_url(row["code"]), "title": row["title"],
            "languages": store.languages(row["languages"]), "accent": row["accent"],
            "results_visible": bool(row["results_visible"]),
            "present": request.app.state.presence.count(pid),
            "current_slide_id": current["id"] if current else None,
            "index": current["position"] if current else None, "total": len(items),
            "outline": [{"id": item["id"], "type": item["type"], "text": item["text"]}
                        for item in items],
            "slide": slide}


@router.post("/presentations/{pid}/control")
def control(pid: int, request: Request, payload: Any = Body(None)) -> dict[str, Any]:
    data = body(payload)
    with db.writing() as conn:
        row = get_presentation(conn, pid)
        current = row["current_slide_id"]
        changed = False
        if "slide_id" in data:
            target = data["slide_id"]
            if target is not None:
                owner = conn.execute("SELECT presentation_id FROM slides WHERE id = ?",
                                     (target,)).fetchone() if is_int(target) else None
                if owner is None or owner[0] != pid:
                    raise HTTPException(422, "invalid_slide")
            if target != current:
                conn.execute("UPDATE presentations SET current_slide_id = ? WHERE id = ?",
                             (target, pid))
                current, changed = target, True
        if "results_visible" in data:
            visible = int(_flag(data, "results_visible"))
            if visible != row["results_visible"]:
                conn.execute("UPDATE presentations SET results_visible = ? WHERE id = ?",
                             (visible, pid))
                changed = True
        if "voting_open" in data:
            voting = int(_flag(data, "voting_open"))
            if current is not None:
                changed = conn.execute(
                    "UPDATE slides SET voting_open = ? WHERE id = ? AND voting_open != ?",
                    (voting, current, voting)).rowcount > 0 or changed
        if changed:
            store.bump(conn, pid)
        return live_payload(conn, get_presentation(conn, pid), request)


@router.get("/presentations/{pid}/live")
def live(pid: int, request: Request) -> dict[str, Any]:
    with db.reading() as conn:
        return live_payload(conn, get_presentation(conn, pid), request)


@router.get("/presentations/{pid}/results")
def results(pid: int) -> dict[str, Any]:
    with db.reading() as conn:
        pres = get_presentation(conn, pid)
        items = store.slides_of(conn, pid)
        grouped = responses_by_slide(conn, [item["id"] for item in items])
    return {"status": pres["status"],
            "slides": [{**store.admin_slide(item, len(grouped[item["id"]])),
                        "results": compute(item, grouped[item["id"]])} for item in items]}


@router.post("/responses/{rid}/hide")
def hide_response(rid: int, payload: Any = Body(None)) -> dict[str, Any]:
    data = body(payload)
    if "hidden" not in data:
        raise HTTPException(422, "invalid")
    hidden = int(_flag(data, "hidden"))
    with db.writing() as conn:
        row = conn.execute("SELECT s.type FROM responses r JOIN slides s ON s.id = r.slide_id "
                           "WHERE r.id = ?", (rid,)).fetchone()
        if row is None:
            raise HTTPException(404, "not_found")
        if row["type"] != "open_text":
            raise HTTPException(409, "wrong_type")
        conn.execute("UPDATE responses SET hidden = ? WHERE id = ?", (hidden, rid))
    return {"ok": True}


@router.post("/slides/{sid}/hidden-words")
def hidden_words(sid: int, payload: Any = Body(None)) -> dict[str, Any]:
    data = body(payload)
    word = data.get("word")
    key = word_key(word) if isinstance(word, str) else ""
    if not key or len(key) > LIMITS["word"]:
        raise HTTPException(422, "invalid_word")
    if "hidden" not in data:
        raise HTTPException(422, "invalid")
    hide = _flag(data, "hidden")
    with db.writing() as conn:
        item = get_slide(conn, sid)
        if item["type"] != "word_cloud":
            raise HTTPException(409, "wrong_type")
        words = set(item["settings"].get("hidden_words", []))
        if hide:
            words.add(key)
        else:
            words.discard(key)
        if len(words) > LIMITS["hidden_words"]:
            raise HTTPException(422, "invalid_word")
        settings = {**item["settings"], "hidden_words": sorted(words)}
        conn.execute("UPDATE slides SET settings = ? WHERE id = ?", (db.dumps(settings), sid))
        count = conn.execute("SELECT COUNT(*) FROM responses WHERE slide_id = ?",
                             (sid,)).fetchone()[0]
        return store.admin_slide(get_slide(conn, sid), count)
