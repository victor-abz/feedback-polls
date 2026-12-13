"""Presentation queries, input checks and the JSON shapes shared by both APIs."""

from __future__ import annotations

import logging
import re
import secrets
import sqlite3
from typing import Any

from . import db
from .config import Settings
from .slides import LANGS, LIMITS, Invalid, is_quiz, is_right, parse, phone_view

logger = logging.getLogger(__name__)

CODE_RE = re.compile(r"^\d{6}$")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
STATUSES = ("open", "closed")
# live: phones follow the presenter's slide. self: each person goes through every slide alone.
MODES = ("live", "self")


# --- input checks ---------------------------------------------------------------------------

def clean_title(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > LIMITS["title"]:
        raise Invalid("invalid_title")
    return value.strip()


def clean_languages(value: Any) -> str:
    """["en","rw"] (or "en,rw") -> "en,rw": an ordered, non-empty subset of en/rw."""
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",")]
    if (not isinstance(value, list) or not value or len(set(value)) != len(value)
            or not all(lang in LANGS for lang in value)):
        raise Invalid("invalid_languages")
    return ",".join(value)


def clean_accent(value: Any) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not HEX_RE.match(value):
        raise Invalid("invalid_accent")
    return value.lower()


def clean_status(value: Any) -> str:
    if value not in STATUSES:
        raise Invalid("invalid_status")
    return str(value)


def clean_mode(value: Any) -> str:
    if value not in MODES:
        raise Invalid("invalid_mode")
    return str(value)


def languages(text: str) -> list[str]:
    return [lang for lang in text.split(",") if lang] or list(LANGS)


# --- queries --------------------------------------------------------------------------------

def by_code(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    if not CODE_RE.match(code):
        return None
    return conn.execute("SELECT * FROM presentations WHERE code = ?", (code,)).fetchone()


def by_id(conn: sqlite3.Connection, pid: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM presentations WHERE id = ?", (pid,)).fetchone()


def slides_of(conn: sqlite3.Connection, pid: int) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM slides WHERE presentation_id = ? ORDER BY position, id",
                        (pid,)).fetchall()
    return [parse(row) for row in rows]


def slide(conn: sqlite3.Connection, sid: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM slides WHERE id = ?", (sid,)).fetchone()
    return parse(row) if row else None


def response_counts(conn: sqlite3.Connection, pid: int) -> dict[int, int]:
    rows = conn.execute(
        "SELECT r.slide_id, COUNT(*) FROM responses r JOIN slides s ON s.id = r.slide_id "
        "WHERE s.presentation_id = ? GROUP BY r.slide_id", (pid,)).fetchall()
    return {row[0]: row[1] for row in rows}


def bump(conn: sqlite3.Connection, pid: int) -> None:
    """Phones must see this change: new version number."""
    conn.execute("UPDATE presentations SET v = v + 1, updated_at = ? WHERE id = ?",
                 (db.now(), pid))


def renumber(conn: sqlite3.Connection, pid: int) -> None:
    """Keep positions 1..n with no gaps, in the current order."""
    ids = [row[0] for row in conn.execute(
        "SELECT id FROM slides WHERE presentation_id = ? ORDER BY position, id", (pid,))]
    for position, sid in enumerate(ids, start=1):
        conn.execute("UPDATE slides SET position = ? WHERE id = ? AND position != ?",
                     (position, sid, position))


def new_code(conn: sqlite3.Connection) -> str:
    """6 random digits, first digit 1-9, unused."""
    for _ in range(200):
        code = str(100000 + secrets.randbelow(900000))
        if conn.execute("SELECT 1 FROM presentations WHERE code = ?", (code,)).fetchone() is None:
            return code
    raise RuntimeError("no free presentation code after 200 tries")


def insert_slide(conn: sqlite3.Connection, pid: int, position: int, data: dict[str, Any],
                 voting_open: bool = True) -> int:
    cur = conn.execute(
        "INSERT INTO slides (presentation_id, position, type, text_en, text_rw, help_en, help_rw,"
        " options, settings, voting_open) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (pid, position, data["type"], data["text"]["en"], data["text"]["rw"],
         data["help"]["en"], data["help"]["rw"], db.dumps(data["options"]),
         db.dumps(data["settings"]), int(voting_open)))
    return int(cur.lastrowid or 0)


# --- JSON shapes ----------------------------------------------------------------------------

def admin_slide(item: dict[str, Any], responses: int) -> dict[str, Any]:
    return {"id": item["id"], "position": item["position"], "type": item["type"],
            "text": item["text"], "help": item["help"], "options": item["options"],
            "settings": item["settings"], "voting_open": item["voting_open"],
            "responses": responses}


def presentation(conn: sqlite3.Connection, row: sqlite3.Row, settings: Settings) -> dict[str, Any]:
    counts = response_counts(conn, row["id"])
    return {"id": row["id"], "code": row["code"], "title": row["title"],
            "languages": languages(row["languages"]), "accent": row["accent"],
            "status": row["status"], "mode": row["mode"],
            "current_slide_id": row["current_slide_id"],
            "results_visible": bool(row["results_visible"]), "v": row["v"],
            "join_url": settings.join_url(row["code"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "slides": [admin_slide(s, counts.get(s["id"], 0)) for s in slides_of(conn, row["id"])]}


def summary(row: sqlite3.Row) -> dict[str, Any]:
    return {"code": row["code"], "title": row["title"], "languages": languages(row["languages"]),
            "accent": row["accent"], "status": row["status"]}


def current_slide(conn: sqlite3.Connection, row: sqlite3.Row) -> tuple[dict[str, Any] | None, int]:
    """(the slide on screen or None in the lobby, number of slides)."""
    total = conn.execute("SELECT COUNT(*) FROM slides WHERE presentation_id = ?",
                         (row["id"],)).fetchone()[0]
    sid = row["current_slide_id"]
    if sid is None:
        return None, total
    item = slide(conn, sid)
    if item is None or item["presentation_id"] != row["id"]:
        return None, total
    return item, total


def phone_state(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """The phone's whole view; `slide` is null in the lobby and when closed.

    A self-paced presentation sends every slide in `slides` instead of one current slide.
    """
    state: dict[str, Any] = {"v": row["v"], "status": row["status"], "mode": row["mode"],
                             "title": row["title"], "languages": languages(row["languages"]),
                             "accent": row["accent"], "slide": None}
    if row["status"] != "open":
        return state
    if row["mode"] == "self":
        items = slides_of(conn, row["id"])
        state["slides"] = [phone_view(s, s["position"], len(items)) for s in items]
        return state
    item, total = current_slide(conn, row)
    if item is not None:
        state["slide"] = phone_view(item, item["position"], total)
    return state


def submitted(conn: sqlite3.Connection, pid: int, device: str) -> bool:
    return conn.execute("SELECT 1 FROM handins WHERE presentation_id = ? AND device = ?",
                        (pid, device)).fetchone() is not None


def score(conn: sqlite3.Connection, pid: int, device: str) -> dict[str, Any]:
    """One device's test result, marked against the current answer keys."""
    quiz = [s for s in slides_of(conn, pid) if is_quiz(s)]
    answers = {r["slide_id"]: db.loads(r["value"], None) for r in conn.execute(
        "SELECT r.slide_id, r.value FROM responses r JOIN slides s ON s.id = r.slide_id "
        "WHERE s.presentation_id = ? AND r.device = ?", (pid, device))}
    items = [{"slide_id": s["id"], "answered": s["id"] in answers,
              "right": s["id"] in answers and is_right(s, answers[s["id"]])} for s in quiz]
    return {"correct": sum(1 for i in items if i["right"]), "total": len(quiz), "items": items}


def scores(conn: sqlite3.Connection, pid: int) -> dict[str, Any]:
    """Every submitted test's mark, for the organiser; no device ids leave the server."""
    quiz = [s for s in slides_of(conn, pid) if is_quiz(s)]
    devices = [r[0] for r in conn.execute(
        "SELECT device FROM handins WHERE presentation_id = ?", (pid,))]
    marks = [0] * len(devices)
    if quiz and devices:
        by_slide = {s["id"]: s for s in quiz}
        index = {d: i for i, d in enumerate(devices)}
        holes = ",".join("?" * len(by_slide))
        rows = conn.execute(f"SELECT r.slide_id, r.device, r.value FROM responses r JOIN "
                            f"handins u ON u.device = r.device AND u.presentation_id = ? "
                            f"WHERE r.slide_id IN ({holes})", (pid, *by_slide))
        for r in rows:
            if is_right(by_slide[r["slide_id"]], db.loads(r["value"], None)):
                marks[index[r["device"]]] += 1
    spread = [0] * (len(quiz) + 1)
    for m in marks:
        spread[m] += 1
    return {"total": len(quiz), "submitted": len(devices), "spread": spread,
            "average": round(sum(marks) / len(marks), 2) if marks else None}
