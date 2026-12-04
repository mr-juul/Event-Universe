"""Separate demo database for the editorial production line (Phase 8.3).

A fresh database (never a copy of, and never written to, the real database) with EventCPH, EventVejle and
EventAarhus, fictitious "[Demo]" events from the source ``demo_fixture`` and fixture web pages served by an
in-memory reader (marked "DEMO FIXTURE"; nothing is fetched). Everything after that is the real production code:
the orchestrator and its agents (deterministic, no AI), research dossiers, trend findings, planning, the
Editor-in-Chief's mandatory checks, image research and distribution."""
from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from ..agents.orchestrator import Orchestrator
from ..agents.providers import NoAIProvider, ProviderManager
from ..agents.registry import AgentRegistry
from ..agents.research import MONTHS_DA
from ..agents.web import WebError, parse_html
from ..db import connect, iso, migrate, utc_now
from ..events import EventStore, SourceEvent
from ..scheduler import Scheduler
from ..sites import SiteRegistry
from ..timezones import localize
from . import distribution as content_distribution, pipeline
from .dossiers import Dossiers
from .image_research import ImageResearch
from .planning import Planner
from .trends import Trends

SOURCE = "demo_fixture"
LISTING = "demo_fixture_listing"
HOST = "https://demo-fixture.eventuniverse.invalid"
SITES = (("eventcph.dk", "EventCPH", "København", 55.6761, 12.5683, 40),
         ("eventvejle.dk", "EventVejle", "Vejle", 55.7093, 9.5357, 40),
         ("eventaarhus.dk", "EventAarhus", "Aarhus", 56.1629, 10.2039, 40))
# key, site city, day (relative to the coming Friday), time, title, category, venue, lat, lon, page states time
EVENTS = (
    ("cph-kvartet", "København", -2, "20:00", "Nordlys Kvartet", "Koncert", "Demo Koncertsal", 55.6640, 12.5560, True),
    ("vejle-kor", "Vejle", -2, "19:30", "Fjordkoret synger vinter", "Koncert", "Demo Kirken Vejle", 55.7090, 9.5350,
     False),
    ("aar-1", "Aarhus", 0, "20:00", "Havnens Blæsere", "Koncert", "Demo Musikhus Aarhus", 56.1531, 10.1995, True),
    ("aar-2", "Aarhus", 0, "21:30", "Sort Hav Trio", "Jazz", "Demo Jazzklub", 56.1560, 10.2050, True),
    ("aar-3", "Aarhus", 1, "20:00", "Elektrisk Lørdag", "Koncert", "Demo Spillestedet", 56.1505, 10.2119, True),
    ("aar-4", "Aarhus", 2, "16:00", "Søndagskoncert i Salen", "Koncert", "Demo Musikhus Aarhus", 56.1531, 10.1995,
     True),
    ("aar-sport-1", "Aarhus", 1, "15:00", "AGF Demo mod Vejle Demo", "Sport", "Demo Stadion", 56.1336, 10.1940, True),
    ("aar-sport-2", "Aarhus", 3, "19:00", "Håndbold: Aarhus Demo mod Skjern Demo", "Sport", "Demo Hallen", 56.1400,
     10.1900, True),
    ("vejle-fam-1", "Vejle", 1, "11:00", "Familieforestilling: Snemanden", "Familie", "Demo Teater Vejle", 55.7076,
     9.5287, True),
    ("vejle-fam-2", "Vejle", 2, "10:30", "Børnenes bogværksted", "Familie", "Demo Bibliotek Vejle", 55.7098, 9.5361,
     True),
)


class DemoError(ValueError):
    pass


# A fictional organiser text long enough for a single-event article (shorter listings get only an event page).
DEMO_TEXT = (
    "Fiktivt demo-event (DEMO FIXTURE). Denne tekst er skrevet til demonstrationen af Event Universe og beskriver "
    "ikke et rigtigt arrangement. Arrangøren præsenterer en aften med levende musik i en lille sal med god akustik. "
    "Programmet blander kendte værker med nye kompositioner, som musikerne har arbejdet med gennem efteråret. "
    "Salen åbner i god tid før start, og der er siddepladser til alle med billet. Baren holder åbent før og efter "
    "koncerten. Musikerne fortæller undervejs om værkerne og om, hvordan de er blevet til. Aftenen slutter med et "
    "kort ekstranummer, hvis publikum ønsker det. Arrangementet passer til alle, der holder af akustisk musik.")


class FixtureReader:
    """In-memory pages for the demo; anything else is 'not found'. Nothing reaches the network."""

    def __init__(self, pages: dict[str, str], clock: Callable[[], datetime]):
        self.pages, self.clock = pages, clock

    def read(self, url: str):
        if url not in self.pages:
            raise WebError(f"{url} returned HTTP 404")
        return parse_html(url, self.pages[url], self.clock())


def _page(title: str, day: date, hhmm: str, venue: str, city: str, *, state_time: bool) -> str:
    when = f"{day.day}. {MONTHS_DA[day.month - 1]} {day.year}" + (f" kl. {hhmm.replace(':', '.')}" if state_time else "")
    start = f"{day.isoformat()}T{hhmm}:00+01:00" if state_time else day.isoformat()
    return (f"<html><head><title>{title} | DEMO FIXTURE</title>"
            f'<script type="application/ld+json">{{"@type": "Event", "name": "{title}", "startDate": "{start}", '
            f'"location": {{"name": "{venue}"}}, "eventStatus": "EventScheduled"}}</script></head><body><main>'
            f"<p>DEMO FIXTURE – fiktiv side til demonstration af Event Universe.</p><h1>{title}</h1><p>{when}</p>"
            f"<p>{venue}, {city}</p></main></body></html>")


def build(output: Path, *, replace: bool = False, real_database: Path | None = None,
          clock: Callable[[], datetime] = utc_now) -> dict:
    target = Path(output).resolve()
    if real_database is not None and Path(real_database).resolve() == target:
        raise DemoError("the demo database must be a different file from the real database")
    if target.exists() and not replace:
        raise DemoError(f"{target} exists; pass --replace to rebuild it")
    for suffix in ("", "-wal", "-shm"):
        Path(str(target) + suffix).unlink(missing_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    now = clock().replace(microsecond=0)
    today = now.astimezone().date()
    friday = today + timedelta(days=(4 - today.weekday()) % 7 or 7)
    conn = connect(target)
    try:
        migrate(conn)
        sites = {city: SiteRegistry(conn).add(domain, lat, lon, radius, now=now, name=name, city=city).site_id
                 for domain, name, city, lat, lon, radius in SITES}
        AgentRegistry(conn).sync(actor="demo", now=now)
        store = EventStore(conn)
        store.register_source(SOURCE, "DEMO FIXTURE – fiktive testdata", "venue", base_url=HOST + "/", trust_rank=80,
                              now=now)
        # The hold case: an aggregator lists the time; the official page states only the date.
        store.register_source(LISTING, "DEMO FIXTURE – fiktiv eventliste", "aggregator", trust_rank=30, now=now)
        from ..agents.settings import AgentSettings
        AgentSettings(conn).set("max_selected_opportunities_per_week", 2, actor="demo", now=now)
        pages, ids = {}, {}
        for key, city, offset, hhmm, title, category, venue, lat, lon, state_time in EVENTS:
            day = friday + timedelta(days=offset)
            url = f"{HOST}/events/{key}"
            full = f"[Demo] {title}"
            pages[url] = _page(full, day, hhmm, venue, city, state_time=state_time)
            start = localize(datetime.fromisoformat(f"{day.isoformat()}T{hhmm}"), "Europe/Copenhagen").isoformat()
            ids[key] = store.ingest(SourceEvent(
                source_id=SOURCE if state_time else LISTING, external_id=key, title=full, start_datetime=start,
                venue_name=venue, city=city,
                latitude=lat, longitude=lon, category=category, official_event_url=url,
                description=DEMO_TEXT), actor="demo", now=now).event_id
        conn.execute("UPDATE jobs SET run_after = ?, created_at = ? WHERE state = 'queued'", (iso(now), iso(now)))
        reader = FixtureReader(pages, lambda: now)
        orchestrator = Orchestrator(conn, manager=ProviderManager(conn, NoAIProvider(), env={}, clock=lambda: now),
                                    page_reader=lambda: reader, env={}, clock=lambda: now, worker_id="demo")

        def drain() -> None:
            for _ in range(20):
                if not orchestrator.run(now=now)["executed"]:
                    break

        orchestrator.cycle(now)
        drain()
        # Planning: documented trend findings become briefs; the best concert finding is commissioned.
        Dossiers(conn, clock=lambda: now).refresh_upcoming(today=today.isoformat(), actor="demo")
        Trends(conn, clock=lambda: now).scan(today=today, actor="demo")
        planner = Planner(conn, clock=lambda: now)
        planner.from_findings(actor="demo")
        concert = conn.execute("SELECT brief_id FROM editorial_briefs WHERE format = 'concert_guide' AND status = "
                               "'approved' ORDER BY priority DESC LIMIT 1").fetchone()
        commissioned = planner.commission(concert[0], actor="demo", orchestrator=orchestrator)["status"] \
            if concert else "no approved concert brief (merged with an existing article)"
        drain()
        # Image research: the approved article gets candidates; they wait for a person's rights decision.
        research = ImageResearch(conn, clock=lambda: now)
        research.identify_needs(today=today, actor="demo")
        approved = conn.execute("SELECT content_id FROM content_items WHERE status = 'approved' ORDER BY created_at "
                                "LIMIT 1").fetchone()
        if approved:
            request_id, _ = research.request("article", approved[0], reason="demo: artikel uden billede", actor="demo")
            research.add_candidate(request_id, original_url=f"{HOST}/media/nordlys-presse.jpg",
                                   source_url=f"{HOST}/presse", creator="Demo Fotograf",
                                   license_name="Presseaftale (demo)", evidence="DEMO FIXTURE: fiktiv presseaftale",
                                   relevance=0.9, rationale="pressefoto fra arrangørens presseside (demo)",
                                   proposed_alt="Nordlys Kvartet på scenen (demo)", actor="demo")
            research.add_candidate(request_id, original_url=f"{HOST}/media/nordlys-cc.jpg", source_url=f"{HOST}/galleri",
                                   license_name="CC BY-NC 4.0",
                                   license_url="https://creativecommons.org/licenses/by-nc/4.0/",
                                   evidence="DEMO FIXTURE", relevance=0.5, rationale="galleribillede (demo)",
                                   actor="demo")
            research.send_to_review(request_id, actor="demo")
        content_distribution.compute_all(conn, today=today, clock=lambda: now)
        pipeline.ensure_editorial_schedules(Scheduler(conn), now=now)
        from ..web.auth import Auth
        password = "demo-" + secrets.token_urlsafe(12)
        Auth(conn, clock=lambda: now).add_user("demo-editor", password, role="editor", display_name="Demo Editor",
                                               actor="demo")
        content = [dict(r) for r in conn.execute(
            "SELECT i.content_id, i.content_type, i.status, r.headline FROM content_items i LEFT JOIN content_revisions r "
            "ON r.content_id = i.content_id AND r.revision = i.current_revision ORDER BY i.created_at")]
        return {"output": str(target), "sites": [s[0] for s in SITES], "events": len(EVENTS),
                "content": content, "commissioned_concert_brief": commissioned,
                "dashboard": pipeline.dashboard(conn, now=now),
                "exceptions": [{k: e[k] for k in ("kind", "subject", "reason")}
                               for e in pipeline.human_exceptions(conn, today=today)],
                "login": {"user": "demo-editor", "password": password, "note": "demo database only"}}
    finally:
        conn.close()
