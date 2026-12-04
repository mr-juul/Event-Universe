"""Start Event Universe (started by START.cmd; standard library only).

Runs the Control Center (http://127.0.0.1:8765/) and the local websites (http://<domain>.localhost:8800/) in this
window and opens the Control Center in the browser. Closing the window (or Ctrl+C) stops both.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROL_CENTER = ("127.0.0.1", 8765)
WEBSITES = ("127.0.0.1", 8800)
SCHEDULER_MINUTES = 5
RESTART_CODE = 75  # event_universe.update.RESTART_CODE


def scheduler_loop(stop: threading.Event, env: dict) -> None:
    """One scheduler cycle (ingestion and agent schedules that are due) every few minutes while the system runs.
    tools/scheduled_run.py holds a single-instance lock, so a Windows scheduled task can run alongside safely."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    delay = 60  # the first cycle a minute after start, then every SCHEDULER_MINUTES
    while not stop.wait(delay):
        delay = SCHEDULER_MINUTES * 60
        try:
            subprocess.run([sys.executable, str(ROOT / "tools" / "scheduled_run.py")], cwd=ROOT, env=env,
                           creationflags=flags, timeout=30 * 60)
        except (OSError, subprocess.SubprocessError):
            pass


def listening(address: tuple[str, int]) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(address) == 0


def main() -> int:
    restarted = "--restarted" in sys.argv[1:]
    url = f"http://{CONTROL_CENTER[0]}:{CONTROL_CENTER[1]}/"
    database = Path(os.environ.get("EVENT_UNIVERSE_DB") or ROOT / "var" / "event_universe.sqlite3")
    if not database.is_file():
        print("  Event Universe er ikke installeret endnu: dobbeltklik paa INSTALLER.cmd foerst.")
        return 1
    if listening(CONTROL_CENTER):
        print(f"  Event Universe koerer allerede. Aabner {url}")
        webbrowser.open(url)
        return 0

    # The Control Center may end with RESTART_CODE after an update from the Updates page; this window then starts
    # Event Universe again on the new code.
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8", EVENT_UNIVERSE_SUPERVISED="1")
    command = [sys.executable, "-m", "event_universe"]
    processes = [subprocess.Popen(command + ["web", "serve", "--port", str(CONTROL_CENTER[1])], cwd=ROOT, env=env)]
    if not listening(WEBSITES):
        processes.append(subprocess.Popen(command + ["site", "serve", "--port", str(WEBSITES[1])], cwd=ROOT, env=env))

    deadline = time.monotonic() + 30
    while not listening(CONTROL_CENTER):
        if processes[0].poll() is not None or time.monotonic() > deadline:
            print("\n  FEJL: Control Center kunne ikke starte (se beskeden ovenfor).")
            for process in processes:
                process.terminate()
            return 1
        time.sleep(0.3)

    print()
    print("  ==================================================")
    print(f"   Event Universe koerer:  {url}")
    print(f"   Websites:               http://<domaene>.localhost:{WEBSITES[1]}/")
    print("   Luk dette vindue (eller tryk Ctrl+C) for at stoppe.")
    print("  ==================================================")
    print()
    if not restarted:
        webbrowser.open(url)
    stop = threading.Event()
    threading.Thread(target=scheduler_loop, args=(stop, env), daemon=True).start()
    restart = False
    try:
        while processes[0].poll() is None:
            time.sleep(1)
        restart = processes[0].returncode == RESTART_CODE
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        for process in processes:
            if process.poll() is None:
                process.terminate()
    if restart:
        print("  Opdateret - genstarter Event Universe ...")
        deadline = time.monotonic() + 20
        while (listening(CONTROL_CENTER) or listening(WEBSITES)) and time.monotonic() < deadline:
            time.sleep(0.5)
        return subprocess.call([sys.executable, str(ROOT / "tools" / "launch.py"), "--restarted"], cwd=ROOT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
