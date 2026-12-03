# Event Universe — repository security

The private GitHub repository `event-universe` holds approved source code, tests, documentation, seed data and
inactive templates. Nothing that belongs to the running installation goes in.

## 1. What goes in (allowlist)

`.gitignore` is an allowlist: only these entries can be added, everything else in the project folder stays local.

| Entry | Contents |
|---|---|
| `README.md`, `pyproject.toml`, `.gitignore`, `.env.example` | Entry point, package metadata, upload rules, list of settings (no values that matter) |
| `src/` | Application code, migrations, CSS/JS/SVG assets |
| `tests/` | Offline tests and small HTML fixtures (excerpts of public listing pages) |
| `docs/` | Architecture, ADRs, guides, phase reports, `docs/reports/` (generated reports on public event data) |
| `data/` | `venues_seed.json` (public venue data), `agents/catalog.json` |
| `tools/` | Test runner, repository export, scheduled-run launcher, EventCPH baseline script |
| `deploy/` | Templates that run nothing by themselves (GitHub runs workflows only from `.github/workflows/`) |

## 2. What never goes in

| Never | Where it lives |
|---|---|
| Real database `event_universe.sqlite3` and its `-wal`/`-shm` files | `var/` |
| Backups (`backup_before_*.sqlite3`, `var/backups/`, pre-migration copies) | `var/` |
| Demo, simulation, load-test and shadow databases | `var/` |
| Logs (`var/log/`, `*.log`) and local helper scripts/outputs | `var/` |
| Password hashes, sessions, service tokens (all inside databases) | `var/` |
| `.env` files with values, API keys, tokens, private keys, Cloudflare tunnel tokens | nowhere in files; user environment or the service that needs them |
| Mockups and photos without approved rights, screenshots | `var/mockups/`, `var/*/screenshots/` |
| Personal data | not stored in the repository; docs were cleaned of local paths and account names (Phase 9.0) |

## 3. Upload without Git (manual)

```powershell
python tools/export_repository.py                         # check only; exit code 1 lists what is wrong
python tools/export_repository.py --out var/github_upload  # check, then write the upload folders
```

The tool applies `.gitignore`, then checks every file again on its own: SQLite content (whatever the file name),
forbidden names (databases, WAL/SHM, `.env`, keys, logs, `var/`), known secret formats (OpenAI, GitHub, Google,
Slack, Stripe, Cloudflare tunnel tokens, JWTs, private keys), local user paths, credentials with values in templates,
files over 1 MB. If anything is found, nothing is exported.

It writes `var/github_upload/MANIFEST.txt` (every file with size and SHA-256 prefix, per batch) and one folder per
batch of at most 100 files, GitHub's limit for one browser upload. Approve the manifest, then for each batch in
order: repository → **Add file → Upload files** → drag the *contents* of the batch folder → commit message from the
manifest → **Commit changes**. The browser upload ignores `.gitignore`: upload only from these folders, never from
the project folder.

## 4. Secrets

- The application keeps no secrets in configuration, the database or files. Components read a credential from the
  environment variable named in their profile at the moment of use; output shows only "present" or "missing".
- Site configuration refuses drafts that contain credentials (Site Management M1).
- The online test website needs no credentials at all. The Cloudflare tunnel token stays inside the `cloudflared`
  service on the host.
- If a secret was uploaded by mistake: **revoke it at the provider first**, then delete the file in GitHub. Deleting
  does not remove it from the history; if the history matters, delete and re-create the repository.

## 5. GitHub settings (owner)

- Visibility **Private**; two-factor authentication on the owner account; no collaborators until needed.
- No Actions secrets and no workflows in `.github/workflows/` (the agent workflow template stays inactive in
  `deploy/github/`).
- Enable secret scanning and push protection if the plan offers them for private repositories.
- Releases/tags mark the commits that may be deployed to the test environment (`docs/STAGING_DEPLOYMENT.md`).
