"""Transactional schema upgrades with a recoverable pre-upgrade snapshot."""

import sqlite3
import time
import uuid
from contextlib import contextmanager, closing

SCHEMA_VERSION = 4


@contextmanager
def migration_lock(root, filename=".migration.lock", timeout=30):
    # A separate lock also serializes startup from the desktop and MCP processes.
    with (root / filename).open("a+b") as handle:
        handle.seek(0)
        if not handle.read(1):
            handle.write(b"0")
            handle.flush()
        deadline = time.monotonic() + timeout
        while True:
            try:
                handle.seek(0)
                if __import__("os").name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (OSError, BlockingIOError):
                if time.monotonic() > deadline:
                    raise ValueError(
                        "Database upgrade is busy; retry after the other instance closes."
                    )
                time.sleep(0.1)
        try:
            yield
        finally:
            handle.seek(0)
            if __import__("os").name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_UN)


def version(db):
    row = db.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()
    if row is None or not str(row[0]).isdigit():
        raise ValueError("Database schema version is missing or invalid.")
    current = int(row[0])
    if not 1 <= current <= SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported database schema {current}; supported maximum is {SCHEMA_VERSION}."
        )
    return current


def upgrade(db, root):
    current = version(db)
    if current == SCHEMA_VERSION:
        return
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise ValueError("Database validation failed; upgrade cancelled.")
    directory = root / "migration-backups"
    directory.mkdir(exist_ok=True)
    target = directory / f"schema-{current}-{uuid.uuid4().hex}.sqlite3"
    with closing(sqlite3.connect(target)) as backup:
        db.backup(backup)
    try:
        db.execute("BEGIN IMMEDIATE")
        if current == 1:
            db.execute("ALTER TABLE materials ADD COLUMN deleted_at TEXT")
            db.execute("CREATE INDEX material_deleted ON materials(deleted_at)")
            db.execute("UPDATE settings SET value='2' WHERE key='schema_version'")
        if current <= 2:
            db.execute(
                "CREATE TABLE assistant_sessions (id TEXT PRIMARY KEY, document TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE tool_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, tool TEXT NOT NULL, arguments TEXT NOT NULL, status TEXT NOT NULL, duration REAL NOT NULL DEFAULT 0, result_id TEXT, created_at TEXT NOT NULL)"
            )
            db.execute("UPDATE settings SET value='3' WHERE key='schema_version'")
        if current <= 3:
            db.execute(
                "CREATE TABLE job_submissions (idempotency_key TEXT PRIMARY KEY, request_hash TEXT NOT NULL, analysis_id TEXT NOT NULL UNIQUE, cancel_requested INTEGER NOT NULL DEFAULT 0)"
            )
            db.execute("UPDATE settings SET value='4' WHERE key='schema_version'")
        db.commit()
    except Exception:
        db.rollback()
        raise
