"""Consistent SQLite backups with a manifest, verification, retention and a guarded restore.

Backups use SQLite's online backup API (safe while the scheduler or the Control Center is running). Each copy gets
a ``.json`` manifest with its SHA-256, size, migration versions and row counts of key tables, so a copy can be
verified later and on another machine. Restore refuses unverifiable copies and copies made by newer code, takes a
safety backup of the current database first, and runs only while the scheduler lock is free."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import operations
from .db import MIGRATIONS_DIR, connect, iso, migration_status, utc_now

KEY_TABLES = ("events", "sites", "content_items", "editorial_decisions", "jobs", "audit_log", "ai_requests")


class BackupError(ValueError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in KEY_TABLES if t in names}


def _versions(conn: sqlite3.Connection) -> list[str]:
    try:
        return [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    except sqlite3.OperationalError:
        return []


def manifest_path(backup: Path) -> Path:
    return backup.with_suffix(".json")


def create(conn: sqlite3.Connection, folder: Path, *, label: str = "", clock: Callable[[], datetime] = utc_now) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stamp = clock().astimezone().strftime("%Y%m%d-%H%M%S")
    name = f"event_universe-{stamp}{'-' + label if label else ''}"
    path, n = folder / f"{name}.sqlite3", 1
    while path.exists():
        n += 1
        path = folder / f"{name}-{n}.sqlite3"
    target = sqlite3.connect(path)
    try:
        conn.backup(target)
        target.execute("PRAGMA journal_mode = DELETE")  # a single self-contained file
        check = target.execute("PRAGMA integrity_check").fetchone()[0]
        versions, counts = _versions(target), _counts(target)
    finally:
        target.close()
    if check != "ok":
        raise BackupError(f"backup {path.name} failed its integrity check: {check}")
    manifest = {"file": path.name, "created_at": iso(clock()), "label": label, "sha256": _sha256(path),
                "size_bytes": path.stat().st_size, "migrations": versions, "counts": counts}
    manifest_path(path).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return path


def verify(path: Path, migrations_dir: Path = MIGRATIONS_DIR) -> dict:
    """Integrity, checksum against the manifest, and whether this code can run the copy."""
    if not path.is_file():
        raise BackupError(f"no backup at {path}")
    problems = []
    manifest_file = manifest_path(path)
    manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else None
    if manifest is None:
        problems.append("no manifest (made before Phase 7.2 or copied without it)")
    elif manifest.get("sha256") != _sha256(path):
        problems.append("checksum does not match the manifest")
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        status = migration_status(conn, migrations_dir)
        counts = _counts(conn)
    finally:
        conn.close()
    if integrity != "ok":
        problems.append(f"integrity check: {integrity}")
    if status["unknown"]:
        problems.append(f"made by newer code (unknown migrations {', '.join(status['unknown'])})")
    if status["changed"]:
        problems.append(f"migration checksums differ: {', '.join(status['changed'])}")
    return {"file": path.name, "ok": not problems, "problems": problems, "integrity": integrity,
            "migrations": status["applied"], "pending_after_restore": status["pending"], "counts": counts,
            "manifest": manifest}


def listing(folder: Path) -> list[dict]:
    if not folder.exists():
        return []
    out = []
    for path in folder.glob("*.sqlite3"):
        manifest_file = manifest_path(path)
        manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else {}
        out.append({"file": path.name, "size_bytes": path.stat().st_size, "created_at": manifest.get("created_at"),
                    "label": manifest.get("label", ""), "manifest": bool(manifest),
                    "_order": (manifest.get("created_at") or "", path.stat().st_mtime)})
    out.sort(key=lambda entry: entry.pop("_order"), reverse=True)
    return out


def prune(folder: Path, keep: int) -> list[str]:
    """Delete all but the ``keep`` newest backups (and their manifests). Labelled safety copies count too."""
    if keep < 1:
        raise BackupError("keep at least one backup")
    removed = []
    for entry in listing(folder)[keep:]:
        path = folder / entry["file"]
        path.unlink()
        manifest_path(path).unlink(missing_ok=True)
        removed.append(entry["file"])
    return removed


def restore(source: Path, database: Path, folder: Path, *, lock_path: Path,
            clock: Callable[[], datetime] = utc_now) -> dict:
    """Replace the database contents with a verified backup. The current database is backed up first."""
    report = verify(source)
    if not report["ok"]:
        raise BackupError("refusing to restore: " + "; ".join(report["problems"]))
    try:
        with operations.single_instance(lock_path):
            live = connect(database)
            try:
                safety = create(live, folder, label="pre-restore", clock=clock)
                src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
                try:
                    src.backup(live)
                finally:
                    src.close()
                integrity = live.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                live.close()
    except operations.AlreadyRunning as exc:
        raise BackupError(f"the scheduler is running ({exc}); stop it before restoring") from None
    if integrity != "ok":
        raise BackupError(f"restored database failed its integrity check: {integrity}; the safety copy is "
                          f"{safety.name}")
    return {"restored_from": source.name, "safety_backup": safety.name, "integrity": integrity,
            "pending_migrations": report["pending_after_restore"]}
