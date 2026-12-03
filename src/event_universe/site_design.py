"""House style for every site (Site Design agent): the EventCPH D2.1 editorial design (design 2.0) with the
EventCPH accent, the site's own name in the masthead and a tagline. ``audit`` reports what differs; ``apply`` fixes
it through ordinary versioned configuration revisions (audited, visible in Site configuration and reversible with
rollback), so a person can always see and undo what the agent did.

Rules (deterministic, idempotent; a second run changes nothing):
- the global scope uses design 2.0; a site- or group-scope design override that leaves the house style is cleared;
- the global brand carries the house accent unless an accent is already set there;
- a site whose own brand tokens fail the contrast rules loses those token overrides (it falls back to the house
  palette); a site's accent that passes the rules is kept, so a deliberate local colour survives;
- a site without its own wordmark gets its name as wordmark (``name`` and ``logo_text``), and a site without a
  tagline gets a neutral one with its city.
Nothing is published: Shadow Mode, preview and site activation work exactly as before."""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

from . import design_system as ds, design_tokens as dt
from .site_config import ConfigError, ConfigStore
from .sites import SiteRegistry

HOUSE_DESIGN = "2.0"
HOUSE_TOKENS = {"color.accent": "#234fdb"}  # EventCPH dev (D2.1) accent; every other token keeps its default
ACTOR = "agent:site-design"


def _active(store: ConfigStore, scope: str, kind: str) -> dict:
    row = store.active(scope, kind)
    return json.loads(row["data_json"]) if row else {}


def _images(conn: sqlite3.Connection, site_id: str, today: date) -> int:
    """Upcoming linked events of the site that have at least one approved image."""
    try:
        from .public import data
        events, _ = data.list_events(conn, site_id, today, listing_days=60, limit=200)
    except Exception:  # the read model needs the media tables; a report without the count is still useful
        return -1
    return sum(1 for ev in events if (ev.get("image") or {}).get("url"))


def audit(conn: sqlite3.Connection, *, today: date | None = None) -> dict:
    """What differs from the house style, per site (read-only)."""
    store = ConfigStore(conn)
    today = today or date.today()
    global_design = _active(store, "global", "design").get("version")
    global_tokens = (_active(store, "global", "brand").get("tokens") or {})
    sites = []
    for site in SiteRegistry(conn).list():
        design = store.effective(site.site_id, "design")
        brand = store.effective(site.site_id, "brand")["data"]
        settings = store.effective(site.site_id, "settings")["data"]
        findings = []
        if design["data"]["version"] != HOUSE_DESIGN:
            findings.append({"check": "design", "fix": True,
                             "detail": f"design {design['data']['version']} instead of the house style {HOUSE_DESIGN}"
                                       + (f" (set at {design['sources'].get('version')})"
                                          if design["sources"].get("version") else "")})
        palette = [p["message"] for p in dt.validate_palette(brand) if p["level"] == "error"]
        if palette:
            findings.append({"check": "palette", "fix": True, "detail": "; ".join(palette)[:300]})
        if not brand.get("logo_url") and brand.get("logo_text") in (None, "", ds.BASE_BRAND["logo_text"]):
            findings.append({"check": "wordmark", "fix": True,
                             "detail": f"no wordmark of its own (would show {ds.BASE_BRAND['logo_text']!r})"})
        if not (settings.get("tagline") or "").strip():
            findings.append({"check": "tagline", "fix": True, "detail": "no tagline"})
        images = _images(conn, site.site_id, today) if site.active else -1
        if 0 <= images < 3:
            findings.append({"check": "images", "fix": False,
                             "detail": f"{images} upcoming event(s) with an approved image: the front page uses "
                                       "typographic colour bands instead of photos until Image Research finds more"})
        sites.append({"site_id": site.site_id, "domain": site.domain, "name": site.name, "active": site.active,
                      "findings": findings, "images": images})
    return {"house_design": HOUSE_DESIGN, "house_tokens": HOUSE_TOKENS,
            "global": {"design": global_design, "accent": global_tokens.get("color.accent")},
            "sites": sites}


def _set(store: ConfigStore, scope: str, kind: str, data: dict, note: str) -> None:
    store.activate(store.draft(scope, kind, data, actor=ACTOR, note=note), actor=ACTOR)


def apply(conn: sqlite3.Connection, *, site_id: str | None = None, today: date | None = None) -> list[str]:
    """Bring every site (or one) onto the house style. Returns one line per change; empty when nothing changed."""
    store = ConfigStore(conn)
    changes: list[str] = []
    sites = [s for s in SiteRegistry(conn).list() if not site_id or s.site_id == site_id]
    # Site palettes first: a global change is validated against every site and must not fail on a local error.
    for site in sites:
        scope = f"site:{site.site_id}"
        own_brand = _active(store, scope, "brand")
        brand = store.effective(site.site_id, "brand")["data"]
        if any(p["level"] == "error" for p in dt.validate_palette(brand)) and own_brand.get("tokens"):
            _set(store, scope, "brand", {k: v for k, v in own_brand.items() if k != "tokens"},
                 "house style: token overrides failed the contrast rules")
            changes.append(f"{site.name or site.domain}: own colour tokens removed (contrast); uses the house palette")
    try:
        if _active(store, "global", "design").get("version") != HOUSE_DESIGN:
            _set(store, "global", "design", {"version": HOUSE_DESIGN}, "house style: EventCPH editorial design")
            changes.append(f"global: design {HOUSE_DESIGN} (house style)")
        global_brand = _active(store, "global", "brand")
        tokens = dict(global_brand.get("tokens") or {})
        missing = {k: v for k, v in HOUSE_TOKENS.items() if k not in tokens}
        if missing:
            _set(store, "global", "brand", {**global_brand, "tokens": {**tokens, **missing}},
                 "house style: EventCPH accent")
            changes.append("global: house accent " + ", ".join(f"{k} {v}" for k, v in missing.items()))
    except ConfigError as exc:
        changes.append(f"global: house style not applied ({exc})")
    for site in sites:
        scope = f"site:{site.site_id}"
        label = site.name or site.domain
        design = store.effective(site.site_id, "design")
        if design["data"]["version"] != HOUSE_DESIGN:
            source = design["sources"].get("version")
            if source and source != "global":
                try:
                    store.clear(source, "design", actor=ACTOR, note="house style: inherit the global design")
                    changes.append(f"{label}: design override at {source} removed (inherits {HOUSE_DESIGN})")
                except ConfigError as exc:
                    changes.append(f"{label}: design not changed ({exc})")
        own_brand = _active(store, scope, "brand")
        brand = store.effective(site.site_id, "brand")["data"]
        if not brand.get("logo_url") and brand.get("logo_text") in (None, "", ds.BASE_BRAND["logo_text"]):
            own_name = brand.get("name") not in (None, "", ds.BASE_BRAND["name"])
            name = (brand["name"] if own_name else site.name or site.domain)[:60]
            _set(store, scope, "brand", {**own_brand, "logo_text": name, **({} if own_name else {"name": name})},
                 "house style: the site's name as wordmark")
            changes.append(f"{label}: wordmark {name!r}")
        settings = store.effective(site.site_id, "settings")["data"]
        if not (settings.get("tagline") or "").strip():
            where = site.city or site.name or site.domain
            tagline = f"Koncerter, kultur og oplevelser i {where} og omegn."[:120]
            _set(store, scope, "settings", {**_active(store, scope, "settings"), "tagline": tagline},
                 "house style: tagline")
            changes.append(f"{label}: tagline {tagline!r}")
    return changes


def summary(report: dict) -> dict[str, Any]:
    open_fixes = sum(1 for s in report["sites"] for f in s["findings"] if f["fix"])
    advisories = [f"{s['name'] or s['domain']}: {f['detail']}" for s in report["sites"] for f in s["findings"]
                  if not f["fix"]]
    return {"sites": len(report["sites"]), "open_fixes": open_fixes, "advisories": advisories}
