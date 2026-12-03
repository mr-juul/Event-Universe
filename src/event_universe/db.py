from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

MIGRATIONS_DIR = Path(__file__).with_name("migrations")
_MIGRATION_NAME = re.compile(r"^\d{4}_[a-z0-9_]+$")


class MigrationError(RuntimeError):
    pass


class ProtectedDatabase(RuntimeError):
    """A connection to a database listed in EVENT_UNIVERSE_PROTECTED_DB was refused."""


def _protected(path: str | Path) -> bool:
    import os
    listed = [p for p in os.environ.get("EVENT_UNIVERSE_PROTECTED_DB", "").split(os.pathsep) if p.strip()]
    if not listed:
        return False
    target = Path(path).resolve()
    return any(Path(p.strip()).resolve() == target for p in listed)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("Timestamps must be timezone-aware")
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    in_memory = str(path) == ":memory:"
    if not in_memory:
        if _protected(path):
            raise ProtectedDatabase(f"{path} is protected (EVENT_UNIVERSE_PROTECTED_DB); use a test or demo database")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # Autocommit mode; all writes use transaction() explicitly.
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    if not in_memory:
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def migration_status(conn: sqlite3.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> dict:
    """Read-only comparison of the database with the migration files. ``unknown`` lists versions applied to the
    database that this code does not have (the database is newer than the code: do not run it)."""
    has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
                             ).fetchone()
    applied = {} if not has_table else {r[0]: r[1] for r in conn.execute(
        "SELECT version, checksum FROM schema_migrations")}
    files = {}
    for path in sorted(migrations_dir.glob("*.sql")):
        files[path.stem] = hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    pending = [v for v in files if v not in applied]
    changed = [v for v in files if v in applied and applied[v] != files[v]]
    unknown = sorted(v for v in applied if v not in files)
    return {"applied": sorted(applied), "pending": pending, "changed": changed, "unknown": unknown,
            "current": not pending and not changed and not unknown, "latest_file": max(files) if files else None}


def migrate(conn: sqlite3.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    applied = {row["version"]: row["checksum"] for row in conn.execute(
        "SELECT version, checksum FROM schema_migrations")}
    newly_applied = []
    for path in sorted(migrations_dir.glob("*.sql")):
        version = path.stem
        if not _MIGRATION_NAME.match(version):
            raise MigrationError(f"Invalid migration file name: {path.name}")
        sql = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        if version in applied:
            if applied[version] != checksum:
                raise MigrationError(f"Migration {version} changed after it was applied")
            continue
        script = (f"BEGIN IMMEDIATE;\n{sql}\n"
                  f"INSERT INTO schema_migrations(version, checksum, applied_at) "
                  f"VALUES ('{version}', '{checksum}', '{iso(utc_now())}');\nCOMMIT;")
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"Migration {version} failed: {exc}") from exc
        newly_applied.append(version)
    return newly_applied
