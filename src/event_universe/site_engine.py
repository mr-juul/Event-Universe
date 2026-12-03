"""Foundation of the shared website engine (Phase 8.0: resolution and rendering only; nothing is served publicly).

One engine renders every Event site: the request host selects the site in the registry, the site's effective
configuration supplies brand, design version, features and settings, the central database supplies the events
linked to that site, and the shared components render them. No site has its own code or database."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape
from typing import Any

from . import design_system as ds, site_management as sm
from .normalize import normalize_domain
from .site_config import ConfigStore
from .sites import Site, SiteRegistry


class SiteNotFound(LookupError):
    pass


@dataclass(frozen=True)
class SiteContext:
    site: Site
    brand: dict
    design_version: str
    features: dict
    settings: dict
    # Site Management M1 (central legal pages, advertising, public files, SEO); defaults when not given.
    legal: dict = field(default_factory=lambda: sm.defaults("legal"))
    ads: dict = field(default_factory=lambda: sm.defaults("ads"))
    files: dict = field(default_factory=lambda: sm.defaults("files"))
    seo: dict = field(default_factory=lambda: sm.defaults("seo"))
    social_image: str | None = None  # resolved per request by the engine (Media Engine rights check)

    @property
    def scope_selector(self) -> str:
        return f'.eu-site[data-site="{self.site.site_id}"]'


def host_to_domain(host: str) -> str:
    name = (host or "").strip().lower().rsplit("@", 1)[-1]
    if name.startswith("["):
        raise SiteNotFound("IP literals do not identify a site")
    name = name.split(":", 1)[0].rstrip(".")
    if name.startswith("www."):
        name = name[4:]
    try:
        return normalize_domain(name)
    except ValueError:
        raise SiteNotFound(f"invalid host {host!r}") from None


def context_for_site(conn: sqlite3.Connection, site: Site) -> SiteContext:
    store = ConfigStore(conn)
    effective, managed = store.effective_all(site.site_id), store.effective_managed(site.site_id)
    return SiteContext(site, effective["brand"]["data"], effective["design"]["data"]["version"],
                       effective["features"]["data"], effective["settings"]["data"],
                       **{kind: sm.safe(kind, managed[kind]["data"]) for kind in sm.MANAGED_KINDS})


def resolve_host(conn: sqlite3.Connection, host: str, *, include_inactive: bool = False) -> SiteContext:
    domain = host_to_domain(host)
    row = conn.execute("SELECT * FROM sites WHERE domain = ?", (domain,)).fetchone()
    if row is None or (not row["active"] and not include_inactive):
        raise SiteNotFound(f"no active site for {domain}")
    return context_for_site(conn, SiteRegistry(conn).get(row["site_id"]))


def events_for(conn: sqlite3.Connection, ctx: SiteContext, today: date, *, limit: int | None = None) -> list[dict]:
    """Upcoming events linked to the site, from the central database (one canonical record per event)."""
    until = today + timedelta(days=int(ctx.settings["listing_days"]))
    rows = conn.execute(
        "SELECT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.start_datetime, e.category, "
        "e.ticket_url, v.name AS venue FROM event_site_links l JOIN events e ON e.event_id = l.event_id "
        "LEFT JOIN venues v ON v.venue_id = e.venue_id WHERE l.site_id = ? AND l.active = 1 "
        "AND e.event_status NOT IN ('cancelled', 'archived', 'completed') AND substr(e.start_datetime, 1, 10) >= ? "
        "AND substr(e.start_datetime, 1, 10) <= ? ORDER BY e.start_datetime LIMIT ?",
        (ctx.site.site_id, today.isoformat(), until.isoformat(), limit or int(ctx.settings["page_size"])))
    return [{"event_id": r["event_id"], "title": r["title"], "category": r["category"], "ticket_url": r["ticket_url"],
             "venue": r["venue"] or "", "when": (r["start_datetime"] or "")[:16].replace("T", " ")} for r in rows]


def navigation(ctx: SiteContext) -> list[tuple[str, str]]:
    f = ctx.features
    items = [("Kalender", "/kalender", f["event_calendar"]), ("Weekend", "/weekend", f["weekend_guides"]),
             ("Artikler", "/artikler", f["editorial_articles"]), ("Kort", "/kort", f["map_view"]),
             ("Favoritter", "/favoritter", f["favorites"]), ("Nyhedsbrev", "/nyhedsbrev", f["newsletter"])]
    return [(text, href) for text, href, on in items if on]


def render_home(ctx: SiteContext, events: list[dict], articles: list[dict[str, Any]] | None = None) -> str:
    """Body fragment of a site's front page, scoped to the site so several brands can be shown side by side."""
    f = ctx.features
    categories = sorted({e["category"] for e in events if e.get("category")})
    parts = [f'<div class="eu-site" data-site="{escape(ctx.site.site_id)}" data-design="{escape(ctx.design_version)}">',
             ds.header(ctx.brand, navigation(ctx)), '<main class="eu-main">']
    if ctx.settings.get("tagline"):
        parts.append(f"<p>{escape(ctx.settings['tagline'])}</p>")
    if f["search"]:
        parts.append(ds.search_form())
    if f["category_filters"] and categories:
        parts.append(ds.filters(categories))
    if f["event_calendar"]:
        cards = "".join(ds.event_card(e, ctx.design_version) for e in events)
        parts.append(f'<h2>Kommende events</h2><div class="eu-grid">{cards or "<p>Ingen kommende events.</p>"}</div>')
    if f["event_details"] and events:
        parts.append(ds.event_detail(events[0], ticket_links=f["ticket_links"]))
    if f["editorial_articles"] and articles:
        parts.append("".join(ds.article_card(a) for a in articles))
    parts += ["</main>", ds.footer(ctx.brand, ctx.site.name or ctx.site.domain), "</div>"]
    return "".join(parts)
