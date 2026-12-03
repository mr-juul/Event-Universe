"""Isolated synthetic worlds for load tests and scheduler simulations (Phase 8.4).

A synthetic database is always a fresh file created here, marked with the audit action ``synthetic.created``. It is
never the real database: the real path (``config.DEFAULT_DATABASE``, ``EVENT_UNIVERSE_DB`` and every path in
``EVENT_UNIVERSE_PROTECTED_DB``) is refused, and an existing file is only replaced when it carries the marker.
Sites, events and the official pages agents read are generated deterministically from a seed; pages are served from
memory (nothing reaches the network). After that everything runs through the real production code: the persistent
scheduler, the job worker, the orchestrator and its deterministic agents, the editorial steps and the quotas."""
from __future__ import annotations

import os
import random
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .agents.orchestrator import AGENT_CYCLE_JOB, Orchestrator, agent_cycle_handler
from .agents.providers import NoAIProvider, ProviderManager
from .agents.registry import AgentRegistry
from .agents.research import MONTHS_DA
from .config import DEFAULT_DATABASE
from .db import _protected, connect, iso, migrate
from .events import EventStore, SourceEvent
from .intelligence import pipeline
from .intelligence.demo import FixtureReader
from .runtime import INGEST_JOB
from .scheduler import Scheduler, Worker
from .site_config import ConfigStore
from .sites import SiteRegistry
from .timezones import localize
from . import audit

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MARKER = "synthetic.created"
SOURCE = "synthetic_fixture"
LISTING = "synthetic_listing"  # a secondary source: verification then depends on the official page
HOST = "https://synthetic.eventuniverse.invalid"
START = datetime(2027, 1, 4, 6, 0, tzinfo=timezone.utc)  # a fixed Monday: runs are reproducible
TICK = timedelta(minutes=15)  # the interval of the Windows scheduled task
AGENT_CYCLE_EVERY = timedelta(minutes=30)  # default of `agents schedule`
# domain, name, city, lat, lon, radius km, configuration (different geographies and editorial rules)
SITES = (
    ("synth-hovedstad.test", "Synth Hovedstad", "København", 55.6761, 12.5683, 30,
     {"features": {"weekend_guides": True}, "settings": {"weekend_guide_min_events": 8}}),
    ("synth-trekant.test", "Synth Trekant", "Vejle", 55.7093, 9.5357, 45, {"settings": {"listing_days": 30}}),
    ("synth-aarhus.test", "Synth Aarhus", "Aarhus", 56.1629, 10.2039, 25, {"features": {"editorial_articles": False}}),
    ("synth-fyn.test", "Synth Fyn", "Odense", 55.4038, 10.4024, 40, {}),
)
OUTSIDE = ("Rønne", 55.1009, 14.7066)  # inside no site: the pipeline must skip these
CATEGORIES = ("Koncert", "Jazz", "Teater", "Familie", "Sport", "Foredrag", "Festival", "Udstilling")
PERFORMERS = tuple(f"{a} {b}" for a in ("Nordlys", "Havblik", "Sort Hav", "Fjord", "Elektrisk", "Stille", "Røde",
                                        "Blå Time")
                   for b in ("Kvartet", "Trio", "Koret", "Ensemble", "Band"))
TIMES = ("10:30", "14:00", "16:00", "19:00", "19:30", "20:00", "21:30")


class IsolationError(RuntimeError):
    pass


def real_paths() -> set[Path]:
    paths = {(PROJECT_ROOT / DEFAULT_DATABASE).resolve(), Path(DEFAULT_DATABASE).resolve()}
    if os.environ.get("EVENT_UNIVERSE_DB"):
        paths.add(Path(os.environ["EVENT_UNIVERSE_DB"]).resolve())
    return paths


def _is_synthetic(path: Path) -> bool:
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            return bool(conn.execute("SELECT 1 FROM audit_log WHERE action = ? LIMIT 1", (MARKER,)).fetchone())
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def guard(path: Path) -> Path:
    """Refuse anything that is or could be the real database."""
    target = Path(path).resolve()
    if target in real_paths() or _protected(target):
        raise IsolationError(f"{target} is the real (or a protected) database; synthetic runs need their own file")
    if target.exists() and not _is_synthetic(target):
        raise IsolationError(f"{target} exists and was not created as a synthetic database; refusing to replace it")
    return target


class SimClock:
    def __init__(self, start: datetime = START):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> datetime:
        self.now += delta
        return self.now


@dataclass
class World:
    conn: sqlite3.Connection
    path: Path
    clock: SimClock
    sites: dict[str, str]
    events: list[SourceEvent]
    discover_at: list[datetime]
    pages: dict[str, str]
    ingested: int = 0
    timings: dict[str, list[float]] = field(default_factory=dict)
    page_updates: dict[int, tuple[str, str]] = field(default_factory=dict)
    scenario: str = "burst"

    def orchestrator(self) -> Orchestrator:
        reader = FixtureReader(self.pages, self.clock)
        return Orchestrator(self.conn, manager=ProviderManager(self.conn, NoAIProvider(), env={}, clock=self.clock),
                            page_reader=lambda: reader, env={}, clock=self.clock, worker_id="synthetic")

    def ingest_due(self, job=None) -> dict:
        """Fixture discovery: events whose discovery time has come are ingested through the real EventStore."""
        store, done = EventStore(self.conn), 0
        while self.ingested < len(self.events) and self.discover_at[self.ingested] <= self.clock.now:
            if self.ingested in self.page_updates:
                url, html = self.page_updates[self.ingested]
                self.pages[url] = html
            store.ingest(self.events[self.ingested], actor="synthetic", now=self.clock.now)
            self.ingested += 1
            done += 1
        return {"ingested": done, "total": self.ingested}

    def handlers(self, extra: dict | None = None) -> dict[str, Callable]:
        return {INGEST_JOB: self.ingest_due, AGENT_CYCLE_JOB: agent_cycle_handler(self.conn, self.orchestrator),
                **pipeline.editorial_handlers(self.conn, clock=self.clock, orchestrator_factory=self.orchestrator),
                **(extra or {})}

    def worker(self, extra: dict | None = None, *, timed: bool = True) -> Worker:
        import time
        handlers = self.handlers(extra)
        if timed:
            def wrap(name: str, fn: Callable) -> Callable:
                def run(job):
                    started = time.perf_counter()
                    try:
                        return fn(job)
                    finally:
                        self.timings.setdefault(name, []).append(time.perf_counter() - started)
                return run
            handlers = {k: wrap(k, v) for k, v in handlers.items()}
        return Worker(self.conn, handlers, worker_id="synthetic-worker")


def _page(title: str, day: date, hhmm: str, venue: str, city: str, *, state_time: bool) -> str:
    when = f"{day.day}. {MONTHS_DA[day.month - 1]} {day.year}" + (f" kl. {hhmm.replace(':', '.')}" if state_time else "")
    start = f"{day.isoformat()}T{hhmm}:00+01:00" if state_time else day.isoformat()
    return (f"<html><head><title>{title} | SYNTHETIC FIXTURE</title>"
            f'<script type="application/ld+json">{{"@type": "Event", "name": "{title}", "startDate": "{start}", '
            f'"location": {{"name": "{venue}"}}, "eventStatus": "EventScheduled"}}</script></head><body><main>'
            f"<p>SYNTHETIC FIXTURE – generated test data.</p><h1>{title}</h1><p>{when}</p>"
            f"<p>{venue}, {city}</p></main></body></html>")


# Load scenarios (Phase 8.5). Each one changes when events arrive and what they look like; "burst" is the Phase 8.4
# baseline and leaves the generator untouched.
SCENARIOS: dict[str, dict] = {
    "burst": {"description": "every event discovered at once (worst case, Phase 8.4 baseline)"},
    "normal_week": {"description": "arrivals spread evenly over a week", "spread_days": 7},
    "weekend_rush": {"description": "arrivals within two days, 60 % of events on the coming weekends",
                     "spread_days": 2, "weekend_share": 0.6},
    "concert_announcements": {"description": "three announcement waves; 40 % are tour dates of six performers",
                              "waves": ((0, 0.4), (48, 0.3), (96, 0.3)), "series_share": 0.4},
    "mass_updates": {"description": "burst, then 40 % of the events change their start time after 36 hours",
                     "update_share": 0.4, "update_after_hours": 36},
    "incomplete": {"description": "listed by a secondary source; half of the official pages are incomplete, missing "
                                  "or contradict the listing", "quality": (0.5, 0.65, 0.9), "source": LISTING},
    "research_heavy": {"description": "listed by a secondary source, every event within 3-14 days: verification "
                                      "needs the official page and many stories compete for research",
                       "day_range": (3, 14), "source": LISTING},
    "overlapping_sites": {"description": "four sites whose areas overlap around Copenhagen (one site group)",
                          "sites": "overlap"},
}
# Overlapping geography: a city site inside a metro site, plus two neighbours sharing their edges.
OVERLAP_SITES = (
    ("synth-kbh.test", "Synth København", "København", 55.6761, 12.5683, 15,
     {"features": {"weekend_guides": True}}),
    ("synth-storkbh.test", "Synth Storkøbenhavn", "Glostrup", 55.6666, 12.4000, 35, {"settings": {"listing_days": 30}}),
    ("synth-nordsj.test", "Synth Nordsjælland", "Hillerød", 55.9267, 12.3109, 30,
     {"features": {"editorial_articles": False}}),
    ("synth-roskilde.test", "Synth Roskilde", "Roskilde", 55.6415, 12.0803, 30, {}),
)


def generate(n: int, *, seed: int, start: datetime = START, spread: timedelta = timedelta(0),
             scenario: str = "burst", sites: tuple = SITES
             ) -> tuple[list[SourceEvent], list[datetime], dict[str, str], dict[str, int]]:
    """n events: about 8 % outside every site; official pages: 85 % complete, 7 % date only (hold), 5 % missing,
    3 % stating another time (conflict). ``spread`` distributes discovery over time (0 = one burst). A scenario
    reshapes the events with its own random stream, so the baseline stays identical."""
    rng = random.Random(seed)
    import math
    centres = [(city, lat, lon, radius) for _, _, city, lat, lon, radius, _ in sites]
    venues = {city: [(f"Synth {city} Scene {i}", lat + rng.uniform(-0.5, 0.5) * radius / 111,
                      lon + rng.uniform(-0.5, 0.5) * radius / (111 * math.cos(math.radians(lat))))
                     for i in range(12)] for city, lat, lon, radius in centres}
    venues[OUTSIDE[0]] = [(f"Synth Bornholm Scene {i}", OUTSIDE[1] + rng.uniform(-0.05, 0.05),
                           OUTSIDE[2] + rng.uniform(-0.05, 0.05)) for i in range(3)]
    first_day = start.astimezone().date()
    specs = []
    for i in range(n):
        city = OUTSIDE[0] if rng.random() < 0.08 else rng.choice(centres)[0]
        venue, lat, lon = rng.choice(venues[city])
        specs.append({"i": i, "city": city, "venue": venue, "lat": lat, "lon": lon,
                      "category": rng.choice(CATEGORIES), "performer": rng.choice(PERFORMERS),
                      "day": first_day + timedelta(days=rng.randint(2, 56)), "hhmm": rng.choice(TIMES),
                      "roll": rng.random(), "discover": start + (spread * i / n if n else timedelta(0))})
    params = SCENARIOS[scenario]
    alt = random.Random(seed * 7919 + len(scenario))
    quality = params.get("quality", (0.85, 0.92, 0.97))
    if "spread_days" in params:
        for s in specs:
            s["discover"] = start + timedelta(days=params["spread_days"]) * s["i"] / max(n, 1)
    if "day_range" in params:
        for s in specs:
            s["day"] = first_day + timedelta(days=alt.randint(*params["day_range"]))
    if params.get("weekend_share"):
        for s in specs:
            if alt.random() < params["weekend_share"]:
                friday = first_day + timedelta(days=(4 - first_day.weekday()) % 7 + 7 * alt.randint(0, 2))
                s["day"] = friday + timedelta(days=alt.randint(0, 2))
    if params.get("series_share"):
        stars = alt.sample(PERFORMERS, 6)
        for s in specs:
            if alt.random() < params["series_share"]:
                s["performer"], s["category"] = alt.choice(stars), "Koncert"
    if params.get("waves"):
        for s in specs:
            roll, offset = alt.random(), 0
            for hours, share in params["waves"]:
                offset = hours
                if roll < share:
                    break
                roll -= share
            s["discover"] = start + timedelta(hours=offset)
    events, discover, pages = [], [], {}
    built = []
    kinds = {"complete": 0, "date_only": 0, "missing": 0, "conflict": 0, "outside": 0, "updates": 0}
    for s in sorted(specs, key=lambda s: (s["discover"], s["i"])):
        i, city, venue, day, hhmm = s["i"], s["city"], s["venue"], s["day"], s["hhmm"]
        kinds["outside"] += city == OUTSIDE[0]
        title = f"[Synth] {s['performer']}: {s['category'].lower()} {i}"
        url = f"{HOST}/events/{i}"
        roll = s["roll"]
        kind = "complete" if roll < quality[0] else "date_only" if roll < quality[1] else "missing" \
            if roll < quality[2] else "conflict"
        kinds[kind] += 1
        if kind != "missing":
            page_time = hhmm if kind != "conflict" else TIMES[(TIMES.index(hhmm) + 2) % len(TIMES)]
            pages[url] = _page(title, day, page_time, venue, city, state_time=kind != "date_only")
        start_s = localize(datetime.fromisoformat(f"{day.isoformat()}T{hhmm}"), "Europe/Copenhagen").isoformat()
        events.append(SourceEvent(source_id=params.get("source", SOURCE), external_id=f"synth-{i}", title=title,
                                  start_datetime=start_s,
                                  venue_name=venue, city=city, latitude=s["lat"], longitude=s["lon"],
                                  category=s["category"], official_event_url=url,
                                  description="Synthetic test event (SYNTHETIC FIXTURE)."))
        discover.append(s["discover"])
        built.append((s, kind, title, url))
    page_updates: dict[int, tuple[str, str]] = {}
    if params.get("update_share"):
        # Changed start times arrive later as new versions of the same source records; the official page changes
        # at the same moment.
        moment = start + timedelta(hours=params["update_after_hours"])
        for index, (s, kind, title, url) in enumerate(built):
            if alt.random() >= params["update_share"]:
                continue
            hhmm = TIMES[(TIMES.index(s["hhmm"]) + 1) % len(TIMES)]
            start_s = localize(datetime.fromisoformat(f"{s['day'].isoformat()}T{hhmm}"),
                               "Europe/Copenhagen").isoformat()
            if kind != "missing":
                page_time = hhmm if kind != "conflict" else TIMES[(TIMES.index(hhmm) + 2) % len(TIMES)]
                page_updates[len(events)] = (url, _page(title, s["day"], page_time, s["venue"], s["city"],
                                                        state_time=kind != "date_only"))
            events.append(replace(events[index], start_datetime=start_s))
            discover.append(moment)
            kinds["updates"] += 1
    return events, discover, pages, kinds, page_updates


def build(path: Path, n: int, *, seed: int = 84, spread: timedelta = timedelta(0),
          agent_cycle_every: timedelta = AGENT_CYCLE_EVERY, ingest_every: timedelta = timedelta(hours=6),
          settings: dict | None = None, scenario: str = "burst", config: dict | None = None) -> World:
    """Create a fresh synthetic database with sites, configuration, agents and schedules (no events yet: they arrive
    through the scheduled fixture discovery job)."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}; choose from {', '.join(SCENARIOS)}")
    site_specs = OVERLAP_SITES if SCENARIOS[scenario].get("sites") == "overlap" else SITES
    global_settings = config
    target = guard(path)
    for suffix in ("", "-wal", "-shm"):
        Path(str(target) + suffix).unlink(missing_ok=True)
    clock = SimClock()
    conn = connect(target)
    migrate(conn)
    now = clock.now
    audit.record(conn, "synthetic", MARKER, "database", target.name, {"events": n, "seed": seed,
                                                                       "note": "SYNTHETIC TEST DATA"}, now)
    registry = SiteRegistry(conn)
    sites, config = {}, ConfigStore(conn, clock=clock)
    for domain, name, city, lat, lon, radius, overrides in site_specs:
        site_id = registry.add(domain, lat, lon, radius, now=now, name=name, city=city).site_id
        sites[domain] = site_id
        for kind, data in overrides.items():
            config.activate(config.draft(f"site:{site_id}", kind, data, actor="synthetic"), actor="synthetic")
    if site_specs is OVERLAP_SITES:
        from .site_config import create_group, set_membership
        create_group(conn, "synth-sjaelland", "Synth Sjælland", actor="synthetic", clock=clock)
        for domain in ("synth-kbh.test", "synth-storkbh.test"):
            set_membership(conn, "synth-sjaelland", sites[domain], True, actor="synthetic", clock=clock)
    if global_settings:  # global settings configuration of this synthetic database only (e.g. quota values)
        config_store = ConfigStore(conn, clock=clock)
        config_store.activate(config_store.draft("global", "settings", global_settings, actor="synthetic"),
                              actor="synthetic")
    AgentRegistry(conn).sync(actor="synthetic", now=now)
    from .agents.settings import AgentSettings
    agent_settings = AgentSettings(conn)
    for key, value in (settings or {}).items():
        agent_settings.set(key, value, actor="synthetic", now=now)
    EventStore(conn).register_source(SOURCE, "SYNTHETIC FIXTURE – generated test data", "venue",
                                     base_url=HOST + "/", trust_rank=80, now=now)
    EventStore(conn).register_source(LISTING, "SYNTHETIC FIXTURE – generated listing", "aggregator", trust_rank=30,
                                     now=now)
    scheduler = Scheduler(conn)
    scheduler.ensure(f"ingest:{SOURCE}", INGEST_JOB, {"source_id": SOURCE}, ingest_every, now=now)
    scheduler.ensure("agents:cycle", AGENT_CYCLE_JOB, {}, agent_cycle_every, now=now)
    pipeline.ensure_editorial_schedules(scheduler, now=now)
    events, discover, pages, _, page_updates = generate(n, seed=seed, start=now, spread=spread, scenario=scenario,
                                                        sites=site_specs)
    return World(conn, target, clock, sites, events, discover, pages, page_updates=page_updates, scenario=scenario)
