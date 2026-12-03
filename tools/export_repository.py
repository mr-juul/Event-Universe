"""Build the folders for a manual GitHub upload (no Git needed) and check that nothing private is included.

What belongs in the repository is defined by the project's .gitignore (an allowlist); this tool applies the same
rules, then checks every file on its own: no SQLite database (recognised by content, whatever the name), no
environment, key or log file, no secret, no local user path, nothing over 1 MB. GitHub's "Upload files" page takes at
most 100 files at a time, so the upload is split into numbered batches; each batch is one commit.

  python tools/export_repository.py                         check only (exit code 1 if anything must not be uploaded)
  python tools/export_repository.py --out var/github_upload  check, then write MANIFEST.txt and the batch folders
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BATCH_LIMIT = 100
MAX_BYTES = 1_000_000
MANIFEST = "MANIFEST.txt"
REQUIRED = (".gitignore", ".env.example", "README.md", "pyproject.toml", "src/event_universe/__init__.py")
GROUPS = (("project-setup", "Project setup: README, configuration templates, data, tools and deployment templates"),
          ("source-code", "Source code: the event_universe package"),
          ("tests", "Tests"),
          ("documentation", "Documentation"))

# Checked independently of .gitignore, so a mistake in the ignore file cannot leak these.
FORBIDDEN = re.compile(r"(^|/)(var|backups?|__pycache__)/|\.(sqlite3?|db|db-wal|db-shm|bak|log|pem|key|pfx|p12)$"
                       r"|\.(sqlite3?|db)-(wal|shm|journal)$|(^|/)\.env($|\.(?!example$))|(^|/)id_(rsa|ed25519)")
SQLITE_HEADER = b"SQLite format 3\x00"
SECRETS = {
    "OpenAI API key": re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{40,}"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60,})"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    "Slack token": re.compile(r"\bxox[abprs]-[0-9A-Za-z-]{10,}"),
    "Stripe live key": re.compile(r"\b[sr]k_live_[0-9A-Za-z]{20,}"),
    "Cloudflare tunnel token": re.compile(r"\beyJhIjoi[A-Za-z0-9+/=_-]{50,}"),
    "JSON web token": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/=]{20}"),
}
USER_PATH = re.compile(r"\b[A-Za-z]:\\Users\\[^\\\s\"'<>*?|]+|(?<![\w.])/(?:home|Users)/[^/\s\"'<>]+/")
# Configuration templates must leave every credential empty (references such as ${{ github.token }} are fine).
TEMPLATE_SUFFIXES = (".env.example", ".cmd", ".bat", ".ps1", ".sh", ".service", ".yml", ".yaml")
CREDENTIAL = re.compile(r"^[ \t]*(?:set[ \t]+|export[ \t]+)?\"?([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)"
                        r"[A-Z0-9_]*)[ \t]*[=:][ \t]*[\"']?([^\s\"'#]*)", re.IGNORECASE | re.MULTILINE)


def load_rules(gitignore: Path) -> list[tuple[bool, bool, bool, re.Pattern]]:
    """The subset of gitignore syntax this project uses: comments, !negation, trailing / (directories only),
    leading or inner / (anchored to the root), *, ?, ** and [...]."""
    rules = []
    for raw in gitignore.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        line = line[1:] if negate else line
        dir_only = line.endswith("/")
        line = line.rstrip("/")
        anchored = "/" in line
        line = line.lstrip("/")
        rx, i = "", 0
        while i < len(line):
            if line.startswith("**/", i):
                rx, i = rx + "(?:.*/)?", i + 3
            elif line.startswith("/**", i) and i + 3 == len(line):
                rx, i = rx + "/.*", i + 3
            elif line[i] == "*":
                rx, i = rx + "[^/]*", i + 1
            elif line[i] == "?":
                rx, i = rx + "[^/]", i + 1
            elif line[i] == "[" and line.find("]", i) > i:
                end = line.find("]", i)
                rx, i = rx + line[i:end + 1], end + 1
            else:
                rx, i = rx + re.escape(line[i]), i + 1
        rules.append((negate, dir_only, anchored, re.compile(rx + r"\Z")))
    return rules


def ignored(rules, path: str, is_dir: bool) -> bool:
    """Last matching rule wins, as in Git."""
    result = False
    name = path.rsplit("/", 1)[-1]
    for negate, dir_only, anchored, rx in rules:
        if (not dir_only or is_dir) and rx.match(path if anchored else name):
            result = not negate
    return result


def candidates(root: Path, rules) -> list[str]:
    """Files Git would add, as root-relative POSIX paths. An ignored folder is never entered (Git cannot re-include
    a file below an excluded folder either); symbolic links are skipped."""
    found: list[str] = []

    def walk(folder: Path, prefix: str) -> None:
        for entry in sorted(folder.iterdir(), key=lambda p: p.name):
            rel = prefix + entry.name
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if not ignored(rules, rel, True):
                    walk(entry, rel + "/")
            elif not ignored(rules, rel, False):
                found.append(rel)

    walk(root, "")
    return found


def check(root: Path, files: list[str]) -> list[tuple[str, str]]:
    problems = [(name, "required file is missing") for name in REQUIRED if name not in files]
    for rel in files:
        data = (root / rel).read_bytes()
        if FORBIDDEN.search(rel):
            problems.append((rel, "never uploaded: database, environment, key, log or local-only folder"))
        if data.startswith(SQLITE_HEADER):
            problems.append((rel, "SQLite database"))
        if len(data) > MAX_BYTES:
            problems.append((rel, f"larger than {MAX_BYTES // 1_000_000} MB"))
        text = data.decode("utf-8", errors="ignore")
        problems += [(rel, f"looks like a {label}") for label, rx in SECRETS.items() if rx.search(text)]
        match = USER_PATH.search(text)
        if match:
            problems.append((rel, f"local user path {match.group(0)[:40]!r}"))
        if rel.endswith(TEMPLATE_SUFFIXES):
            problems += [(rel, f"{m.group(1)} has a value in a template") for m in CREDENTIAL.finditer(text)
                         if m.group(2) and m.group(2)[0] not in "$%<{"]
    return problems


def batches(files: list[str]) -> list[tuple[str, str, list[str]]]:
    """(folder name, commit message, files): grouped by purpose, at most BATCH_LIMIT files each."""
    def group(rel: str) -> str:
        top = rel.split("/", 1)[0] if "/" in rel else ""
        return {"src": "source-code", "tests": "tests", "docs": "documentation"}.get(top, "project-setup")

    out = []
    for key, message in GROUPS:
        members = [f for f in files if group(f) == key]
        chunks = [members[i:i + BATCH_LIMIT] for i in range(0, len(members), BATCH_LIMIT)]
        for n, chunk in enumerate(chunks, 1):
            suffix = f"-{n}" if len(chunks) > 1 else ""
            part = f" (part {n} of {len(chunks)})" if len(chunks) > 1 else ""
            out.append((f"{len(out) + 1:02d}-{key}{suffix}", message + part, chunk))
    return out


def write(root: Path, out: Path, files: list[str]) -> list[tuple[str, str, list[str]]]:
    out = out.resolve()
    inside = out == root or root in out.parents
    if inside and "var" not in out.relative_to(root).parts[:1]:
        raise ValueError("the upload folder must be outside the project or below var/")
    if out.exists() and any(out.iterdir()):
        if not (out / MANIFEST).is_file():
            raise ValueError(f"{out} is not empty and was not made by this tool; choose an empty folder")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    plan = batches(files)
    total = sum((root / f).stat().st_size for f in files)
    lines = ["Event Universe - GitHub upload manifest (approve this list before uploading)",
             f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. {len(files)} files, {total / 1e6:.1f} MB, "
             f"{len(plan)} batches. Check passed: no database, environment, key or log file, no secret, no local "
             "user path.", "",
             "Upload the batches in order: open the repository on GitHub > Add file > Upload files > drag the CONTENTS",
             "of one batch folder (not the folder itself) > use the commit message below > Commit changes.", ""]
    for name, message, chunk in plan:
        lines.append(f"== {name} ({len(chunk)} files) - commit message: {message}")
        for rel in chunk:
            data = (root / rel).read_bytes()
            target = out / name / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            lines.append(f"{len(data):>9}  {hashlib.sha256(data).hexdigest()[:12]}  {rel}")
        lines.append("")
    (out / MANIFEST).write_text("\n".join(lines), encoding="utf-8")
    return plan


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Check and export the files for a manual GitHub upload.")
    parser.add_argument("--out", type=Path, help="write MANIFEST.txt and the batch folders here (e.g. var/github_upload)")
    args = parser.parse_args(argv)
    files = candidates(root, load_rules(root / ".gitignore"))
    problems = check(root, files)
    for rel, why in problems:
        print(f"NOT OK  {rel}: {why}")
    tops: dict[str, int] = {}
    for rel in files:
        key = rel.split("/", 1)[0] + "/" if "/" in rel else "(root files)"
        tops[key] = tops.get(key, 0) + 1
    print(f"{len(files)} files: " + ", ".join(f"{k} {v}" for k, v in sorted(tops.items())))
    if problems:
        print(f"{len(problems)} problem(s): nothing was exported.")
        return 1
    if args.out:
        out = args.out if args.out.is_absolute() else root / args.out
        plan = write(root, out, files)
        print(f"Exported {len(plan)} batches to {out}; review {out / MANIFEST} before uploading.")
    else:
        print("Check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
