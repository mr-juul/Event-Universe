"""Event Universe installer (started by INSTALLER.cmd; standard library only).

Creates or updates the database (var/event_universe.sqlite3), creates the first administrator for the Control
Center (or changes its password), puts an "Event Universe" shortcut on the desktop and offers to start the system.
Safe to run again: an existing database is migrated (with a backup first), never deleted.

  python tools/install.py                       interactive
  python tools/install.py --username NAME --password-stdin --no-shortcut --no-start    unattended
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from event_universe.web.auth import AuthError, check_password_policy  # noqa: E402


def cli(*args: str, stdin: str | None = None) -> dict | list:
    """Run `python -m event_universe ...` in the project folder and return its JSON output."""
    env = dict(os.environ, PYTHONPATH=str(SRC), PYTHONIOENCODING="utf-8")
    result = subprocess.run([sys.executable, "-m", "event_universe", *args], cwd=ROOT, env=env, input=stdin,
                            capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip() or f"exit code {result.returncode}")
    return json.loads(result.stdout)


def ask_password(username: str, from_stdin: bool) -> str:
    while True:
        if from_stdin:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            password = getpass.getpass("  Adgangskode (mindst 12 tegn, vises ikke mens du skriver): ")
        try:
            check_password_policy(password, username)
        except AuthError as exc:
            if from_stdin:
                raise SystemExit(f"FEJL: {exc}")
            print(f"  Adgangskoden er ikke god nok ({exc}). Proev igen.")
            continue
        if from_stdin or getpass.getpass("  Gentag adgangskoden: ") == password:
            return password
        print("  De to adgangskoder var ikke ens. Proev igen.")


def yes(question: str, default: bool = True) -> bool:
    answer = input(f"  {question} [{'J/n' if default else 'j/N'}]: ").strip().lower()
    return default if not answer else answer in ("j", "ja", "y", "yes")


def create_shortcut() -> Path | None:
    """Desktop shortcut to START.cmd (via Windows Script Host, so no PowerShell or extra package is needed)."""
    if os.name != "nt":
        return None
    desktop = Path(os.environ.get("USERPROFILE", "~")).expanduser() / "Desktop"
    onedrive = Path(os.environ.get("OneDrive", "")) / "Desktop" if os.environ.get("OneDrive") else None
    if onedrive and onedrive.is_dir() and not desktop.is_dir():
        desktop = onedrive
    if not desktop.is_dir():
        return None
    link = desktop / "Event Universe.lnk"
    script = "\n".join([
        'Set shell = CreateObject("WScript.Shell")',
        f'Set link = shell.CreateShortcut("{link}")',
        f'link.TargetPath = "{ROOT / "START.cmd"}"',
        f'link.WorkingDirectory = "{ROOT}"',
        'link.Description = "Start Event Universe"',
        'link.IconLocation = "%SystemRoot%\\System32\\SHELL32.dll,13"',
        "link.Save",
    ])
    with tempfile.NamedTemporaryFile("w", suffix=".vbs", delete=False, encoding="mbcs") as handle:
        handle.write(script)
    try:
        subprocess.run(["cscript", "//nologo", handle.name], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        pass
    finally:
        Path(handle.name).unlink(missing_ok=True)
    if link.exists():
        return link
    # Windows Script Host can be disabled by policy: a one-line batch file on the desktop works as well.
    fallback = desktop / "Event Universe.cmd"
    fallback.write_text(f'@chcp 65001 >nul\r\n@call "{ROOT / "START.cmd"}"\r\n', encoding="utf-8", newline="")
    return fallback


def download_newest(argv: list[str]) -> int | None:
    """Fetch the newest version from GitHub into this folder (var/ and .env are kept). When files changed, the
    installer is started again on the new code and its exit code returned; None means: carry on here."""
    from event_universe import update
    print("[0/3] Henter nyeste version fra GitHub ...")
    database = Path(os.environ.get("EVENT_UNIVERSE_DB") or ROOT / "var" / "event_universe.sqlite3")
    try:
        result = update.install(root=ROOT, database=database if database.is_file() else None,
                                backups=ROOT / "var" / "backups", run_installer=False)
    except update.UpdateError as exc:
        print(f"  ADVARSEL: {exc} Fortsaetter med filerne i mappen.")
        print()
        return None
    commit = result["commit"]
    if not result["updated"]:
        print(f"  OK: nyeste version er allerede her ({commit['sha'][:7]})")
        print()
        return None
    print(f"  OK: opdateret til {commit['sha'][:7]} ({result['files']} filer)")
    print(flush=True)
    return subprocess.call([sys.executable, str(ROOT / "tools" / "install.py"), *argv, "--no-download"], cwd=ROOT)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Danish messages never crash an old console code page
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="Install Event Universe on this machine.")
    parser.add_argument("--username", help="administrator user name (default: ask, suggest 'admin')")
    parser.add_argument("--password-stdin", action="store_true", help="read the password from standard input")
    parser.add_argument("--no-shortcut", action="store_true")
    parser.add_argument("--no-start", action="store_true")
    parser.add_argument("--update", action="store_true",
                        help="only update the database, house style and automatic runs (used by the Updates page)")
    parser.add_argument("--no-download", action="store_true", help="do not fetch the newest version from GitHub")
    args = parser.parse_args(argv)
    interactive = not args.password_stdin and not args.update

    print(f"  Mappe:  {ROOT}")
    print(f"  Python: {sys.version.split()[0]}")
    print()
    if not args.update and not args.no_download:
        restarted = download_newest(argv if argv is not None else sys.argv[1:])
        if restarted is not None:
            return restarted
    print("[1/3] Opretter / opdaterer databasen ...")
    try:
        migrated = cli("migrate", "apply")  # also when automatic migration is switched off (backs up first)
        result = cli("init")
    except RuntimeError as exc:
        print(f"  FEJL: {exc}")
        return 1
    applied = (migrated.get("applied") or []) + (result.get("applied_migrations") or [])
    print(f"  OK: {(ROOT / result['database']).resolve()}" + (f" ({len(applied)} migrationer koert)" if applied
                                                                else " (allerede opdateret)"))
    try:
        style = cli("site", "style", "--apply")
        cli("agents", "schedule", "--minutes", "30")
        cli("schedule", "ensure-defaults")
        cli("pipeline", "schedules")
        # The owner's choice: planned guides go into production by themselves (only with enough verified events).
        cli("limits", "set", "auto_commission_briefs", "1")
        cli("limits", "set", "max_concurrent_tasks", "4")  # four agents work at the same time
        # The owner's choice: the sites run without anyone approving events, articles, images or posts. Only set on
        # the first install, so switching it off in Orkestrering survives later updates.
        cli("limits", "set", "autopilot", "1", "--if-unset")
        cli("limits", "set", "auto_press_images", "1", "--if-unset")
        cli("ad-placements")  # more ad slots on sites that already run approved AdSense units
    except RuntimeError as exc:
        print(f"  ADVARSEL: husstil/agenter/koersler ikke sat op ({exc}); proev igen med INSTALLER.cmd")
    else:
        print(f"  OK: husstil (EventCPH-design) paa {style['sites']} site(s)"
              + (f", {len(style['changes'])} rettelse(r)" if style["changes"] else "")
              + "; agenter, hentning af events og redaktionelle planer koerer automatisk, mens systemet er startet")
    if args.update:
        return 0

    print()
    print("[2/3] Administrator til Control Center ...")
    users = {u["username"]: u for u in cli("web", "user", "list")}
    admins = [name for name, u in users.items() if u.get("role") == "admin" and not u.get("disabled")]
    if admins and interactive and not args.username:
        print(f"  Der findes allerede en administrator: {', '.join(admins)}")
        if not yes("Vil du aendre adgangskoden (eller oprette en ny administrator)?", default=False):
            username = None
        else:
            username = (input(f"  Brugernavn [{admins[0]}]: ").strip() or admins[0]).lower()
    else:
        username = (args.username or (input("  Brugernavn [admin]: ").strip() if interactive else "") or "admin").lower()
    if username:
        password = ask_password(username, args.password_stdin)
        try:
            if username in users:
                cli("web", "user", "passwd", username, stdin=password + "\n")
                print(f"  OK: adgangskoden for '{username}' er aendret")
            else:
                cli("web", "user", "add", username, "--role", "admin", "--display-name", "Administrator",
                    stdin=password + "\n")
                print(f"  OK: administrator '{username}' er oprettet")
        except RuntimeError as exc:
            print(f"  FEJL: {exc}")
            return 1

    print()
    print("[3/3] Genvej ...")
    link = None if args.no_shortcut else create_shortcut()
    print(f"  OK: {link}" if link else "  (ingen genvej oprettet; start med START.cmd i mappen)")

    print()
    print("  ==================================================")
    print("   Event Universe er installeret.")
    print("   Start: dobbeltklik paa 'Event Universe' paa skrivebordet (eller START.cmd).")
    print("   Control Center: http://127.0.0.1:8765/")
    print("   Websites:       http://<domaene>.localhost:8800/")
    print("   EventCPH live:  Control Center -> 'Gaa live' (5 trin)")
    print("  ==================================================")
    if interactive and not args.no_start and os.name == "nt" and yes("Start Event Universe nu?"):
        subprocess.Popen(["cmd", "/c", "start", "", str(ROOT / "START.cmd")], cwd=ROOT)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n  Afbrudt.")
        sys.exit(1)
