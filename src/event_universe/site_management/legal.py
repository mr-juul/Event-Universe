"""Legal & Compliance (Site Management M1): central page templates with site variables, site-specific sections and
approved local overrides.

Configuration kind ``legal`` (global → groups → site): ``variables`` (company and data-controller details),
``consent`` (the consent solution), ``templates`` (one per page type: version, title, sections) and ``pages``
(enabled per site, extra site-specific sections, local overrides of template sections).

Rules: no legal text or fact is invented — there are no built-in texts, only empty outlines an editor can start
from, and a page whose variables are missing is never rendered (validation error). A template's text cannot change
without a new version. Changes need explicit approval before activation (site_config). Nothing here states that a
page is legally compliant; "ready" means complete, approved and active."""
from __future__ import annotations

import re
from html import escape
from typing import Any, Iterable, Mapping

from .common import EMAIL, HTTPS_URL, SLUG, boolean, errors, mapping, problem, secret_problems, text, unknown_keys

# page: (path, default title, required variables)
PAGES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "privacy": ("/privatlivspolitik", "Privatlivspolitik",
                ("company_name", "company_address", "controller_name", "controller_email")),
    "cookies": ("/cookiepolitik", "Cookiepolitik", ("consent_solution",)),
    "terms": ("/vilkaar", "Vilkår og betingelser", ("company_name",)),
    "affiliate": ("/affiliate-oplysning", "Affiliate-oplysning", ("affiliate_partners",)),
    "advertising": ("/annonceoplysning", "Annonceoplysning", ("ad_partners",)),
    "editorial": ("/redaktionel-politik", "Redaktionel politik", ()),
    "about": ("/om-os", "Om os", ()),
    "contact": ("/kontakt", "Kontakt", ("contact_email",)),
}
PAGE_LABELS = {"privacy": "Privacy policy", "cookies": "Cookie policy", "terms": "Terms and conditions",
               "affiliate": "Affiliate disclosure", "advertising": "Advertising disclosure",
               "editorial": "Editorial policy", "about": "About us", "contact": "Contact"}
LEGAL_PAGES = ("privacy", "cookies", "terms", "affiliate", "advertising")

# name: (label, where the value comes from)
VARIABLES: dict[str, tuple[str, str]] = {
    "site_name": ("Website name", "site registry"),
    "domain": ("Domain", "site registry"),
    "site_url": ("Website address", "site registry"),
    "city": ("City", "site registry"),
    "contact_email": ("Contact e-mail", "Local settings"),
    "company_name": ("Company name", "Legal variables"),
    "company_cvr": ("CVR number", "Legal variables"),
    "company_address": ("Company address", "Legal variables"),
    "controller_name": ("Data controller", "Legal variables"),
    "controller_email": ("Data controller e-mail", "Legal variables"),
    "consent_solution": ("Consent solution", "Legal consent"),
    "ad_partners": ("Advertising partners", "Advertising (approved, enabled)"),
    "affiliate_partners": ("Affiliate partners", "Advertising (approved, enabled)"),
}
EDITABLE = ("company_name", "company_cvr", "company_address", "controller_name", "controller_email")
_VAR = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$")
_CVR = re.compile(r"^[0-9]{8}$")

DEFAULTS: dict[str, Any] = {
    "variables": {k: "" for k in EDITABLE},
    "consent": {"solution": "", "tcf_v2_2": False, "google_certified": False, "documentation": ""},
    "templates": {}, "pages": {},
}

# Starting points for a new template: headings only, every text empty (the editor writes or pastes the approved
# wording; an empty section fails validation). Not legal advice and never published as is.
OUTLINES: dict[str, tuple[str, ...]] = {
    "privacy": ("Dataansvarlig", "Hvilke oplysninger behandler vi", "Formål og retsgrundlag", "Modtagere",
                "Opbevaring", "Dine rettigheder", "Klage"),
    "cookies": ("Hvad er cookies", "Hvilke cookies bruger vi", "Samtykke", "Sådan ændrer du dit samtykke"),
    "terms": ("Om websitet", "Brug af indholdet", "Ansvar", "Ændringer"),
    "affiliate": ("Affiliate-links", "Vores samarbejdspartnere", "Redaktionel uafhængighed"),
    "advertising": ("Annoncer på websitet", "Annoncepartnere", "Mærkning af annoncer"),
    "editorial": ("Kilder", "Kontrol af oplysninger", "Rettelser"),
    "about": ("Om websitet", "Hvem står bag"),
    "contact": ("Kontakt os",),
}


def slugify(text_: str) -> str:
    table = str.maketrans({"æ": "ae", "ø": "oe", "å": "aa", "Æ": "ae", "Ø": "oe", "Å": "aa"})
    slug = re.sub(r"[^a-z0-9]+", "-", text_.translate(table).lower()).strip("-")
    return slug[:40].strip("-") or "afsnit"


# -- validation ------------------------------------------------------------------------------------------------------

def _sections(items: Any, where: str) -> list[dict]:
    if not isinstance(items, list):
        return [problem(f"{where} must be a list of sections")]
    out, seen = [], set()
    if len(items) > 40:
        out.append(problem(f"{where}: at most 40 sections"))
    for i, s in enumerate(items, 1):
        if not isinstance(s, Mapping):
            out.append(problem(f"{where} section {i} must have a heading and a text"))
            continue
        out += unknown_keys(s, ("id", "heading", "text"), f"{where} section {i}")
        sid = s.get("id")
        if not isinstance(sid, str) or not SLUG.match(sid):
            out.append(problem(f"{where} section {i}: id must be lowercase letters, digits and dashes"))
        elif sid in seen:
            out.append(problem(f"{where}: section id {sid!r} is used twice"))
        seen.add(sid)
        out += text(s, "heading", f"{where} section {i}: heading", 120, required=True)
        out += text(s, "text", f"{where} section {i}: text", 6000, required=True, single_line=False)
        out += _variable_names(f"{s.get('heading', '')} {s.get('text', '')}", f"{where} section {i}")
    return out


def _variable_names(value: str, where: str) -> list[dict]:
    return [problem(f"{where}: unknown variable {{{{{name}}}}}") for name in _VAR.findall(value or "")
            if name not in VARIABLES]


def _template(page: str, t: Any) -> list[dict]:
    where = f"template {page}"
    if not isinstance(t, Mapping):
        return [problem(f"{where} must have a version, a title and sections")]
    out = unknown_keys(t, ("version", "title", "sections"), where)
    out += text(t, "version", f"{where}: version", 20, required=True, pattern=_VERSION,
                pattern_text="must be letters, digits, . _ - (e.g. 1 or 2026-11)")
    out += text(t, "title", f"{where}: title", 80)
    if "sections" not in t or not t.get("sections"):
        out.append(problem(f"{where}: at least one section is required"))
    else:
        out += _sections(t["sections"], where)
    return out


def _page(page: str, p: Any) -> list[dict]:
    where = f"page {page}"
    if not isinstance(p, Mapping):
        return [problem(f"{where} must be a set of fields")]
    out = unknown_keys(p, ("enabled", "extra_sections", "overrides"), where) + boolean(p, "enabled", f"{where}: enabled")
    if "extra_sections" in p:
        out += _sections(p["extra_sections"], f"{where} extra")
    overrides, found = mapping(p, "overrides", f"{where}: overrides")
    out += found
    for sid, o in overrides.items():
        if not SLUG.match(str(sid)) or not isinstance(o, Mapping):
            out.append(problem(f"{where}: override {sid!r} must name a section id and give a heading or text"))
            continue
        out += unknown_keys(o, ("heading", "text"), f"{where} override {sid}")
        out += text(o, "heading", f"{where} override {sid}: heading", 120)
        out += text(o, "text", f"{where} override {sid}: text", 6000, single_line=False)
        out += _variable_names(f"{o.get('heading', '')} {o.get('text', '')}", f"{where} override {sid}")
    return out


def validate(data: Any) -> list[dict]:
    if not isinstance(data, Mapping):
        return [problem("legal configuration must be a set of named values")]
    out = unknown_keys(data, DEFAULTS, "legal")
    variables, found = mapping(data, "variables", "variables")
    out += found + unknown_keys(variables, EDITABLE, "variables")
    out += text(variables, "company_name", "Company name", 120)
    out += text(variables, "company_cvr", "CVR number", 8, pattern=_CVR, pattern_text="must be 8 digits")
    out += text(variables, "company_address", "Company address", 200)
    out += text(variables, "controller_name", "Data controller", 120)
    out += text(variables, "controller_email", "Data controller e-mail", 120, pattern=EMAIL,
                pattern_text="is not an e-mail address")
    consent, found = mapping(data, "consent", "consent")
    out += found + unknown_keys(consent, DEFAULTS["consent"], "consent")
    out += text(consent, "solution", "Consent solution", 80)
    out += boolean(consent, "tcf_v2_2", "TCF v2.2") + boolean(consent, "google_certified", "Google-certified CMP")
    out += text(consent, "documentation", "Consent documentation", 300, pattern=HTTPS_URL,
                pattern_text="must be an https:// address")
    for part, check in (("templates", _template), ("pages", _page)):
        items, found = mapping(data, part, part)
        out += found
        for page, value in items.items():
            if page not in PAGES:
                out.append(problem(f"{part}: unknown page {page!r}"))
            else:
                out += check(page, value)
    return out + secret_problems(data)


def version_problems(history: Iterable[Mapping], data: Mapping) -> list[dict]:
    """A template version names exactly one text: changed sections need a new version. ``history`` are earlier
    (active or superseded) legal revisions of the same scope as parsed data."""
    out = []
    for page, t in (data.get("templates") or {}).items():
        if not isinstance(t, Mapping):
            continue
        for old in history:
            prev = (old.get("templates") or {}).get(page)
            if isinstance(prev, Mapping) and prev.get("version") == t.get("version") and (
                    prev.get("sections") != t.get("sections") or prev.get("title") != t.get("title")):
                out.append(problem(f"template {page}: version {t.get('version')} was already used for a different "
                                   "text; give the changed text a new version"))
                break
    return out


# -- variables and documents -----------------------------------------------------------------------------------------

def values(legal: Mapping, *, site, settings: Mapping, ads: Mapping) -> dict[str, str]:
    from .advertising import active_partners
    v = legal.get("variables") or {}
    consent = legal.get("consent") or {}
    return {
        "site_name": site.name or site.domain, "domain": site.domain, "site_url": f"https://{site.domain}",
        "city": site.city or "", "contact_email": settings.get("contact_email") or "",
        **{k: str(v.get(k) or "").strip() for k in EDITABLE},
        "consent_solution": str(consent.get("solution") or "").strip(),
        "ad_partners": ", ".join(p["name"] for p in active_partners(ads, "advertising")),
        "affiliate_partners": ", ".join(p["name"] for p in active_partners(ads, "affiliate")),
    }


def document(page: str, legal: Mapping, *, site, settings: Mapping, ads: Mapping) -> dict:
    """The final page for one site: template sections with local overrides, then the site's extra sections,
    variables filled in. ``problems`` lists what blocks publication (the page is then never rendered)."""
    path, default_title, required = PAGES[page]
    cfg = (legal.get("pages") or {}).get(page) or {}
    template = (legal.get("templates") or {}).get(page)
    doc = {"page": page, "path": path, "title": default_title, "version": None, "enabled": bool(cfg.get("enabled")),
           "sections": [], "problems": [], "variables": []}
    if not doc["enabled"]:
        doc["problems"].append("not enabled for this site")
        return doc
    if not isinstance(template, Mapping) or not template.get("sections"):
        doc["problems"].append("no template")
        return doc
    doc["title"] = template.get("title") or default_title
    doc["version"] = template.get("version")
    overrides = cfg.get("overrides") or {}
    ids = {s.get("id") for s in template["sections"]}
    for sid in overrides:
        if sid not in ids:
            doc["problems"].append(f"override of unknown section {sid!r}")
    raw = [{**s, **{k: v for k, v in overrides.get(s.get("id"), {}).items() if v}} for s in template["sections"]]
    raw += list(cfg.get("extra_sections") or [])
    vals = values(legal, site=site, settings=settings, ads=ads)
    used = set(required)
    for s in raw:
        used |= set(_VAR.findall(f"{s.get('heading', '')} {s.get('text', '')}"))
    doc["variables"] = sorted(used)
    for name in sorted(used):
        if name not in VARIABLES:
            doc["problems"].append(f"unknown variable {name}")
        elif not vals.get(name):
            doc["problems"].append(f"missing {VARIABLES[name][0]} ({name}, from {VARIABLES[name][1]})")
    fill = lambda value: _VAR.sub(lambda m: vals.get(m.group(1), ""), value or "")  # noqa: E731
    doc["title"] = fill(doc["title"])
    doc["sections"] = [{"id": s.get("id"), "heading": fill(s.get("heading")), "text": fill(s.get("text"))}
                       for s in raw]
    if any(not s["text"].strip() for s in doc["sections"]):
        doc["problems"].append("a section has no text")
    return doc


def site_problems(legal: Mapping, *, site, settings: Mapping, ads: Mapping) -> list[dict]:
    out = []
    for page in PAGES:
        doc = document(page, legal, site=site, settings=settings, ads=ads)
        if doc["enabled"]:
            out += [problem(f"{PAGE_LABELS[page]}: {p}") for p in doc["problems"]]
    return out


def available(legal: Mapping, *, site, settings: Mapping, ads: Mapping) -> list[dict]:
    """Pages that render on the site (enabled, complete), in the fixed footer order."""
    return [d for d in (document(p, legal, site=site, settings=settings, ads=ads) for p in PAGES)
            if d["enabled"] and not d["problems"]]


_URL = re.compile(r"https?://[^\s<>\"()]*[^\s<>\"().,;:!?']")


def _autolink(escaped: str) -> str:
    """Addresses written in a text ("aftale (https://...)") become links; the text is already escaped."""
    return _URL.sub(lambda m: f'<a href="{m.group(0)}" rel="noopener noreferrer">{m.group(0)}</a>', escaped)


def body_html(text_: str) -> str:
    """Plain text to HTML: blank lines separate paragraphs, lines starting with "- " form a list. Escaped; written
    web addresses become links."""
    out = []
    for block in re.split(r"\n\s*\n", (text_ or "").strip()):
        lines = [line.rstrip() for line in block.splitlines() if line.strip()]
        if lines and all(line.lstrip().startswith("- ") for line in lines):
            out.append("<ul>" + "".join(f"<li>{_autolink(escape(line.lstrip()[2:]))}</li>" for line in lines)
                       + "</ul>")
        elif lines:
            out.append("<p>" + "<br>".join(_autolink(escape(line)) for line in lines) + "</p>")
    return "".join(out)


def document_html(doc: Mapping, *, heading_level: int = 2) -> str:
    h = f"h{heading_level}"
    return "".join(f'<section id="{escape(s["id"] or "")}"><{h}>{escape(s["heading"])}</{h}>{body_html(s["text"])}'
                   "</section>" for s in doc["sections"])


def parse_sections(raw: str) -> list[dict]:
    """The editor's text format: "## Heading" starts a section, the lines below are its text."""
    sections, current = [], None
    for line in (raw or "").replace("\r\n", "\n").split("\n"):
        if line.startswith("## "):
            current = {"heading": line[3:].strip(), "text": ""}
            sections.append(current)
        elif current is not None:
            current["text"] += line + "\n"
        elif line.strip():
            raise ValueError("start the text with a heading line: ## Heading")
    seen: dict[str, int] = {}
    out = []
    for s in sections:
        sid = slugify(s["heading"])
        seen[sid] = seen.get(sid, 0) + 1
        out.append({"id": sid if seen[sid] == 1 else f"{sid}-{seen[sid]}"[:40], "heading": s["heading"],
                    "text": s["text"].strip()})
    return out


def format_sections(sections: Iterable[Mapping]) -> str:
    return "\n\n".join(f"## {s.get('heading', '')}\n{s.get('text', '')}".rstrip() for s in sections)


def usage(rows: Iterable[tuple[str, Mapping, Mapping]]) -> dict[tuple[str, str], list[dict]]:
    """Which sites use which template version: rows of (domain, effective legal data, sources)."""
    out: dict[tuple[str, str], list[dict]] = {}
    for domain, legal, sources in rows:
        for page, t in (legal.get("templates") or {}).items():
            if isinstance(t, Mapping) and t.get("version"):
                enabled = bool(((legal.get("pages") or {}).get(page) or {}).get("enabled"))
                out.setdefault((page, t["version"]), []).append(
                    {"domain": domain, "enabled": enabled,
                     "scope": sources.get(f"templates.{page}.version", "default")})
    return out


def has_errors(problems: list[dict]) -> bool:
    return bool(errors(problems))
