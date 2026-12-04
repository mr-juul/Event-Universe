# Event Universe — setup guide

How to install Event Universe from a clean copy (GitHub download or checkout) and how to run it safely next to the
real database on the owner's machine. No Git, no packages and no administrator rights are needed.

## 1. Requirements

- Python 3.11 or newer (`python --version`). Standard library only; nothing to `pip install`.
- About 50 MB of disk for code and a new database. Windows, Linux or macOS.

## 2. Get the code

From GitHub (`mr-juul/Event-Universe`): **Code → Download ZIP**, then extract it to a folder of your choice. With Git:
`git clone`. Every command below runs from that folder; no command needs an absolute path.

## 3. First run on a new machine

On Windows, double-click **`INSTALLER.cmd`** (or run the one-line `install.ps1` command from the README): it installs
Python if needed, runs `init`, creates the administrator, puts an *Event Universe* shortcut on the desktop and
offers to start. **`START.cmd`** (the shortcut) starts the Control Center and the websites and opens the browser.
Unattended: `echo <password> | python tools/install.py --username admin --password-stdin --no-start`.

The same steps by hand (any operating system):

```powershell
$env:PYTHONPATH = "src"                       # Linux/macOS: export PYTHONPATH=src
python -m event_universe init                 # creates var/event_universe.sqlite3 with every migration
python -m event_universe web user add owner --role admin    # asks for a password
python -m event_universe web serve            # Control Center: http://127.0.0.1:8765/ (this machine only)
python -m event_universe site serve           # websites: http://<domain>.localhost:8800/ (this machine only)
python -m event_universe config               # shows the profile, database, auto_migrate and Shadow Mode
```

Settings are environment variables; `.env.example` lists all of them with safe defaults. The application never reads
a `.env` file. On Windows set lasting values with **Edit environment variables for your account** (or `setx NAME
value`) and open a new terminal afterwards; already open terminals and VS Code keep the old values until restarted.

## 4. Migrations on the owner's machine (real database)

Since Phase 9.0 the owner's Windows user has `EVENT_UNIVERSE_AUTO_MIGRATE=0`. With a pending migration every
command refuses to start, including `web serve`, `site serve` and the scheduled task, with
`N pending migration(s) (…); automatic migration is off, run migrate apply first`. `init` only creates new databases.
`INSTALLER.cmd` and **Configuration → Updates** run `migrate apply` themselves (with a backup first), so an update
never leaves the database behind.
The read-only commands `config`, `health` and `migrate status` and the `backup` commands still work.

State on 2026-11-16 (checked without opening the database, by comparing the stored migration checksums in the file):
migrations 0001–0013 applied and unchanged; **`0014_site_management` pending** (Site Management M1).

Procedure, when the owner decides to migrate:

1. **Stop everything that uses the database**: Control Center, website server and any open command. Leave the
   scheduled task disabled (`schtasks /Query /TN EventUniverse-Scheduler` shows `Disabled`). Task Manager must show
   no `python` process started from the project folder.
2. **Open a new terminal** in the project folder (so the user setting applies) and run `$env:PYTHONPATH = "src"`.
3. `python -m event_universe config` → `"auto_migrate": false`, `"shadow_mode": true`, database
   `var\event_universe.sqlite3`.
4. `python -m event_universe migrate status` → `"pending": ["0014_site_management"]`, `"changed": []`,
   `"unknown": []`. Anything else: stop and investigate.
5. **Safety copy**: `python -m event_universe backup create --label before-0014`, then
   `python -m event_universe backup verify <file name from the output>` → `"ok": true`.
6. **Rehearsal on the copy** (recommended): copy that backup file to a scratch folder, then
   `$env:EVENT_UNIVERSE_DB = "<scratch copy>"`, `python -m event_universe migrate apply`,
   `python -m event_universe health --deep`, `python -m event_universe site config eventcph.dk`;
   afterwards `Remove-Item Env:EVENT_UNIVERSE_DB` (back to the real database) and delete the scratch copy.
7. **Migrate**: `python -m event_universe migrate apply` → `"applied": ["0014_site_management"]` and a
   `pre-migration` backup name.
8. **Check**: `migrate status` → `"current": true`; `health --deep` → no failure; start the Control Center (Site
   Management opens) and `site serve` (the websites look as before: design 1.0, no new pages until something is
   approved and activated).
9. **Rollback** if needed: stop everything, `python -m event_universe backup restore <before-0014 file> --yes` (it
   keeps a pre-restore copy). The restored database has schema 0013, so this code version refuses to run against it
   until it is migrated again; run the previous code version (the release before Site Management M1) instead.

Keep `EVENT_UNIVERSE_AUTO_MIGRATE=0` afterwards: every future migration follows the same steps.

## 5. Troubleshooting

| Message | Meaning |
|---|---|
| `pending migration(s) … automatic migration is off` | Expected with a new code version: follow § 4 |
| `the database was migrated by newer code` | The code is older than the database: use the newer code, never an older copy |
| `… is protected (EVENT_UNIVERSE_PROTECTED_DB)` | The process was told never to open that database (tests, staging) |
| `Migration … changed after it was applied` | A migration file was edited: restore the file from the repository |
