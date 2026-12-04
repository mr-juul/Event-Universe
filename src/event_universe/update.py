"""Updates from GitHub (the main branch of mr-juul/Event-Universe), checked and installed from the Control Center.

Whether an update is available is decided by content, not by a version label: every file of the newest commit on
GitHub is compared with the file on this machine (git blob hashes, one API call for the whole tree). That also works
for installations made before the installed commit was recorded.

Installing: download the exact commit as a zip, check it, back up the database and the files that will be replaced
(var/backups), copy the new files in (var/ and .env are never touched), then run the installer's non-interactive
update step with the new code (database migrations, house style, automatic runs). When Event Universe was started
with START.cmd the Control Center then restarts itself on the new code."""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable

REPO = "mr-juul/Event-Universe"
BRANCH = "main"
API = f"https://api.github.com/repos/{REPO}"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/{{sha}}"
ROOT = Path(__file__).resolve().parents[2]
RECORD = Path("var") / "installed_version.json"
PROTECTED = ("var/", ".git/")
RESTART_CODE = 75            # START.cmd (tools/launch.py) restarts Event Universe on this exit code
SUPERVISED_ENV = "EVENT_UNIVERSE_SUPERVISED"
CACHE_SECONDS = 300
MAX_ZIP_BYTES = 50_000_000

Fetch = Callable[[str], bytes]
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


class UpdateError(Exception):
    pass


def _http(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "EventUniverse-Updater",
                                                   "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed GitHub hosts
            data = response.read(MAX_ZIP_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise UpdateError("GitHub afviser midlertidigt flere opslag (grænsen er 60 i timen). Prøv igen om lidt.") \
                from None
        raise UpdateError(f"GitHub svarede {exc.code}.") from None
    except (urllib.error.URLError, OSError) as exc:
        raise UpdateError(f"GitHub kunne ikke nås ({getattr(exc, 'reason', exc)}). Tjek internetforbindelsen.") \
            from None
    if len(data) > MAX_ZIP_BYTES:
        raise UpdateError("Svaret fra GitHub er for stort.")
    return data


def _json(url: str, fetch: Fetch):
    try:
        return json.loads(fetch(url).decode("utf-8"))
    except ValueError:
        raise UpdateError("GitHub svarede med noget uventet.") from None


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _protected(path: str) -> bool:
    return path == ".env" or path.startswith(PROTECTED)


def _safe(path: str) -> bool:
    pure = PurePosixPath(path)
    return bool(pure.parts) and not pure.is_absolute() and ".." not in pure.parts and ":" not in path \
        and "\\" not in path


def installed(root: Path = ROOT) -> dict | None:
    try:
        return json.loads((root / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _record(root: Path, commit: dict) -> None:
    path = root / RECORD
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**commit, "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                               indent=2, ensure_ascii=False), encoding="utf-8")


def _commit(raw: dict) -> dict:
    return {"sha": raw["sha"], "date": raw["commit"]["committer"]["date"],
            "message": (raw["commit"]["message"] or "").split("\n", 1)[0][:200]}


def check(*, root: Path = ROOT, fetch: Fetch = _http, refresh: bool = False, now: float | None = None) -> dict:
    """The state of this installation against GitHub. Cached for a few minutes (GitHub allows 60 lookups an hour
    without a key); ``refresh`` asks again."""
    now = time.monotonic() if now is None else now
    hit = _cache.get(str(root))
    if hit and not refresh and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    commits = [_commit(c) for c in _json(f"{API}/commits?sha={BRANCH}&per_page=15", fetch)]
    if not commits:
        raise UpdateError("Ingen versioner fundet på GitHub.")
    latest = commits[0]
    tree = _json(f"{API}/git/trees/{latest['sha']}?recursive=1", fetch)
    remote = {t["path"]: t["sha"] for t in tree.get("tree", []) if t.get("type") == "blob"}
    changed = []
    for path, sha in sorted(remote.items()):
        if _protected(path) or not _safe(path):
            continue
        local = root / path
        if not local.is_file() or blob_sha(local.read_bytes()) != sha:
            changed.append(path)
    record = installed(root)
    if not changed and (record or {}).get("sha") != latest["sha"]:
        _record(root, latest)  # the files match the newest version exactly: remember it
        record = installed(root)
    known = (record or {}).get("sha")
    newer = []
    for c in commits:
        if c["sha"] == known:
            break
        newer.append(c)
    result = {"latest": latest, "installed": record, "changed": changed, "up_to_date": not changed,
              "news": newer if changed else [], "recent": commits[:8], "repo": REPO,
              "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _cache[str(root)] = (now, result)
    return result


def _extract(data: bytes) -> dict[str, bytes]:
    """The files of a GitHub zip archive (its single top folder removed), checked."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UpdateError("Den hentede fil er ikke et gyldigt zip-arkiv; intet er ændret.") from None
    files = {}
    for info in archive.infolist():
        if info.is_dir():
            continue
        _, _, path = info.filename.partition("/")
        if not path or _protected(path):
            continue
        if not _safe(path):
            raise UpdateError(f"Arkivet indeholder en ugyldig sti ({info.filename}); intet er ændret.")
        files[path] = archive.read(info)
    for needed in ("src/event_universe/__init__.py", "tools/install.py", "START.cmd"):
        if needed not in files:
            raise UpdateError(f"Arkivet mangler {needed}; opdateringen er stoppet, intet er ændret.")
    return files


def install(*, root: Path = ROOT, database: Path | None = None, backups: Path | None = None, fetch: Fetch = _http,
            run_installer: bool = True) -> dict:
    """Download and install the newest version. A failed download or check raises UpdateError with nothing
    changed."""
    if not _lock.acquire(blocking=False):
        raise UpdateError("En opdatering kører allerede.")
    try:
        state = check(root=root, fetch=fetch, refresh=True)
        latest = state["latest"]
        if state["up_to_date"]:
            return {"updated": False, "commit": latest, "files": 0, "installer": ""}
        files = _extract(fetch(ZIP_URL.format(sha=latest["sha"])))
        changed = {p: d for p, d in files.items() if not (root / p).is_file() or (root / p).read_bytes() != d}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backups = backups or root / "var" / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        if database is not None and database.is_file():
            import sqlite3
            from . import backup
            conn = sqlite3.connect(database)
            try:
                backup.create(conn, backups, label="before-update")
            finally:
                conn.close()
        code_backup = backups / f"code-before-update-{stamp}.zip"
        with zipfile.ZipFile(code_backup, "w", zipfile.ZIP_DEFLATED) as old:
            for path in changed:
                if (root / path).is_file():
                    old.write(root / path, path)
        for path, data in changed.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".update-tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        _record(root, latest)
        _cache.pop(str(root), None)
        output = ""
        if run_installer:
            env = dict(os.environ, PYTHONPATH=str(root / "src"), PYTHONIOENCODING="utf-8")
            result = subprocess.run([sys.executable, str(root / "tools" / "install.py"), "--update"], cwd=root,
                                    env=env, capture_output=True, text=True, encoding="utf-8", timeout=15 * 60,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            output = (result.stdout + result.stderr).strip()
            if result.returncode != 0:
                raise UpdateError("Filerne er opdateret, men databaseopdateringen fejlede: "
                                  + (output.splitlines() or ["ukendt fejl"])[-1]
                                  + " – kør INSTALLER.cmd for at prøve igen.")
        return {"updated": True, "commit": latest, "files": len(changed), "installer": output,
                "code_backup": code_backup.name}
    finally:
        _lock.release()


def supervised() -> bool:
    """Started by START.cmd, which restarts Event Universe when the Control Center asks for it."""
    return os.environ.get(SUPERVISED_ENV) == "1"


def restart_soon(delay: float = 1.5) -> None:
    """End the Control Center process after the current response so START.cmd starts the new code."""
    threading.Timer(delay, lambda: os._exit(RESTART_CODE)).start()
