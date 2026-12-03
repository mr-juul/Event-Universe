@echo off
rem Event Universe - online test website (staging). TEMPLATE, not used by anything automatically.
rem Copy it to C:\EventUniverse\run-staging.cmd on the hosting PC, adjust ROOT and start it from there.
rem Serves http://127.0.0.1:8800 only; Cloudflare Tunnel publishes it. See docs\STAGING_DEPLOYMENT.md.
rem The test website needs no credentials: never add any to this file.
setlocal
set ROOT=C:\EventUniverse
set EVENT_UNIVERSE_ENV=staging
set EVENT_UNIVERSE_DB=%ROOT%\data\staging.sqlite3
set EVENT_UNIVERSE_BACKUP_DIR=%ROOT%\backups
set EVENT_UNIVERSE_LOG_DIR=%ROOT%\log
set EVENT_UNIVERSE_SHADOW_MODE=1
set EVENT_UNIVERSE_AUTO_MIGRATE=0
set EVENT_UNIVERSE_AI_PROVIDER=none
set EVENT_UNIVERSE_AI_APPROVED=
set OPENAI_API_KEY=
set EVENT_UNIVERSE_GITHUB_TOKEN=
rem Defence in depth: should this ever run on the PC with the real database, that database is refused.
set EVENT_UNIVERSE_PROTECTED_DB=%USERPROFILE%\Documents\Event Universe\var\event_universe.sqlite3
set PYTHONPATH=%ROOT%\current\src
cd /d "%ROOT%\current"
python -m event_universe site serve --host 127.0.0.1 --port 8800
