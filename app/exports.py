"""CSV export of every answer in a presentation (anonymous device labels only)."""

from __future__ import annotations

import csv
import io
import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from . import db, store
from .security import require_admin
from .slides import readable

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(require_admin)])

HEADER = ["slide", "type", "question_en", "question_rw", "device", "answer", "hidden",
          "answered_at"]
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe(value: Any) -> str:
    """Neutralise spreadsheet formulas: cells starting with = + - @ or a tab get a quote."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def responses_csv(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    pid = row["id"]
    langs = store.languages(row["languages"])
    items = {item["id"]: item for item in store.slides_of(conn, pid)}
    answers = conn.execute(
        "SELECT r.slide_id, r.device, r.value, r.hidden, r.created_at, r.updated_at, r.id "
        "FROM responses r JOIN slides s ON s.id = r.slide_id WHERE s.presentation_id = ? "
        "ORDER BY r.created_at, r.id", (pid,)).fetchall()
    labels: dict[str, str] = {}
    for answer in answers:
        labels.setdefault(answer["device"], f"d{len(labels) + 1}")
    ordered = sorted(answers, key=lambda a: (items[a["slide_id"]]["position"], a["created_at"],
                                             a["id"]))
    buf = io.StringIO()
    buf.write("\ufeff")  # BOM, so spreadsheet apps read UTF-8
    writer = csv.writer(buf)
    writer.writerow(HEADER)
    for answer in ordered:
        item = items[answer["slide_id"]]
        value = db.loads(answer["value"], None)
        writer.writerow([item["position"], item["type"], safe(item["text"]["en"]),
                         safe(item["text"]["rw"]), labels[answer["device"]],
                         safe(readable(item, value, langs)),
                         "yes" if answer["hidden"] else "no", answer["updated_at"]])
    return buf.getvalue()


def _download(pid: int) -> Response:
    with db.reading() as conn:
        row = store.by_id(conn, pid)
        if row is None:
            raise HTTPException(404, "not_found")
        text = responses_csv(conn, row)
    return Response(text.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             f'attachment; filename="feedback-{row["code"]}-responses.csv"',
                             "Cache-Control": "no-store"})


@router.get("/admin/presentations/{pid}/responses.csv")
def responses_download(pid: int) -> Response:
    return _download(pid)


@router.get("/admin/api/presentations/{pid}/responses.csv")
def responses_download_api(pid: int) -> Response:
    return _download(pid)
