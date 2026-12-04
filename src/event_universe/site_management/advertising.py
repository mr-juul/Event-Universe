"""Advertising & Affiliates (Site Management M1): the central partner database, partner assignments per site, ad
placements per page type and the ads.txt records they produce.

Configuration kind ``ads`` (global → groups → site, merged per key): ``partners`` (the partner database, normally
set globally), ``assignments`` (which partners a site uses, with site-specific public identifiers) and
``placements`` (format, page type, position, priority, devices and the "Annonce" label). Formats are the ones of the
editorial ad slot (``public.editorial.AD_FORMATS``).

Nothing here loads an ad. ``runtime`` decides whether the public pages may load one (public/ads.py renders it):
only on a live site, from an approved partner with an integration (Google AdSense), with a documented consent
solution."""
from __future__ import annotations

import re
from typing import Any, Mapping

from .common import (DOMAIN, HTTPS_URL, SLUG, boolean, errors, mapping, problem, secret_problems, text,
                     unknown_keys)

CATEGORIES = {"advertising": "Advertising network", "affiliate": "Affiliate network"}
STATUSES = {"proposed": "Proposed (not used)", "approved": "Approved", "suspended": "Suspended",
            "retired": "Retired"}
RELATIONSHIPS = ("DIRECT", "RESELLER")
DEVICES = ("mobile", "tablet", "desktop")
# Presets only fill in the partner's public identity; account and publisher ids are always entered by the owner.
PRESETS: dict[str, dict[str, str]] = {
    "adsense": {"name": "Google AdSense", "category": "advertising", "seller_domain": "google.com",
                "relationship": "DIRECT", "certification_id": "f08c47fec0942fa0"},
    "tradedoubler": {"name": "Tradedoubler", "category": "affiliate"},
    "stay22": {"name": "Stay22", "category": "affiliate"},
}
# Account-id formats known for a seller domain (others: 1-80 visible characters).
PUBLISHER_FORMATS = {"google.com": (re.compile(r"^pub-[0-9]{16}$"), "must look like pub- followed by 16 digits")}
_PUBLISHER = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")
_CERT = re.compile(r"^[a-z0-9]{1,40}$")
_IDENT_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_IDENT_VALUE = re.compile(r"^[A-Za-z0-9._:@/-]{1,80}$")

PAGE_TYPES = {"home": "Front page", "listing": "Event listing", "event": "Event page", "article": "Article / guide"}
# (page type, position) -> formats that fit there (the D2.1 placement plan).
POSITIONS: dict[tuple[str, str], tuple[str, ...]] = {
    ("home", "after_spotlight"): ("billboard", "leaderboard"),
    ("home", "after_articles"): ("billboard", "leaderboard"),
    ("home", "in_agenda"): ("inline",),
    ("listing", "after_picks"): ("billboard", "leaderboard"),
    ("listing", "in_agenda"): ("inline",),
    ("listing", "aside"): ("halfpage", "rectangle"),
    ("event", "aside"): ("rectangle", "halfpage"),
    ("event", "after_body"): ("map", "inline", "rectangle"),
    ("event", "before_related"): ("billboard", "leaderboard"),
    ("article", "aside"): ("halfpage", "rectangle"),
    ("article", "in_body"): ("inline", "rectangle"),
    ("article", "before_gallery"): ("billboard", "leaderboard"),
}
LABEL = "Annonce"

DEFAULTS: dict[str, Any] = {"partners": {}, "assignments": {}, "placements": {}}


def formats() -> dict[str, tuple]:
    from ..public.editorial import AD_FORMATS
    return AD_FORMATS


# -- validation ------------------------------------------------------------------------------------------------------

def _partner(pid: str, p: Any, *, partial: bool) -> list[dict]:
    where = f"partner {pid}"
    if not isinstance(p, Mapping):
        return [problem(f"{where} must be a set of fields")]
    out = unknown_keys(p, ("name", "category", "status", "seller_domain", "seller_name", "publisher_id",
                           "relationship", "certification_id", "identifiers", "domain_requirements", "documentation",
                           "notes"), where)
    out += text(p, "name", f"{where}: name", 80, required=not partial)
    if ("category" in p or not partial) and p.get("category") not in CATEGORIES:
        out.append(problem(f"{where}: category must be one of {', '.join(CATEGORIES)}"))
    if ("status" in p or not partial) and p.get("status") not in STATUSES:
        out.append(problem(f"{where}: status must be one of {', '.join(STATUSES)}"))
    out += text(p, "seller_domain", f"{where}: seller domain", 120, pattern=DOMAIN,
                pattern_text="must be a domain such as google.com")
    out += text(p, "seller_name", f"{where}: seller name", 120)
    out += text(p, "certification_id", f"{where}: certification id", 40, pattern=_CERT,
                pattern_text="must be lowercase letters and digits")
    out += text(p, "domain_requirements", f"{where}: domain requirements", 500, single_line=False)
    out += text(p, "notes", f"{where}: notes", 500, single_line=False)
    out += text(p, "documentation", f"{where}: documentation", 300, pattern=HTTPS_URL,
                pattern_text="must be an https:// address")
    if "relationship" in p and p["relationship"] not in RELATIONSHIPS:
        out.append(problem(f"{where}: relationship must be DIRECT or RESELLER"))
    out += _publisher(p, where, p.get("seller_domain", ""))
    out += _identifiers(p, where)
    return out


def _publisher(data: Mapping, where: str, seller_domain: str) -> list[dict]:
    if "publisher_id" not in data or data["publisher_id"] == "":
        return []
    value = data["publisher_id"]
    if not isinstance(value, str) or not _PUBLISHER.match(value):
        return [problem(f"{where}: publisher id must be 1-80 letters, digits or . _ : -")]
    fmt = PUBLISHER_FORMATS.get(seller_domain)
    if fmt and not fmt[0].match(value):
        return [problem(f"{where}: publisher id {fmt[1]}")]
    return []


def _identifiers(data: Mapping, where: str) -> list[dict]:
    idents, out = mapping(data, "identifiers", f"{where}: identifiers")
    if len(idents) > 8:
        out.append(problem(f"{where}: at most 8 identifiers"))
    for key, value in idents.items():
        if not _IDENT_KEY.match(str(key)) or not isinstance(value, str) or not _IDENT_VALUE.match(value):
            out.append(problem(f"{where}: identifier {key!r} must be a short public id (letters, digits, . _ : @ / -)"))
    return out


def _assignment(pid: str, a: Any) -> list[dict]:
    where = f"assignment {pid}"
    if not isinstance(a, Mapping):
        return [problem(f"{where} must be a set of fields")]
    out = unknown_keys(a, ("enabled", "publisher_id", "identifiers", "ads_txt", "note"), where)
    out += boolean(a, "enabled", f"{where}: enabled") + boolean(a, "ads_txt", f"{where}: ads.txt")
    out += text(a, "note", f"{where}: note", 300)
    out += _identifiers(a, where)
    if "publisher_id" in a and a["publisher_id"] != "" and (not isinstance(a["publisher_id"], str)
                                                            or not _PUBLISHER.match(a["publisher_id"])):
        out.append(problem(f"{where}: publisher id must be 1-80 letters, digits or . _ : -"))
    return out


def _placement(key: str, pl: Any) -> list[dict]:
    where = f"placement {key}"
    if not isinstance(pl, Mapping):
        return [problem(f"{where} must be a set of fields")]
    out = unknown_keys(pl, ("page_type", "position", "format", "partner", "active", "priority", "devices", "label"),
                       where)
    page_type, position, fmt = pl.get("page_type"), pl.get("position"), pl.get("format")
    if page_type not in PAGE_TYPES:
        out.append(problem(f"{where}: page type must be one of {', '.join(PAGE_TYPES)}"))
    elif (page_type, position) not in POSITIONS:
        allowed = [pos for (pt, pos) in POSITIONS if pt == page_type]
        out.append(problem(f"{where}: position on {page_type} must be one of {', '.join(allowed)}"))
    elif fmt not in POSITIONS[(page_type, position)]:
        out.append(problem(f"{where}: format at {page_type}/{position} must be one of "
                           f"{', '.join(POSITIONS[(page_type, position)])}"))
    if fmt not in formats():
        out.append(problem(f"{where}: unknown ad format {fmt!r}"))
    out += boolean(pl, "active", f"{where}: active")
    priority = pl.get("priority", 100)
    if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 1000:
        out.append(problem(f"{where}: priority must be a whole number from 0 to 1000"))
    devices = pl.get("devices", list(DEVICES))
    if not isinstance(devices, list) or not devices or any(d not in DEVICES for d in devices) \
            or len(set(devices)) != len(devices):
        out.append(problem(f"{where}: devices must be one or more of {', '.join(DEVICES)}"))
    label = pl.get("label", LABEL)
    if not isinstance(label, str) or not label.startswith(LABEL) or len(label) > 60 or "\n" in label:
        out.append(problem(f"{where}: the label must start with \"{LABEL}\" (advertising must be recognisable)"))
    out += text(pl, "partner", f"{where}: partner", 40, pattern=SLUG, pattern_text="must be a partner id")
    return out


def validate(data: Any) -> list[dict]:
    """One revision on its own (overrides may be partial; a partner defined here must be complete unless it only
    changes fields of a partner defined in a wider scope, which is checked per site)."""
    if not isinstance(data, Mapping):
        return [problem("advertising configuration must be a set of named values")]
    out = unknown_keys(data, DEFAULTS, "advertising")
    for part, check in (("partners", lambda k, v: _partner(k, v, partial=True)), ("assignments", _assignment),
                        ("placements", _placement)):
        items, found = mapping(data, part, part)
        out += found
        if len(items) > 60:
            out.append(problem(f"{part}: at most 60 entries"))
        for key, value in items.items():
            if not SLUG.match(str(key)):
                out.append(problem(f"{part}: id {key!r} must be lowercase letters, digits and dashes"))
            out += check(str(key), value)
    return out + secret_problems(data)


def site_problems(ads: Mapping) -> list[dict]:
    """The merged configuration of one site."""
    out = []
    partners = ads.get("partners", {})
    for pid, p in partners.items():
        out += errors(_partner(pid, p, partial=False))
    for pid, a in ads.get("assignments", {}).items():
        if pid not in partners:
            out.append(problem(f"assignment {pid}: no such partner in the partner database"))
            continue
        p = partners[pid]
        if a.get("enabled") and p.get("status") != "approved":
            out.append(problem(f"assignment {pid}: {p.get('name', pid)} is {p.get('status')}; it is not used until "
                               "approved", "warning"))
        if a.get("enabled") and a.get("ads_txt"):
            if not p.get("seller_domain") or not (a.get("publisher_id") or p.get("publisher_id")):
                out.append(problem(f"assignment {pid}: ads.txt needs the partner's seller domain and a publisher id"))
            out += errors(_publisher({"publisher_id": a.get("publisher_id") or p.get("publisher_id", "")},
                                     f"assignment {pid}", p.get("seller_domain", "")))
    for key, pl in ads.get("placements", {}).items():
        pid = pl.get("partner")
        if pid and pid not in partners:
            out.append(problem(f"placement {key}: no such partner {pid!r}"))
        elif pid and pl.get("active") and not ads.get("assignments", {}).get(pid, {}).get("enabled"):
            out.append(problem(f"placement {key}: partner {pid} is not enabled for this site", "warning"))
    return out


# -- reading ---------------------------------------------------------------------------------------------------------

def active_partners(ads: Mapping, category: str | None = None) -> list[dict]:
    """Approved partners enabled for the site (id, name, category), in name order."""
    out = []
    for pid, a in ads.get("assignments", {}).items():
        p = ads.get("partners", {}).get(pid)
        if p and a.get("enabled") and p.get("status") == "approved" and (category is None
                                                                       or p.get("category") == category):
            out.append({"id": pid, "name": p.get("name", pid), "category": p.get("category")})
    return sorted(out, key=lambda x: x["name"].lower())


def ads_txt_records(ads: Mapping) -> tuple[list[str], list[str]]:
    """Authorised-seller records from approved partners enabled for the site with ads.txt on. Returns (records,
    problems); a partner with incomplete seller data is left out and reported, never guessed."""
    records, problems = [], []
    for pid, a in sorted(ads.get("assignments", {}).items()):
        p = ads.get("partners", {}).get(pid)
        if not p or not a.get("enabled") or not a.get("ads_txt"):
            continue
        if p.get("status") != "approved":
            problems.append(f"{p.get('name', pid)}: not approved, left out")
            continue
        publisher = a.get("publisher_id") or p.get("publisher_id") or ""
        domain = p.get("seller_domain") or ""
        if not domain or not publisher:
            problems.append(f"{p.get('name', pid)}: seller domain or publisher id missing, left out")
            continue
        if errors(_publisher({"publisher_id": publisher}, pid, domain)):
            problems.append(f"{p.get('name', pid)}: publisher id has the wrong format, left out")
            continue
        parts = [domain, publisher, p.get("relationship") or "DIRECT"]
        if p.get("certification_id"):
            parts.append(p["certification_id"])
        records.append(", ".join(parts))
    return records, problems


def plan(ads: Mapping, page_type: str) -> list[dict]:
    """Active placements of one page type in priority order (lower first). What would render if ads were allowed."""
    rows = [{"id": key, **pl} for key, pl in ads.get("placements", {}).items()
            if pl.get("page_type") == page_type and pl.get("active")]
    return sorted(rows, key=lambda r: (r.get("priority", 100), r["id"]))


def runtime(ads: Mapping, consent: Mapping, *, live: bool = False) -> dict:
    """Whether ads may load on a public page, and if not, what is still missing. Ads load only on a site the owner
    has put live, from an approved partner enabled for the site, with a documented consent solution (for AdSense in
    the EEA a Google-certified CMP with TCF v2.2). Only Google AdSense is integrated."""
    reasons = []
    if not live:
        reasons.append("the site is not live yet (ads load only on a live site)")
    if not (consent.get("solution") and consent.get("documentation")):
        reasons.append("no documented consent solution (CMP)")
    elif any(p["name"] == "Google AdSense" for p in active_partners(ads)) and not (
            consent.get("tcf_v2_2") and consent.get("google_certified")):
        reasons.append("Google AdSense in the EEA needs a Google-certified CMP with TCF v2.2")
    partners = active_partners(ads)
    if not partners:
        reasons.append("no approved partner enabled for the site")
    elif not any(p["id"] == "adsense" for p in partners):
        reasons.append("only Google AdSense can be loaded; the enabled partners have no integration")
    else:
        assignment = ads.get("assignments", {}).get("adsense", {})
        if not (assignment.get("publisher_id") or ads.get("partners", {}).get("adsense", {}).get("publisher_id")):
            reasons.append("Google AdSense has no publisher id for the site")
    return {"allowed": not reasons, "reasons": reasons}
