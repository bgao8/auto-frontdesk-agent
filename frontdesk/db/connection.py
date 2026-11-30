"""SQLite connection helpers."""

import sqlite3
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

from frontdesk import config


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Open the DB with rows as dicts-by-name and foreign keys enforced.

    isolation_level=None means autocommit: nothing is wrapped in a transaction
    unless you ask for one with `transaction(conn)`. That keeps it obvious which
    statements must succeed or fail together.
    """
    target = str(path if path is not None else config.DB_PATH)
    conn = sqlite3.connect(target, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if target != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    """All-or-nothing block.

    BEGIN IMMEDIATE takes the write lock up front, so a "check capacity, then
    insert" sequence can't interleave with another writer doing the same.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(files("frontdesk.db").joinpath("schema.sql").read_text())


def delete_db_files(path: str | Path | None = None) -> None:
    base = Path(path if path is not None else config.DB_PATH)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{base}{suffix}").unlink(missing_ok=True)
