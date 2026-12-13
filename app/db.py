"""SQLite storage: schema 2, the one-way migration from the legacy schema, connections."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "2"
# Tables of schema 1, dropped by the migration (children first).
LEGACY_TABLES = ("answers", "submissions", "participants", "questions", "events", "requests")
REQUEST_TTL = timedelta(days=2)

# AUTOINCREMENT: a deleted presentation's or slide's id is never handed out again, so a phone's
# per-slide answer (kept by id) cannot show up on a new slide.
TABLES = """
CREATE TABLE IF NOT EXISTS presentations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    languages TEXT NOT NULL DEFAULT 'en,rw',
    accent TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    current_slide_id INTEGER,
    results_visible INTEGER NOT NULL DEFAULT 1,
    v INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS slides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    presentation_id INTEGER NOT NULL REFERENCES presentations(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    type TEXT NOT NULL,
    text_en TEXT NOT NULL DEFAULT '',
    text_rw TEXT NOT NULL DEFAULT '',
    help_en TEXT NOT NULL DEFAULT '',
    help_rw TEXT NOT NULL DEFAULT '',
    options TEXT NOT NULL DEFAULT '[]',
    settings TEXT NOT NULL DEFAULT '{}',
    voting_open INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_slides_presentation ON slides(presentation_id, position);
CREATE TABLE IF NOT EXISTS responses (
    id INTEGER PRIMARY KEY,
    slide_id INTEGER NOT NULL REFERENCES slides(id) ON DELETE CASCADE,
    device TEXT NOT NULL,
    value TEXT NOT NULL,
    hidden INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (slide_id, device)
);
-- A device that handed in the test of a self-paced presentation. The score is worked out from
-- its answers each time, so a corrected answer key re-marks every submission.
CREATE TABLE IF NOT EXISTS handins (
    presentation_id INTEGER NOT NULL REFERENCES presentations(id) ON DELETE CASCADE,
    device TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (presentation_id, device)
);
CREATE TABLE IF NOT EXISTS requests (
    uuid TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
"""

_lock = threading.RLock()
_path: Path | None = None


def now() -> str:
    """UTC timestamp, ISO 8601 to the second, sortable as text."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def loads(text: str | None, default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        logger.warning("unreadable JSON in the database: %.40r", text)
        return default


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row[0] for row in rows}


def _migrate(conn: sqlite3.Connection) -> None:
    """Replace schema 1 (or an empty file) with schema 2. Runs as one transaction."""
    existing = _table_names(conn)
    counts = {name: conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
              for name in LEGACY_TABLES if name in existing}
    if counts:
        logger.warning("migrating to schema %s; dropping legacy tables with row counts %s",
                       SCHEMA_VERSION, counts)
    else:
        logger.info("creating a new database at schema %s", SCHEMA_VERSION)
    drops = "".join(f"DROP TABLE IF EXISTS {name};\n" for name in LEGACY_TABLES)
    script = (f"BEGIN IMMEDIATE;\n{drops}{TABLES}"
              "DELETE FROM meta WHERE key = 'seeded';\n"
              f"INSERT OR REPLACE INTO meta (key, value) VALUES ('schema', '{SCHEMA_VERSION}');\n"
              "COMMIT;")
    # The legacy rows hold personal data: overwrite the pages they free with zeros.
    conn.execute("PRAGMA secure_delete = ON")
    try:
        conn.executescript(script)
    except sqlite3.Error:
        if conn.in_transaction:
            conn.rollback()
        logger.exception("schema migration failed; the database was left unchanged")
        raise
    if not counts:
        return
    try:
        _scrub(conn)
    except sqlite3.Error:
        logger.exception("legacy tables were dropped but VACUUM failed; old rows may remain in "
                         "free pages until VACUUM is run on the database")


def _scrub(conn: sqlite3.Connection) -> None:
    """Rebuild the file and empty the WAL, so no copy of dropped rows is left on disk."""
    conn.execute("VACUUM")
    busy, frames, done = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if busy:
        logger.warning("WAL checkpoint after VACUUM was blocked by another connection "
                       "(%d of %d frames copied); the WAL was not emptied", done, frames)
    else:
        logger.info("database rebuilt and WAL emptied after dropping the legacy tables")


def _tidy_uploads(uploads: Path) -> None:
    """The photo folder of schema 1: remove it when empty, keep (and say so) when not."""
    try:
        if not uploads.is_dir():
            return
        if any(uploads.iterdir()):
            logger.warning("%s still holds files from the old version; it is no longer used and "
                           "was left in place", uploads)
            return
        uploads.rmdir()
    except OSError as exc:
        logger.warning("could not tidy the old folder %s (%s); left as it is", uploads, exc)
        return
    logger.info("removed the empty folder %s", uploads)


def init(path: Path, uploads: Path | None = None) -> None:
    """Open (or create) the database, migrate it to schema 2 and prune old request ids."""
    global _path
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        conn = sqlite3.connect(path, timeout=15, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
            if row is None or row[0] != SCHEMA_VERSION:
                _migrate(conn)
            else:
                conn.executescript(TABLES)
            _add_columns(conn)
            cutoff = (datetime.now(UTC) - REQUEST_TTL).strftime("%Y-%m-%dT%H:%M:%SZ")
            pruned = conn.execute("DELETE FROM requests WHERE created_at < ?", (cutoff,)).rowcount
            if pruned:
                logger.info("pruned %d request ids older than %s", pruned, REQUEST_TTL)
        finally:
            conn.close()
        _path = path
    if uploads is not None:
        _tidy_uploads(uploads)


def _add_columns(conn: sqlite3.Connection) -> None:
    """Columns added after schema 2 shipped; each ALTER runs once."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(presentations)")}
    if "mode" not in cols:
        conn.execute("ALTER TABLE presentations ADD COLUMN mode TEXT NOT NULL DEFAULT 'live'")
        logger.info("added presentations.mode")


def _open() -> sqlite3.Connection:
    if _path is None:
        raise RuntimeError("db.init() must run before the database is used")
    conn = sqlite3.connect(_path, timeout=15, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def reading() -> Iterator[sqlite3.Connection]:
    """A read-only snapshot (WAL readers never wait for the writer)."""
    conn = _open()
    try:
        conn.execute("BEGIN")
        yield conn
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()


@contextmanager
def writing() -> Iterator[sqlite3.Connection]:
    """One write transaction under the process-wide lock: commit on success, else roll back."""
    with _lock:
        conn = _open()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()
