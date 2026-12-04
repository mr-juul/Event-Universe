"""Web sources the agents find and look after: any site with schema.org event data or an iCal feed.

The Source Scout agent probes candidate websites (hosts of the official event pages of known events, plus a
seed list of Danish venues and culture houses) and activates a source when the site publishes upcoming events
inside a site's area. The Source Watch agent pauses sources that keep failing or have gone empty. Every source
keeps the normal ingestion rules: HTTPS only, robots.txt, at least 2 seconds between requests, a request budget.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from . import audit, geography
from .db import iso, transaction, utc_now
from .events import EventStore
from .sources.base import Fetcher, FetchError
from .sources.generic import (ICAL_TYPES, EVENT_PATH, GenericWebSource, WebSourceConfig, page_events, policy_for,
                              source_id_for)

SEEDS = Path(__file__).resolve().parents[2] / "data" / "source_seeds.json"
PROBE_PATHS = ("/", "/events", "/kalender", "/program", "/arrangementer", "/koncerter")
MIN_EVENTS = 2
PAUSE_AFTER_FAILURES = 4
RETRY_PROBE_DAYS = 30
INGEST_INTERVAL = timedelta(hours=12)
# Platforms that list other people's events: not an organiser's own page, and most forbid automated reading.
NOT_SOURCES = ("facebook.", "instagram.", "google.", "youtube.", "ticketmaster.", "billetto.", "eventbrite.",
               "tix.dk", "billetlugen.", "linktr.ee", "spotify.", "apple.", "x.com", "twitter.", "tiktok.",
               "wikipedia.", "eventcph.dk", "politiken.", "berlingske.", "goo.gl",
               "bit.ly", "mailchi", "outlook.", "microsoft.", "vimeo.", "linkedin.")
FetcherMaker = Callable[[GenericWebSource], Fetcher]


class WebSourceError(ValueError):
    pass


def host_of(url: str | None) -> str:
    return ((urlsplit(url or "").hostname or "").lower()).removeprefix("www.")


def _probe_fetcher(conn: sqlite3.Connection) -> FetcherMaker:
    from .sources.http import HttpFetcher

    def make(source: GenericWebSource) -> Fetcher:
        accept = source.accept_types or frozenset({"text/html", "application/xhtml+xml"})
        return HttpFetcher(conn, source.info.source_id, source.policy, cache=False, attempts=1, timeout=8.0,
                           accept_types=accept)
    return make


def in_some_area(conn: sqlite3.Connection, lat: float | None, lon: float | None, city: str | None) -> bool:
    from .placement import _sites_for_point
    sites = list(conn.execute("SELECT * FROM sites"))
    if lat is not None and lon is not None:
        return bool(_sites_for_point(sites, lat, lon))
    town = geography.find_town(city)
    return bool(town and _sites_for_point(sites, town["lat"], town["lon"]))


def canonical_url(url: str, timeout: float = 8.0) -> str:
    """Where an address ends up after redirects (www → bare domain, http → https), so the source's allowlist
    is for the host that actually serves the pages. Only the address is used; nothing is stored."""
    from urllib.request import Request, urlopen
    from .agents.web import PageReader
    from .sources.http import USER_AGENT
    reader = PageReader()
    reader.check_url(url)  # public HTTPS hosts only (raises WebError)
    try:
        with urlopen(Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}), timeout=timeout) as r:
            final = urlsplit(r.geturl())
    except Exception:  # noqa: BLE001 - unreachable sites are reported by the probe itself
        return url
    if final.scheme != "https" or not final.hostname:
        return url
    result = f"https://{final.hostname}{final.path or '/'}"
    reader.check_url(result)
    return result


def probe(conn: sqlite3.Connection, url: str, *, fetchers: FetcherMaker | None = None, city: str | None = None,
          today: date | None = None, max_requests: int = 10, resolve: Callable[[str], str] | None = None
          ) -> dict[str, Any]:
    """Read one address the way the source would and report what it finds. Stores nothing."""
    today = today or utc_now().date()
    try:
        if fetchers is None:
            fetchers = _probe_fetcher(conn)
            url = (resolve or canonical_url)(url)
        elif resolve is not None:
            url = resolve(url)
    except Exception as exc:  # noqa: BLE001 - WebError for private/invalid hosts
        return {"url": url, "method": None, "events": [], "in_area": 0, "error": str(exc), "listing_links": []}
    try:
        policy_for(url)
    except ValueError as exc:
        return {"url": url, "method": None, "events": [], "in_area": 0, "error": str(exc), "listing_links": []}
    host = urlsplit(url).hostname or ""
    config = WebSourceConfig(source_id_for(url), host_of(url), url, "jsonld", city)
    source = GenericWebSource(config, today=today)
    source.policy = policy_for(url, max_requests)
    listing_links: list[str] = []
    feeds: list[str] = []
    error = ""
    try:
        fetcher = fetchers(source)
        page = fetcher.get(url)
        found, links, feeds = page_events(page.text, url, config, host)
        listing_links = [l for l in links if EVENT_PATH.search(urlsplit(l).path)
                         and urlsplit(l).path.strip("/").count("/") == 0]
        discovery = source.discover(fetcher) if len(found) < 3 else None
        events = discovery.events if discovery else [e for e in found
                                                     if (e.end_datetime or e.start_datetime)[:10] >= today.isoformat()]
        method, start = "jsonld", url
    except FetchError as exc:
        events, method, start, error = [], None, url, str(exc)
    if not events and feeds:
        feed = feeds[0]
        try:
            ical = GenericWebSource(WebSourceConfig(source_id_for(feed), host_of(feed), feed, "ical", city), today=today)
            ical.policy = policy_for(feed, 4)
            events, method, start, error = ical.discover(fetchers(ical)).events, "ical", feed, ""
        except (FetchError, ValueError) as exc:
            error = error or str(exc)
    in_area = sum(1 for e in events if in_some_area(conn, e.latitude, e.longitude, e.city))
    return {"url": start, "method": method if events else None, "events": events, "in_area": in_area,
            "error": error if not events else "", "listing_links": listing_links}


def add(conn: sqlite3.Connection, start_url: str, method: str, *, name: str, actor: str, kind: str = "venue",
        city: str | None = None, found_via: str = "", trust_rank: int = 70, now: datetime | None = None) -> str:
    if method not in ("jsonld", "ical"):
        raise WebSourceError("method must be jsonld or ical")
    try:
        policy_for(start_url)
    except ValueError as exc:
        raise WebSourceError(str(exc)) from None
    from .runtime import INGEST_JOB
    from .scheduler import Scheduler
    now = now or utc_now()
    source_id = source_id_for(start_url)
    existing = conn.execute("SELECT source_id FROM event_sources WHERE source_id = ?", (source_id,)).fetchone()
    is_web = conn.execute("SELECT 1 FROM web_sources WHERE source_id = ?", (source_id,)).fetchone()
    if existing and not is_web:
        raise WebSourceError(f"{source_id} is already a source")
    EventStore(conn).register_source(source_id, name[:200] or host_of(start_url), kind, base_url=start_url,
                                     trust_rank=trust_rank, now=now)
    with transaction(conn):
        conn.execute(
            "INSERT INTO web_sources(source_id, start_url, method, city, status, found_by, found_via, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?) ON CONFLICT(source_id) DO UPDATE SET "
            "start_url = excluded.start_url, method = excluded.method, city = excluded.city, status = 'active', "
            "failures = 0, updated_at = excluded.updated_at",
            (source_id, start_url, method, city, actor, found_via[:500], iso(now), iso(now)))
        conn.execute("UPDATE event_sources SET active = 1, updated_at = ? WHERE source_id = ?", (iso(now), source_id))
        audit.record(conn, actor, "source.web_added", "source", source_id,
                     {"url": start_url, "method": method, "via": found_via[:300]}, now)
    scheduler = Scheduler(conn)
    scheduler.ensure(f"ingest:{source_id}", INGEST_JOB, {"source_id": source_id}, INGEST_INTERVAL, now=now)
    scheduler.set_enabled(f"ingest:{source_id}", True, now=now)
    return source_id


def set_status(conn: sqlite3.Connection, source_id: str, status: str, *, actor: str, note: str = "",
               now: datetime | None = None) -> None:
    if status not in ("active", "paused", "rejected"):
        raise WebSourceError("unknown status")
    now_s = iso(now or utc_now())
    with transaction(conn):
        if not conn.execute("UPDATE web_sources SET status = ?, note = ?, updated_at = ?, failures = CASE WHEN ? = "
                            "'active' THEN 0 ELSE failures END WHERE source_id = ?",
                            (status, note[:500], now_s, status, source_id)).rowcount:
            raise WebSourceError("unknown web source")
        conn.execute("UPDATE event_sources SET active = ?, updated_at = ? WHERE source_id = ?",
                     (int(status == "active"), now_s, source_id))
        conn.execute("UPDATE schedules SET enabled = ?, updated_at = ? WHERE schedule_id = ?",
                     (int(status == "active"), now_s, f"ingest:{source_id}"))
        audit.record(conn, actor, f"source.web_{status}", "source", source_id, {"note": note[:300]}, now)


def record_run(conn: sqlite3.Connection, source_id: str, summary: Any, now: datetime | None = None) -> None:
    """Called after every ingestion run; the Source Watch agent decides from these counters."""
    now_s = iso(now or utc_now())
    bad = summary.status == "failed" or summary.observed == 0
    try:
        with transaction(conn):
            conn.execute(
                "UPDATE web_sources SET last_checked_at = ?, events_found = ?, failures = CASE WHEN ? THEN failures + 1 "
                "ELSE 0 END, last_success_at = CASE WHEN ? THEN last_success_at ELSE ? END, updated_at = ? "
                "WHERE source_id = ?", (now_s, summary.observed, int(bad), int(bad), now_s, now_s, source_id))
    except sqlite3.OperationalError:
        pass


def known_hosts(conn: sqlite3.Connection) -> set[str]:
    hosts = {host_of(r[0]) for r in conn.execute("SELECT base_url FROM event_sources WHERE base_url IS NOT NULL")}
    hosts |= {host_of(r[0]) for r in conn.execute("SELECT start_url FROM web_sources")}
    return hosts


def candidates(conn: sqlite3.Connection, *, today: date, limit: int = 6,
               seeds_path: Path = SEEDS) -> list[dict[str, Any]]:
    """Websites worth probing: organisers whose events we already know (most first), then the seed list.
    Hosts that are already sources, platforms, and hosts probed in the last 30 days are left out."""
    skip = known_hosts(conn)
    retry_before = iso(datetime.combine(today - timedelta(days=RETRY_PROBE_DAYS), datetime.min.time(),
                                        tzinfo=timezone.utc))
    # A probe made before a site was added or moved judged the website against the old areas: try it again.
    area_changed = max((r[0] for r in conn.execute(
        "SELECT MAX(created_at) FROM sites WHERE active = 1 UNION ALL SELECT MAX(changed_at) FROM site_changes")
        if r[0]), default="")
    skip |= {r[0] for r in conn.execute("SELECT host FROM source_probes WHERE probed_at >= ? AND (probed_at >= ? OR "
                                        "result = 'added')", (retry_before, area_changed))}
    found: dict[str, dict] = {}
    rows = conn.execute(
        "SELECT official_event_url AS url, organizer_name, city FROM events WHERE start_date >= ? AND "
        "official_event_url LIKE 'https://%' UNION ALL SELECT organizer_url, organizer_name, city FROM events "
        "WHERE start_date >= ? AND organizer_url LIKE 'https://%'", (today.isoformat(), today.isoformat()))
    for r in rows:
        host = host_of(r["url"])
        if not host or host in skip or any(p in host or p in (r["url"] or "") for p in NOT_SOURCES):
            continue
        item = found.setdefault(host, {"host": host, "name": r["organizer_name"] or host, "city": r["city"],
                                       "events": 0, "via": "arrangør til kendte events"})
        item["events"] += 1
    ranked = sorted(found.values(), key=lambda c: -c["events"])
    seeds: list[dict[str, Any]] = []
    if seeds_path.exists():
        for seed in json.loads(seeds_path.read_text(encoding="utf-8")).get("sources", []):
            host = host_of(seed.get("url"))
            if host and host not in skip and host not in found:
                found[host] = {"host": host, "name": seed.get("name") or host, "city": seed.get("city"),
                               "events": 0, "via": "startliste over danske spillesteder og kulturhuse",
                               "kind": seed.get("kind", "venue"), "start": seed.get("url")}
                seeds.append(found[host])
    # Half the probes go to the seed list, places near the site with the fewest events first, so a new site
    # (another city) gets sources even while the organisers of an established site keep the scout busy.
    from .placement import _sites_for_point
    sites = list(conn.execute("SELECT * FROM sites WHERE active = 1"))
    counts = {r[0]: r[1] for r in conn.execute(
        "SELECT l.site_id, COUNT(*) FROM event_site_links l JOIN events e ON e.event_id = l.event_id WHERE l.active = 1 "
        "AND e.start_date >= ? GROUP BY l.site_id", (today.isoformat(),))}

    def need(seed: dict) -> int:
        town = geography.find_town(seed.get("city"))
        covering = _sites_for_point(sites, town["lat"], town["lon"]) if town else []
        return min((counts.get(site_id, 0) for site_id, _ in covering), default=10 ** 9)

    seeds.sort(key=need)
    take = min(len(seeds), max(limit // 2, limit - len(ranked)))
    return ranked[:limit - take] + seeds[:take]


def remember_probe(conn: sqlite3.Connection, host: str, result: str, detail: str, now: datetime) -> None:
    with transaction(conn):
        conn.execute("INSERT INTO source_probes(host, result, detail, probed_at) VALUES (?, ?, ?, ?) ON CONFLICT(host) "
                     "DO UPDATE SET result = excluded.result, detail = excluded.detail, probed_at = excluded.probed_at",
                     (host, result, detail[:500], iso(now)))


def scout(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None, limit: int = 6,
          fetchers: FetcherMaker | None = None) -> dict[str, Any]:
    """Probe a few candidate websites and activate those that publish upcoming events in a site's area."""
    now = now or utc_now()
    today = now.date()
    added, rejected = [], []
    for cand in candidates(conn, today=today, limit=limit):
        home = probe(conn, cand.get("start") or f"https://{cand['host']}/", fetchers=fetchers, city=cand.get("city"),
                     today=today)
        best = home
        if home["in_area"] < MIN_EVENTS and not home["error"]:
            for url in home["listing_links"][:1] or [f"https://{cand['host']}{p}" for p in PROBE_PATHS[1:4]]:
                result = probe(conn, url, fetchers=fetchers, city=cand.get("city"), today=today)
                if result["in_area"] > best["in_area"]:
                    best = result
                if best["in_area"] >= MIN_EVENTS:
                    break
        if best["in_area"] >= MIN_EVENTS and best["method"]:
            source_id = add(conn, best["url"], best["method"], name=cand["name"], actor=actor,
                            kind=cand.get("kind", "organizer" if cand["events"] else "venue"), city=cand.get("city"),
                            found_via=f"{cand['via']}: {len(best['events'])} kommende events, {best['in_area']} i "
                                      f"et sites område", now=now)
            remember_probe(conn, cand["host"], "added", source_id, now)
            added.append({"source_id": source_id, "url": best["url"], "events": len(best["events"]),
                          "in_area": best["in_area"], "via": cand["via"]})
        else:
            why = best.get("error") or f"{len(best['events'])} events, {best['in_area']} i områderne"
            remember_probe(conn, cand["host"], "no_events", why, now)
            rejected.append({"host": cand["host"], "why": why})
    return {"added": added, "rejected": rejected}


def watch(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None) -> dict[str, Any]:
    """Pause web sources that keep failing or have stopped publishing; the scout may find them again later."""
    now = now or utc_now()
    paused, healthy, warnings = [], 0, []
    for r in conn.execute("SELECT * FROM web_sources WHERE status = 'active'").fetchall():
        if r["failures"] >= PAUSE_AFTER_FAILURES:
            note = (f"{r['failures']} kørsler i træk uden events eller med fejl; sat på pause automatisk "
                    f"(seneste succes {r['last_success_at'] or 'aldrig'})")
            set_status(conn, r["source_id"], "paused", actor=actor, note=note, now=now)
            with transaction(conn):
                conn.execute("DELETE FROM source_probes WHERE host = ?", (host_of(r["start_url"]),))
            paused.append({"source_id": r["source_id"], "note": note})
        elif r["failures"]:
            warnings.append(f"{r['source_id']}: {r['failures']} dårlige kørsler i træk")
        else:
            healthy += 1
    builtin = conn.execute(
        "SELECT s.source_id, (SELECT status FROM source_runs r WHERE r.source_id = s.source_id ORDER BY started_at "
        "DESC LIMIT 1) AS last FROM event_sources s WHERE s.active = 1 AND s.source_id NOT IN "
        "(SELECT source_id FROM web_sources)").fetchall()
    warnings += [f"{r['source_id']}: seneste kørsel fejlede" for r in builtin if r["last"] == "failed"]
    return {"paused": paused, "healthy": healthy, "warnings": warnings[:10],
            "active": conn.execute("SELECT COUNT(*) FROM web_sources WHERE status = 'active'").fetchone()[0]}
