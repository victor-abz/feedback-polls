"""Aggregated results per slide type (the same shape in `live` and `results`)."""

from __future__ import annotations

import logging
import sqlite3
from collections import Counter
from collections.abc import Iterable
from typing import Any

from . import db
from .slides import is_int, word_key

logger = logging.getLogger(__name__)

TOP_WORDS = 80
# Newest open-text answers sent to the screen and the admin page; `n` still counts them all.
OPEN_TEXT_ITEMS = 300


def _mean(counts: list[int], first: int) -> float | None:
    """The average, rounded half-up to one decimal, once: the browser shows it as is."""
    total = sum(counts)
    if not total:
        return None
    weighted = sum((first + i) * c for i, c in enumerate(counts))
    # Exact integer half-up (3.25 -> 3.3, 3.75 -> 3.8), unlike round() on a float.
    return (20 * weighted + total) // (2 * total) / 10


def _histogram(values: Iterable[Any], low: int, high: int) -> list[int]:
    counts = [0] * (high - low + 1)
    for value in values:
        if is_int(value) and low <= value <= high:
            counts[value - low] += 1
    return counts


def compute(slide: dict[str, Any], rows: list[sqlite3.Row]) -> dict[str, Any]:
    """Results for one slide from its response rows (id, value, hidden, updated_at)."""
    kind = slide["type"]
    values = [db.loads(row["value"], None) for row in rows]
    n = len(rows)
    if kind in ("single_choice", "multiple_choice"):
        tally: Counter[str] = Counter()
        for value in values:
            chosen = value if isinstance(value, list) else [value]
            tally.update(v for v in chosen if isinstance(v, str))
        return {"n": n, "options": [{"id": o["id"], "en": o["en"], "rw": o["rw"],
                                     "count": tally.get(o["id"], 0)} for o in slide["options"]]}
    if kind == "likert":
        counts = _histogram(values, 1, 5)
        total = sum(counts)
        # Half-up like the browser's Math.round (round() would give 12 for 12.5).
        agree = int(100 * (counts[3] + counts[4]) / total + 0.5) if total else None
        return {"n": n, "counts": counts, "mean": _mean(counts, 1), "agree_pct": agree}
    if kind == "star_rating":
        counts = _histogram(values, 1, 5)
        return {"n": n, "counts": counts, "mean": _mean(counts, 1)}
    if kind == "scale_10":
        counts = _histogram(values, 0, 10)
        return {"n": n, "counts": counts, "mean": _mean(counts, 0)}
    if kind == "word_cloud":
        return _words(slide, values, n)
    if kind == "open_text":
        ordered = sorted(rows, key=lambda r: (r["updated_at"], r["id"]), reverse=True)
        ordered = ordered[:OPEN_TEXT_ITEMS]
        return {"n": n, "items": [{"id": r["id"], "text": db.loads(r["value"], ""),
                                   "hidden": bool(r["hidden"]), "at": r["updated_at"]}
                                  for r in ordered]}
    logger.warning("results asked for unknown slide type %r", kind)
    return {"n": n}


def _words(slide: dict[str, Any], values: list[Any], n: int) -> dict[str, Any]:
    hidden = list(slide["settings"].get("hidden_words", []))
    blocked = set(hidden)
    tally: Counter[str] = Counter()
    for value in values:
        if not isinstance(value, list):
            continue
        keys = {word_key(w) for w in value if isinstance(w, str)} - {""}
        tally.update(keys - blocked)
    top = sorted(tally.items(), key=lambda item: (-item[1], item[0]))[:TOP_WORDS]
    return {"n": n, "words": [{"text": text, "count": count} for text, count in top],
            "hidden": hidden}


def responses_by_slide(conn: sqlite3.Connection, slide_ids: list[int]) -> dict[int, list[sqlite3.Row]]:
    """Response rows grouped by slide, for the given slides."""
    grouped: dict[int, list[sqlite3.Row]] = {sid: [] for sid in slide_ids}
    if not slide_ids:
        return grouped
    marks = ",".join("?" * len(slide_ids))
    rows = conn.execute(
        f"SELECT id, slide_id, value, hidden, updated_at FROM responses "
        f"WHERE slide_id IN ({marks}) ORDER BY id", slide_ids).fetchall()
    for row in rows:
        grouped[row["slide_id"]].append(row)
    return grouped
