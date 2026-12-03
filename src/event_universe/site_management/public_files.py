"""Public Files (Site Management M1): robots.txt, ads.txt, domain verification files and security.txt, generated per
domain from central configuration, so nothing is edited by hand on a server.

Configuration kind ``files`` (global → groups → site, merged per key): ``robots.rules`` (path → disallow, allow or
none), ``ads_txt`` (on/off, extra validated lines, contact), ``verification`` (exact path → plain-text content) and
``security_txt`` (RFC 9116 fields). The sitemap is the engine's existing generator."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Mapping

from .common import EMAIL, HTTPS_URL, boolean, mapping, problem, secret_problems, text, unknown_keys

RULES = ("disallow", "allow", "none")
MANDATORY_RULES = {"/_preview": "disallow"}  # preview links are never crawled, whatever a scope says
_RULE_PATH = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]{0,199}$")
_VERIFY_PATH = re.compile(r"^/(\.well-known/)?[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.(html|txt)$")
RESERVED_PATHS = {"/robots.txt", "/ads.txt", "/app-ads.txt", "/sitemap.xml", "/.well-known/security.txt"}
_VERIFY_CONTENT = re.compile(r"^[\x20-\x7e\n]{1,500}$")
_ADS_RECORD = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}\s*,\s*[A-Za-z0-9._:-]{1,80}\s*,\s*(DIRECT|RESELLER)"
                         r"(\s*,\s*[a-z0-9]{1,40})?(\s*#.*)?$")
_ADS_VARIABLE = re.compile(r"^(contact|subdomain|inventorypartnerdomain|ownerdomain|managerdomain)=[^\s,#]{1,200}$",
                           re.I)
_LANGS = re.compile(r"^[a-z]{2}(-[A-Z]{2})?(, ?[a-z]{2}(-[A-Z]{2})?){0,4}$")

DEFAULTS: dict[str, Any] = {
    "robots": {"rules": {}},  # MANDATORY_RULES are always added by the generator
    "ads_txt": {"enabled": True, "extra_lines": [], "contact": ""},
    "verification": {},
    "security_txt": {"contact": [], "expires": "", "policy": "", "preferred_languages": ""},
}


def ads_line_ok(line: str) -> bool:
    line = line.strip()
    return bool(_ADS_RECORD.match(line) or _ADS_VARIABLE.match(line) or line.startswith("#"))


def validate(data: Any, *, today: date | None = None) -> list[dict]:
    if not isinstance(data, Mapping):
        return [problem("public files configuration must be a set of named values")]
    out = unknown_keys(data, DEFAULTS, "files")
    robots, found = mapping(data, "robots", "robots.txt")
    out += found + unknown_keys(robots, ("rules",), "robots.txt")
    rules, found = mapping(robots, "rules", "robots.txt rules")
    out += found
    if len(rules) > 50:
        out.append(problem("robots.txt: at most 50 rules"))
    for path, rule in rules.items():
        if not _RULE_PATH.match(str(path)):
            out.append(problem(f"robots.txt: {path!r} is not a site path"))
        elif rule not in RULES:
            out.append(problem(f"robots.txt: rule for {path} must be disallow, allow or none"))
        elif path in MANDATORY_RULES and rule != MANDATORY_RULES[path]:
            out.append(problem(f"robots.txt: {path} must stay disallowed (preview and test pages are never indexed)"))
    ads, found = mapping(data, "ads_txt", "ads.txt")
    out += found + unknown_keys(ads, DEFAULTS["ads_txt"], "ads.txt") + boolean(ads, "enabled", "ads.txt")
    lines = ads.get("extra_lines", [])
    if not isinstance(lines, list) or len(lines) > 50 or any(not isinstance(x, str) or len(x) > 300 for x in lines):
        out.append(problem("ads.txt: extra lines must be a list of at most 50 lines"))
    else:
        out += [problem(f"ads.txt: line {line!r} is not a valid record (domain, account id, DIRECT|RESELLER[, "
                        "certification id]) or variable") for line in lines if not ads_line_ok(line)]
    out += text(ads, "contact", "ads.txt contact", 200, pattern=re.compile(r"^(mailto:\S+@\S+|https://\S+)$"),
                pattern_text="must be mailto:… or https://…")
    files, found = mapping(data, "verification", "verification files")
    out += found
    if len(files) > 20:
        out.append(problem("verification files: at most 20"))
    for path, spec in files.items():
        where = f"verification file {path}"
        if not _VERIFY_PATH.match(str(path)) or path in RESERVED_PATHS:
            out.append(problem(f"{where}: path must be /name.html or /name.txt (optionally under /.well-known/) and "
                               "not a reserved file"))
            continue
        if not isinstance(spec, Mapping):
            out.append(problem(f"{where}: must have a content"))
            continue
        out += unknown_keys(spec, ("content", "purpose"), where) + text(spec, "purpose", f"{where}: purpose", 120)
        content = spec.get("content")
        if not isinstance(content, str) or not _VERIFY_CONTENT.match(content) or any(c in content for c in "<>\"'&"):
            out.append(problem(f"{where}: content must be 1-500 characters of plain text (no markup)"))
    sec, found = mapping(data, "security_txt", "security.txt")
    out += found + unknown_keys(sec, DEFAULTS["security_txt"], "security.txt")
    contacts = sec.get("contact", [])
    if not isinstance(contacts, list) or len(contacts) > 5 or any(
            not isinstance(c, str) or not (re.match(r"^mailto:", c) and EMAIL.match(c[7:]) or HTTPS_URL.match(c))
            for c in contacts):
        out.append(problem("security.txt: contacts must be up to five mailto: or https:// addresses"))
    expires = sec.get("expires", "")
    if expires:
        try:
            when = date.fromisoformat(expires)
        except (TypeError, ValueError):
            out.append(problem("security.txt: expiry must be a date (YYYY-MM-DD)"))
        else:
            today = today or date.today()
            if not today < when <= today + timedelta(days=366):
                out.append(problem("security.txt: expiry must be in the future and at most one year ahead"))
    out += text(sec, "policy", "security.txt policy", 300, pattern=HTTPS_URL, pattern_text="must be https://")
    out += text(sec, "preferred_languages", "security.txt languages", 40, pattern=_LANGS,
                pattern_text="must be language codes such as da, en")
    return out + secret_problems(data)


def site_problems(files: Mapping, *, today: date | None = None) -> list[dict]:
    out = []
    sec = files.get("security_txt") or {}
    if sec.get("contact") and not sec.get("expires"):
        out.append(problem("security.txt: an expiry date is required when a contact is given"))
    if sec.get("expires") and not sec.get("contact"):
        out.append(problem("security.txt: a contact is required", "warning"))
    if sec.get("expires"):
        try:
            if date.fromisoformat(sec["expires"]) <= (today or date.today()):
                out.append(problem("security.txt: expired; it is not served until renewed"))
        except ValueError:
            pass
    return out


# -- generated files -------------------------------------------------------------------------------------------------

def robots_txt(base_url: str, *, indexable: bool, rules: Mapping[str, str] | None = None,
               reason: str = "Shadow Mode: nothing is published yet, so nothing may be indexed.") -> str:
    """robots.txt for one site. Not indexable (Shadow Mode, staging, a site set to noindex): everything is
    disallowed. With the default rules the output is the engine's original file."""
    merged = {**{k: v for k, v in (rules or {}).items() if v in RULES}, **MANDATORY_RULES}
    lines = ["User-agent: *"]
    lines += ["Allow: /"] if indexable else [f"# {reason}", "Disallow: /"]
    for path in sorted(merged, key=lambda p: (p != "/_preview", p)):
        if merged[path] == "disallow":
            lines.append(f"Disallow: {path}")
        elif merged[path] == "allow" and indexable:
            lines.append(f"Allow: {path}")
    lines.append(f"Sitemap: {base_url}/sitemap.xml")
    return "\n".join(lines) + "\n"


def ads_txt(domain: str, records: list[str], files: Mapping) -> str | None:
    """The served ads.txt, or None (404) when it is switched off or has no record."""
    cfg = files.get("ads_txt") or {}
    extra = [line.strip() for line in cfg.get("extra_lines") or [] if ads_line_ok(line)]
    if not cfg.get("enabled", True) or not (records or [x for x in extra if not x.startswith("#")]):
        return None
    lines = [f"# ads.txt for {domain}", "# Generated by Event Universe from the approved partner configuration; "
             "change it in the Control Center, never on the server.", *records, *extra]
    if cfg.get("contact"):
        lines.append(f"contact={cfg['contact']}")
    return "\n".join(lines) + "\n"


def security_txt(base_url: str, files: Mapping, *, today: date) -> str | None:
    sec = files.get("security_txt") or {}
    if not sec.get("contact") or not sec.get("expires"):
        return None
    try:
        if date.fromisoformat(sec["expires"]) <= today:
            return None
    except ValueError:
        return None
    lines = [f"Contact: {c}" for c in sec["contact"]] + [f"Expires: {sec['expires']}T00:00:00.000Z"]
    if sec.get("preferred_languages"):
        lines.append(f"Preferred-Languages: {sec['preferred_languages']}")
    if sec.get("policy"):
        lines.append(f"Policy: {sec['policy']}")
    lines.append(f"Canonical: {base_url}/.well-known/security.txt")
    return "\n".join(lines) + "\n"


def verification_file(files: Mapping, path: str) -> tuple[str, str] | None:
    """(content, content type) for a configured verification path; None otherwise."""
    spec = (files.get("verification") or {}).get(path)
    if not isinstance(spec, Mapping) or not _VERIFY_PATH.match(path) or path in RESERVED_PATHS:
        return None
    content = spec.get("content")
    if not isinstance(content, str) or not _VERIFY_CONTENT.match(content) or any(c in content for c in "<>\"'&"):
        return None
    kind = "text/html; charset=utf-8" if path.endswith(".html") else "text/plain; charset=utf-8"
    return content if content.endswith("\n") else content + "\n", kind
