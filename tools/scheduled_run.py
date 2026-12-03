"""Entry point for the Windows scheduled task (run with pythonw.exe, no console).

Runs one Event Universe cycle against the local operational database:
var/event_universe.sqlite3 unless EVENT_UNIVERSE_DB is set. Shadow mode stays on, and an unattended run never
migrates: with a pending migration it stops with an error until the owner runs `migrate apply`.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.chdir(ROOT)
os.environ.setdefault("EVENT_UNIVERSE_DB", str(ROOT / "var" / "event_universe.sqlite3"))
os.environ.pop("EVENT_UNIVERSE_SHADOW_MODE", None)  # the scheduled task always runs in shadow mode
os.environ["EVENT_UNIVERSE_AUTO_MIGRATE"] = "0"

from event_universe.cli import main  # noqa: E402

if __name__ == "__main__":
    log = ROOT / "var" / "log" / "task-stdout.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists() and log.stat().st_size > 5_000_000:
        log.replace(log.with_suffix(".log.1"))
    with open(log, "a", encoding="utf-8") as stream:
        sys.stdout = sys.stderr = stream
        raise SystemExit(main(["run"]))
