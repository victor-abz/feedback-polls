"""Schema 1 -> 2 migration in db.init: legacy tables dropped once, new data kept after that."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from tests.conftest import PASSWORD, make_settings

# The schema-1 DDL as it shipped (two personal-data column names shortened here).
LEGACY_DDL = """
CREATE TABLE events (id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, slug TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL, subtitle TEXT NOT NULL DEFAULT '', languages TEXT NOT NULL DEFAULT 'en,rw',
    accent TEXT NOT NULL DEFAULT '#2457c5', status TEXT NOT NULL DEFAULT 'open',
    template TEXT NOT NULL DEFAULT '', settings TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL);
CREATE TABLE questions (id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE, position INTEGER NOT NULL,
    type TEXT NOT NULL, key TEXT NOT NULL DEFAULT '', required INTEGER NOT NULL DEFAULT 0,
    text_en TEXT NOT NULL DEFAULT '', text_rw TEXT NOT NULL DEFAULT '',
    help_en TEXT NOT NULL DEFAULT '', help_rw TEXT NOT NULL DEFAULT '',
    options TEXT NOT NULL DEFAULT '[]', settings TEXT NOT NULL DEFAULT '{}');
CREATE INDEX ix_questions_event ON questions(event_id, position);
CREATE TABLE participants (id TEXT NOT NULL,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE, no INTEGER NOT NULL,
    full_name TEXT NOT NULL, org TEXT NOT NULL DEFAULT '', position TEXT NOT NULL DEFAULT '',
    sex TEXT NOT NULL DEFAULT '', area TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, PRIMARY KEY (event_id, id));
CREATE TABLE submissions (id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    respondent_id TEXT NOT NULL, kind TEXT NOT NULL, question_id INTEGER, no INTEGER NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE UNIQUE INDEX ux_form_once ON submissions(event_id, respondent_id) WHERE kind = 'form';
CREATE INDEX ix_submissions_event ON submissions(event_id, kind);
CREATE TABLE answers (submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL, value TEXT NOT NULL, PRIMARY KEY (submission_id, question_id));
CREATE TABLE requests (uuid TEXT PRIMARY KEY, event_id INTEGER NOT NULL, kind TEXT NOT NULL,
    created_at TEXT NOT NULL);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO events (id, code, slug, title, created_at)
    VALUES (1, '123456', 'old-slug', 'Old', '2025-01-01T00:00:00Z');
INSERT INTO questions (id, event_id, position, type) VALUES (1, 1, 1, 'rating');
INSERT INTO participants (id, event_id, no, full_name, created_at)
    VALUES ('p1', 1, 1, 'Someone', '2025-01-01T00:00:00Z');
INSERT INTO submissions (id, event_id, respondent_id, kind, no, created_at, updated_at)
    VALUES (1, 1, 'p1', 'form', 1, '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');
INSERT INTO answers (submission_id, question_id, value) VALUES (1, 1, '5');
INSERT INTO requests (uuid, event_id, kind, created_at)
    VALUES ('r1', 1, 'form', '2025-01-01T00:00:00Z');
INSERT INTO meta (key, value) VALUES ('seeded', '1');
"""

NEW_TABLES = {"meta", "presentations", "slides", "responses", "requests"}
LEGACY_ONLY = {"events", "questions", "participants", "submissions", "answers"}


def legacy_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(LEGACY_DDL)
    conn.close()


def inspect(path: Path) -> tuple[set[str], dict[str, str], list[str]]:
    conn = sqlite3.connect(path)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        columns = [r[1] for r in conn.execute("PRAGMA table_info(requests)")]
    finally:
        conn.close()
    return tables, meta, columns


def test_legacy_database_is_migrated_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "data" / "feedback.db"
    legacy_db(path)
    with caplog.at_level(logging.WARNING, logger="app.db"):
        db.init(path)
    assert "'events': 1" in caplog.text and "'participants': 1" in caplog.text
    tables, meta, columns = inspect(path)
    assert tables == NEW_TABLES and not tables & LEGACY_ONLY
    assert meta == {"schema": "2"} and columns == ["uuid", "created_at"]
    conn = sqlite3.connect(path)
    indexes = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'")}
    conn.close()
    assert indexes == {"ix_slides_presentation"}

    with db.writing() as conn:
        conn.execute("INSERT INTO presentations (code, title, created_at, updated_at)"
                     " VALUES ('654321', 'Kept', ?, ?)", (db.now(), db.now()))
        conn.execute("INSERT INTO requests (uuid, created_at) VALUES ('fresh', ?)", (db.now(),))
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.db"):
        db.init(path)
    assert "migrat" not in caplog.text
    tables, meta, _ = inspect(path)
    assert tables == NEW_TABLES and meta == {"schema": "2"}
    with db.reading() as conn:
        assert conn.execute("SELECT title FROM presentations").fetchall()[0][0] == "Kept"
        assert conn.execute("SELECT uuid FROM requests").fetchall()[0][0] == "fresh"


def test_new_database_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "fresh" / "feedback.db"
    db.init(path)
    tables, meta, _ = inspect(path)
    assert tables == NEW_TABLES and meta == {"schema": "2"}
    with db.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM presentations").fetchone()[0] == 0
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_old_request_ids_are_pruned(tmp_path: Path) -> None:
    path = tmp_path / "feedback.db"
    db.init(path)
    old = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.writing() as conn:
        conn.execute("INSERT INTO requests (uuid, created_at) VALUES ('old', ?), ('new', ?)",
                     (old, db.now()))
    db.init(path)
    with db.reading() as conn:
        assert [r[0] for r in conn.execute("SELECT uuid FROM requests")] == ["new"]


def test_empty_uploads_folder_is_removed(tmp_path: Path) -> None:
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    db.init(tmp_path / "feedback.db", uploads)
    assert not uploads.exists()
    db.init(tmp_path / "feedback.db", uploads)


def test_non_empty_uploads_folder_is_kept(tmp_path: Path,
                                          caplog: pytest.LogCaptureFixture) -> None:
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "old.jpg").write_bytes(b"\xff\xd8")
    with caplog.at_level(logging.WARNING, logger="app.db"):
        db.init(tmp_path / "feedback.db", uploads)
    assert (uploads / "old.jpg").is_file()
    assert "left in place" in caplog.text


def test_app_starts_on_a_legacy_data_dir(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    legacy_db(settings.db_path)
    (settings.data_dir / "uploads").mkdir()
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").status_code == 200
        old_code = client.get("/123456", follow_redirects=False)
        assert old_code.status_code == 303 and old_code.headers["location"] == "/?missing=123456"
        assert client.get("/api/p/123456").status_code == 404
        client.post("/admin/login", data={"password": PASSWORD})
        assert client.get("/admin/api/presentations").json() == []
    assert not (settings.data_dir / "uploads").exists()


MARKER_NAME = "ZZQX-LEGACY-MARKER"
MARKER_PHONE = "+250700999123"


def file_bytes(path: Path) -> bytes:
    """The database file plus its WAL, when there is one."""
    wal = path.with_name(path.name + "-wal")
    return path.read_bytes() + (wal.read_bytes() if wal.exists() else b"")


def assert_no_marker(path: Path) -> None:
    blob = file_bytes(path)
    assert MARKER_NAME.encode() not in blob and MARKER_PHONE.encode() not in blob


def test_dropped_personal_data_is_not_left_in_the_file(tmp_path: Path) -> None:
    path = tmp_path / "data" / "feedback.db"
    legacy_db(path)
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("INSERT INTO participants (id, event_id, no, full_name, phone, created_at)"
                     " VALUES ('p2', 1, 2, ?, ?, '2025-01-01T00:00:00Z')",
                     (MARKER_NAME, MARKER_PHONE))
    conn.close()
    assert MARKER_NAME.encode() in file_bytes(path)
    db.init(path)
    assert_no_marker(path)
    db.init(path)
    assert_no_marker(path)
    assert inspect(path)[0] == NEW_TABLES


def test_dropped_personal_data_is_not_left_in_the_wal(tmp_path: Path) -> None:
    """The old app ran in WAL mode: the rows may sit in WAL frames, with a connection open."""
    path = tmp_path / "feedback.db"
    legacy_db(path)
    other = sqlite3.connect(path)
    try:
        other.execute("PRAGMA journal_mode = WAL")
        other.execute("PRAGMA wal_autocheckpoint = 0")
        with other:
            other.execute("INSERT INTO participants (id, event_id, no, full_name, phone,"
                          " created_at) VALUES ('p2', 1, 2, ?, ?, '2025-01-01T00:00:00Z')",
                          (MARKER_NAME, MARKER_PHONE))
        assert MARKER_NAME.encode() in file_bytes(path)
        db.init(path)
        assert path.with_name("feedback.db-wal").exists()
        assert_no_marker(path)
    finally:
        other.close()
    assert_no_marker(path)


def test_a_normal_startup_does_not_vacuum(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(db, "_scrub", lambda conn: calls.append("scrub"))
    db.init(tmp_path / "feedback.db")
    db.init(tmp_path / "feedback.db")
    assert calls == []
    legacy_db(tmp_path / "old" / "feedback.db")
    db.init(tmp_path / "old" / "feedback.db")
    assert calls == ["scrub"]


def test_a_failed_vacuum_does_not_stop_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               caplog: pytest.LogCaptureFixture) -> None:
    def full(conn: sqlite3.Connection) -> None:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(db, "_scrub", full)
    path = tmp_path / "feedback.db"
    legacy_db(path)
    with caplog.at_level(logging.ERROR, logger="app.db"):
        db.init(path)
    assert "VACUUM" in caplog.text
    tables, meta, _ = inspect(path)
    assert tables == NEW_TABLES and meta == {"schema": "2"}


@pytest.mark.parametrize("method", ["iterdir", "rmdir"])
def test_an_unreadable_uploads_folder_does_not_stop_startup(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
        method: str) -> None:
    uploads = tmp_path / "uploads"
    uploads.mkdir()

    def refuse(self: Path, *args: object) -> None:
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, method, refuse)
    with caplog.at_level(logging.WARNING, logger="app.db"):
        db.init(tmp_path / "feedback.db", uploads)
    monkeypatch.undo()
    assert uploads.is_dir() and "could not tidy" in caplog.text
    assert inspect(tmp_path / "feedback.db")[1] == {"schema": "2"}
