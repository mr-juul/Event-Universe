from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

from .comparison import compare, load_calendar, load_release, render_report
from . import backup, geography, health, operations, quality as quality_report, wintask
from .agents import cli as agents_cli
from .agents.orchestrator import AGENT_CYCLE_JOB, NOTIFICATION_JOBS, agent_cycle_handler
from .intelligence.pipeline import EDITORIAL_JOBS, editorial_handlers
from .agents.providers import LimitReached, ProviderFailed, ProviderUnavailable
from .agents.registry import AgentRegistry
from .config import ConfigError, Settings
from .db import MigrationError, connect, iso, migrate, migration_status, utc_now
from .distribution import Distributor
from .events import EventError, EventStore
from .geocoders import GeocoderError, build_geocoders
from .geocoding import GeocodingService
from .importers.eventregister import EventRegisterImporter, import_report
from .ingestion import IngestionEngine, SourceBusy
from .review import ReviewError, ReviewQueue
from .runtime import INGEST_JOB, ensure_default_schedules, http_fetchers, ingest_handler
from .scheduler import Scheduler, SchedulerError, Worker
from .sites import SiteError, SiteRegistry
from .site_config import ConfigStore
from .sources import available_sources
from .venues import VenueError, VenueRegistry, load_seed_file
from .web import cli as web_cli
from .quality_engine import QualityEngine

QUALITY_SCAN_EVERY = timedelta(hours=6)

DEFAULT_SEED = Path(__file__).resolve().parents[2] / "data" / "venues_seed.json"
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="event-universe",
                                     description="Event Universe central control plane")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create or migrate the central database")
    commands.add_parser("status", help="show platform counters")

    site = commands.add_parser("site", help="manage the site registry").add_subparsers(
        dest="site_command", required=True)
    add = site.add_parser("add", help="register a site: domain, location and radius")
    add.add_argument("--domain", required=True)
    add.add_argument("--lat", type=float, required=True)
    add.add_argument("--lon", type=float, required=True)
    add.add_argument("--radius-km", type=float, required=True)
    add.add_argument("--inactive", action="store_true", help="register without activating")
    add.add_argument("--name", default="", help="display name, e.g. EventVejle")
    add.add_argument("--city", default="")
    site.add_parser("list", help="list sites")
    update = site.add_parser("update", help="change location or radius (recorded in the geographic history)")
    update.add_argument("site", help="site id or domain")
    update.add_argument("--lat", type=float)
    update.add_argument("--lon", type=float)
    update.add_argument("--radius-km", type=float)
    preview = site.add_parser("preview", help="consequences of a new center/radius (nothing is saved)")
    preview.add_argument("site", help="site id or domain")
    preview.add_argument("--lat", type=float)
    preview.add_argument("--lon", type=float)
    preview.add_argument("--radius-km", type=float)
    site.add_parser("config", help="effective configuration of a site and where each value is set").add_argument(
        "site", help="site id or domain")
    site.add_parser("overlaps", help="overlapping active sites")
    serve = site.add_parser("serve", help="serve the public websites locally (http://<domain>.localhost:PORT/)")
    serve.add_argument("--port", type=int, default=8800)
    serve.add_argument("--host", default="127.0.0.1", help="loopback address only")
    demo = site.add_parser("demo-db", help="build a separate demo database (copy + EventVejle/EventAarhus fixtures)")
    demo.add_argument("--output", type=Path, default=Path("var") / "demo_sites.sqlite3")
    demo.add_argument("--replace", action="store_true", help="rebuild an existing demo database")
    for name in ("enable", "disable"):
        site.add_parser(name).add_argument("site", help="site id or domain")
    style = site.add_parser("style", help="house style (EventCPH design) of every site: report, --apply to fix")
    style.add_argument("--apply", action="store_true", help="bring every site onto the house style (versioned)")

    distribute = commands.add_parser("distribute", help="recalculate event-site relationships")
    distribute.add_argument("--site", help="site id or domain; default all sites")

    venue = commands.add_parser("venue", help="manage venues").add_subparsers(dest="venue_command", required=True)
    seed = venue.add_parser("seed", help="load curated venues (idempotent)")
    seed.add_argument("file", nargs="?", type=Path, default=DEFAULT_SEED)
    venue.add_parser("missing", help="list venues without coordinates")
    correct = venue.add_parser("set-coordinates", help="manually set or correct venue coordinates")
    correct.add_argument("venue_id")
    correct.add_argument("--lat", type=float, required=True)
    correct.add_argument("--lon", type=float, required=True)
    correct.add_argument("--verified", action="store_true", help="coordinates were checked by a person")
    correct.add_argument("--reason", required=True)

    register = commands.add_parser("import-register", help="import EventCPH redaktion/eventregister.csv")
    register.add_argument("file", type=Path)
    register.add_argument("--report", type=Path, help="write the markdown import report here")

    site_import = commands.add_parser(
        "import-eventcph", help="import events, articles, legal texts and ad setup from the live eventcph.dk website")
    site_import.add_argument("--domain", default="eventcph.dk", help="the Event Universe site that receives it")
    site_import.add_argument("--from", dest="base_url", default="https://eventcph.dk",
                             help="address of the old website (default https://eventcph.dk)")
    site_import.add_argument("--no-images", action="store_true", help="do not download article images")
    commands.add_parser("ad-placements", help="add the newer standard ad placements to sites that already run "
                                              "approved AdSense units (used by the installer)")

    ingest = commands.add_parser("ingest", help="run one source now (fetches public pages)")
    ingest.add_argument("source", choices=sorted(available_sources()))

    schedule = commands.add_parser("schedule", help="manage recurring jobs").add_subparsers(
        dest="schedule_command", required=True)
    defaults = schedule.add_parser("ensure-defaults", help="create one ingestion schedule per source")
    defaults.add_argument("--hours", type=float, default=24)
    schedule.add_parser("list")
    for name in ("enable", "disable"):
        schedule.add_parser(name).add_argument("schedule_id")
    interval = schedule.add_parser("interval")
    interval.add_argument("schedule_id")
    interval.add_argument("--hours", type=float, required=True)
    schedule.add_parser("pause", help="pause all scheduling")
    schedule.add_parser("resume", help="resume scheduling")

    run = commands.add_parser("run", help="one scheduler cycle (used by the Windows scheduled task)")
    run.add_argument("--loop", action="store_true", help="run continuously instead of a single cycle")
    run.add_argument("--tick-seconds", type=float, default=60)
    commands.add_parser("watchdog", help="health of scheduler, jobs and sources")

    venue.add_parser("report", help="coordinate provenance and verification status of every venue")
    verify = venue.add_parser("verify", help="record that a person checked the venue's coordinates")
    verify.add_argument("venue_id")
    verify.add_argument("--reason", required=True, help="how the coordinates were checked")
    geocode = venue.add_parser("geocode", help="geocode venues (missing, or with approximate seed coordinates)")
    geocode.add_argument("--provider", action="append", default=None,
                         help="provider in fallback order: dar (free), geoapify, opencage (need approval)")
    geocode.add_argument("--replace-approximate", action="store_true",
                         help="also re-geocode venues whose coordinates came from the approximate seed")
    geocode.add_argument("--limit", type=int, default=100)
    geocode.add_argument("--report", type=Path)

    source = commands.add_parser("source", help="event sources").add_subparsers(dest="source_command", required=True)
    source.add_parser("list")
    for name in ("enable", "disable"):
        source.add_parser(name).add_argument("source_id")
    precedence = source.add_parser("precedence", help="set per-field source precedence (0-100)")
    precedence.add_argument("source_id")
    precedence.add_argument("--field", required=True, help="title, timing, default or an event field")
    precedence.add_argument("--priority", type=int, required=True)

    review = commands.add_parser("review", help="uncertain changes").add_subparsers(dest="review_command",
                                                                                    required=True)
    review.add_parser("list")
    for name in ("accept", "reject"):
        resolve = review.add_parser(name)
        resolve.add_argument("review_id", type=int)
        resolve.add_argument("--note", default="")

    display = commands.add_parser("set-display-title", help="set a manual editorial display title")
    display.add_argument("event_id")
    display.add_argument("title")

    quality = commands.add_parser("quality", help="data quality report")
    quality.add_argument("--limit", type=int, default=25)
    quality.add_argument("--report", type=Path, help="write markdown here instead of printing JSON")
    commands.add_parser("backlog", help="notification and job backlog")
    commands.add_parser("quality-scan", help="run the deterministic data-quality engine (stores findings)")
    commands.add_parser("alerts", help="evaluate and list active alerts")

    ops = commands.add_parser("ops", help="local operations").add_subparsers(dest="ops_command", required=True)
    ops.add_parser("status", help="recent runs, watchdog, alerts, backlog and scheduled task")
    install = ops.add_parser("install-task", help="register the Windows scheduled task (current user)")
    install.add_argument("--minutes", type=int, default=15)
    for name in ("uninstall-task", "enable-task", "disable-task", "run-task"):
        ops.add_parser(name)
    ops.add_parser("recovery", help="interrupted work: recovery status (read-only)")
    ops.add_parser("quotas", help="quota limits, usage, estimates and remaining capacity (read-only)")
    ops.add_parser("notifications", help="local alert notifications and their delivery state")
    ack = ops.add_parser("ack", help="acknowledge an active alert (stops reminders for this episode)")
    ack.add_argument("alert_key")
    ack.add_argument("--note", default="")
    simulate = ops.add_parser("simulate", help="isolated scheduler simulation on a new synthetic database "
                                                "(never the configured database)")
    simulate.add_argument("--db", type=Path, required=True, help="synthetic database file to create")
    simulate.add_argument("--events", type=int, default=60)
    simulate.add_argument("--days", type=int, default=3)
    load = ops.add_parser("loadtest", help="deterministic load test on a new synthetic database "
                                          "(never the configured database)")
    load.add_argument("--db", type=Path, required=True, help="synthetic database file to create")
    load.add_argument("--events", type=int, required=True)
    load.add_argument("--report-dir", type=Path, default=Path("var") / "loadtests")
    load.add_argument("--seed", type=int, default=84)
    load.add_argument("--scenario", default="burst", help="burst, normal_week, weekend_rush, concert_announcements, "
                                                       "mass_updates, incomplete, research_heavy, overlapping_sites")
    ops.add_parser("capacity", help="proposed operating profiles and their modelled capacity (no database)")
    drill = ops.add_parser("recovery-drill", help="recovery exercise on a new synthetic database and a copy of its "
                                                  "backup (never the configured database)")
    drill.add_argument("--dir", type=Path, required=True)
    drill.add_argument("--events", type=int, default=30)
    cap = ops.add_parser("capacity-run", help="scenario runs for capacity planning on new synthetic databases "
                                              "(never the configured database)")
    cap.add_argument("--out", type=Path, required=True, help="folder for the synthetic databases")
    cap.add_argument("--report", type=Path, default=Path("var") / "capacity" / "capacity_report.json")
    cap.add_argument("--events", type=int, nargs="+", required=True)
    cap.add_argument("--scenario", nargs="+", default=["burst"])
    cap.add_argument("--profile", nargs="+", default=["current"], help="current, conservative, standard, high_volume")

    comparison = commands.add_parser("compare", help="shadow comparison with EventCPH (read-only)")
    comparison.add_argument("--calendar", type=Path, required=True)
    comparison.add_argument("--release", type=Path)
    comparison.add_argument("--report", type=Path, required=True)

    commands.add_parser("config", help="effective configuration (no secrets)")
    commands.add_parser("health", help="read-only health report; exit code 1 on failure").add_argument(
        "--deep", action="store_true", help="full integrity check instead of the quick check")
    migrations = commands.add_parser("migrate", help="schema migrations").add_subparsers(dest="migrate_command",
                                                                                        required=True)
    migrations.add_parser("status", help="applied, pending and unknown migrations (read-only)")
    migrations.add_parser("apply", help="back up the database, then apply pending migrations")
    backups = commands.add_parser("backup", help="database backups").add_subparsers(dest="backup_command",
                                                                                   required=True)
    backups.add_parser("create", help="consistent online backup with a manifest").add_argument("--label", default="")
    backups.add_parser("list")
    backups.add_parser("verify", help="integrity, checksum and schema compatibility").add_argument("file", type=Path)
    restore = backups.add_parser("restore", help="replace the database with a verified backup (scheduler stopped)")
    restore.add_argument("file", type=Path)
    restore.add_argument("--yes", action="store_true", help="confirm replacing the current database")
    backups.add_parser("prune", help="keep only the newest backups").add_argument("--keep", type=int, required=True)
    agents_cli.add_parsers(commands)
    web_cli.add_parsers(commands)
    media = commands.add_parser("media", help="central Media Engine (Phase 8.2)").add_subparsers(
        dest="media_command", required=True)
    media.add_parser("stats", help="counts by rights status and coverage")
    madd = media.add_parser("add", help="register a local image file (rights start as unknown)")
    madd.add_argument("file", type=Path)
    madd.add_argument("--title", default="")
    madd.add_argument("--alt", default="")
    madd.add_argument("--source", default="")
    madd.add_argument("--creator", default="")
    mrights = media.add_parser("rights", help="record a rights decision (documented approvals only)")
    mrights.add_argument("media_id")
    mrights.add_argument("--status", required=True, choices=("unknown", "pending_review", "approved", "rejected",
                                                            "expired", "revoked"))
    mrights.add_argument("--license-type", default="unknown")
    mrights.add_argument("--license-name", default="")
    mrights.add_argument("--license-url", default="")
    mrights.add_argument("--evidence", default="")
    mrights.add_argument("--attribution", default="")
    mrights.add_argument("--expires", default="")
    mrights.add_argument("--site", action="append", help="limit the permission to these site ids")
    mrights.add_argument("--note", default="")
    mlink = media.add_parser("link", help="attach an image to an event or article")
    mlink.add_argument("media_id")
    mlink.add_argument("--event")
    mlink.add_argument("--article")
    mlink.add_argument("--role", default="primary", choices=("primary", "gallery"))
    mlink.add_argument("--caption", default="")
    media.add_parser("import-legacy", help="Phase 5 image candidates -> media references (no downloads)")
    media.add_parser("sweep", help="mark approved images whose rights expired")
    ed = commands.add_parser("pipeline", help="editorial production line (Phase 8.3; deterministic)").add_subparsers(
        dest="editorial_command", required=True)
    ed.add_parser("schedules", help="create the scheduled editorial steps (idempotent)")
    ed.add_parser("dashboard", help="production-line counts")
    ed.add_parser("dossier", help="refresh and show an event's research dossier").add_argument("event_id")
    ed.add_parser("dossiers", help="refresh dossiers of upcoming site events")
    ed.add_parser("trends", help="scan for documented trend findings")
    ed.add_parser("plan", help="briefs from active trend findings (with similarity checks)")
    ed.add_parser("commission", help="start production of an approved brief").add_argument("brief_id")
    ed.add_parser("images", help="open image-research requests for targets without usable images")
    ed.add_parser("distribution", help="recalculate per-site eligibility (calculation only)")
    ed.add_parser("trace", help="where an article is in the production line").add_argument("content_id")
    ed.add_parser("exceptions", help="documented reasons a person is needed")
    edemo = ed.add_parser("demo-db", help="separate demo database showing the full production line")
    edemo.add_argument("--output", type=Path, default=Path("var") / "demo_editorial.sqlite3")
    edemo.add_argument("--replace", action="store_true")
    return parser


def _status(conn: sqlite3.Connection, settings: Settings) -> dict[str, Any]:
    def grouped(sql: str) -> dict[str, int]:
        return {row[0]: row[1] for row in conn.execute(sql)}

    def scalar(sql: str) -> int:
        return conn.execute(sql).fetchone()[0]

    return {
        "shadow_mode": settings.shadow_mode,
        "sites": {"total": scalar("SELECT COUNT(*) FROM sites"),
                  "active": scalar("SELECT COUNT(*) FROM sites WHERE active = 1")},
        "events": grouped("SELECT event_status, COUNT(*) FROM events GROUP BY event_status"),
        "events_needing_coordinates": scalar("SELECT COUNT(*) FROM events WHERE latitude IS NULL"),
        "venues": grouped("SELECT coordinate_status, COUNT(*) FROM venues GROUP BY coordinate_status"),
        "active_event_site_links": scalar("SELECT COUNT(*) FROM event_site_links WHERE active = 1"),
        "pending_duplicate_candidates": scalar(
            "SELECT COUNT(*) FROM duplicate_candidates WHERE status = 'pending'"),
        "jobs": grouped("SELECT state, COUNT(*) FROM jobs GROUP BY state"),
        "external_actions": grouped(
            "SELECT mode || ':' || state, COUNT(*) FROM external_actions GROUP BY mode, state"),
    }


def _run(args: argparse.Namespace, conn: sqlite3.Connection, settings: Settings, applied: list[str]) -> Any:
    extra = agents_cli.run(args, conn)
    if extra is NotImplemented:
        extra = web_cli.run(args, conn, settings, PROJECT_ROOT)
    if extra is NotImplemented:
        extra = _run_extra(args, conn, settings)
    if extra is not NotImplemented:
        return extra
    sites = SiteRegistry(conn)
    scheduler = Scheduler(conn)
    if args.command == "init":
        return {"database": str(settings.database_path), "applied_migrations": applied,
                "agents": AgentRegistry(conn).sync(actor="init")}
    if args.command == "status":
        return _status(conn, settings)
    if args.command == "distribute":
        distributor = Distributor(conn)
        result = (distributor.for_site(sites.resolve(args.site).site_id) if args.site
                  else distributor.for_all())
        return result.as_dict()
    if args.command == "site":
        if args.site_command == "add":
            return asdict(sites.add(args.domain, args.lat, args.lon, args.radius_km,
                                    active=not args.inactive, actor="cli", name=args.name, city=args.city))
        if args.site_command == "list":
            return [asdict(site) for site in sites.list()]
        if args.site_command == "overlaps":
            return geography.overlaps(conn)
        if args.site_command == "demo-db":
            from .public import demo
            return demo.build(settings.database_path, args.output, replace=args.replace)
        if args.site_command == "style":
            from . import site_design
            changes = site_design.apply(conn) if args.apply else []
            return {"changes": changes, **site_design.summary(site_design.audit(conn))}
        if args.site_command == "serve":
            from .public.app import PublicEngine
            from .public.server import serve
            operations.configure_logging(settings.logs)
            engine = PublicEngine(settings, dev_hosts=True, dev_port=args.port)
            print(f"Event Universe websites on http://localhost:{args.port}/ (one engine for every site; "
                  f"open http://<domain>.localhost:{args.port}/). Ctrl+C to stop.", flush=True)
            try:
                serve(engine, args.host, args.port)
            except KeyboardInterrupt:
                pass
            return {"stopped": True}
        current = sites.resolve(args.site)
        if args.site_command == "config":
            return {kind: value for kind, value in ConfigStore(conn).effective_all(current.site_id).items()}
        if args.site_command in ("update", "preview"):
            target = (current.latitude if args.lat is None else args.lat,
                      current.longitude if args.lon is None else args.lon,
                      current.radius_km if args.radius_km is None else args.radius_km)
            if args.site_command == "preview":
                return geography.preview(conn, current.site_id, *target)
            geography.apply(conn, current.site_id, *target, expected_version=current.version, actor="cli")
            return asdict(sites.get(current.site_id))
        return asdict(sites.set_active(args.site, args.site_command == "enable", actor="cli"))
    if args.command == "venue":
        venues = VenueRegistry(conn)
        if args.venue_command == "seed":
            return venues.seed(load_seed_file(args.file), actor="seed:" + args.file.name)
        if args.venue_command == "missing":
            return [{"venue_id": v["venue_id"], "name": v["name"], "city": v["city"],
                     "status": v["coordinate_status"]} for v in venues.missing_coordinates()]
        venues.set_coordinates(args.venue_id, args.lat, args.lon, source="manual",
                               status="verified" if args.verified else "unverified", confidence=1.0,
                               actor="cli", reason=args.reason)
        return dict(venues.get(args.venue_id))
    if args.command == "import-register":
        summary = EventRegisterImporter(conn).run(args.file)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(import_report(conn, summary.batch_id), encoding="utf-8")
        return asdict(summary)
    if args.command == "ad-placements":
        from .importers import eventcph
        return {"extended": eventcph.extend_placements(conn)}
    if args.command == "import-eventcph":
        from .importers import eventcph
        return eventcph.run_for_domain(conn, settings, args.domain, base_url=args.base_url,
                                       images=not args.no_images).as_dict()
    if args.command == "ingest":
        source = available_sources()[args.source]()
        summary = IngestionEngine(conn).run(source, http_fetchers(conn)(source))
        return {key: value for key, value in asdict(summary).items() if key != "event_ids"}
    if args.command == "schedule":
        command = args.schedule_command
        if command == "ensure-defaults":
            return {"created": ensure_default_schedules(scheduler, interval=timedelta(hours=args.hours))}
        if command == "list":
            return [dict(row) for row in conn.execute("SELECT * FROM schedules ORDER BY schedule_id")]
        if command in ("enable", "disable"):
            scheduler.set_enabled(args.schedule_id, command == "enable")
        elif command == "interval":
            scheduler.set_interval(args.schedule_id, timedelta(hours=args.hours))
        else:
            scheduler.set_paused(command == "pause")
        return {"ok": True}
    if args.command == "run":
        return _operate(args, conn, settings, scheduler)
    if args.command == "watchdog":
        return asdict(scheduler.watchdog())
    if args.command == "compare":
        external = load_calendar(args.calendar) + (load_release(args.release) if args.release else [])
        result = compare(conn, external)
        inputs = [str(args.calendar)] + ([str(args.release)] if args.release else [])
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(render_report(conn, result, generated_at=iso(utc_now()), inputs=inputs),
                               encoding="utf-8")
        return {"exact": sum(m.kind == "exact" for m in result.matches),
                "probable": sum(m.kind == "probable" for m in result.matches),
                "only_eventcph": len(result.only_eventcph), "only_universe": len(result.only_universe)}
    raise AssertionError(args.command)


def _operate(args: argparse.Namespace, conn: sqlite3.Connection, settings: Settings, scheduler: Scheduler) -> Any:
    """Single-instance, logged scheduler cycle(s). Shadow mode is never switched off here."""
    var_dir = settings.database_path.resolve().parent
    operations.configure_logging(settings.logs)
    worker = Worker(conn, {INGEST_JOB: ingest_handler(conn, http_fetchers(conn)),
                           AGENT_CYCLE_JOB: agent_cycle_handler(conn), **editorial_handlers(conn)})
    try:
        with operations.single_instance(var_dir / "event-universe.lock"):
            from . import recovery
            if recovery.enabled(conn):  # off by default (agent setting operational_recovery)
                recovery.recover_runs(conn, utc_now(), stale_after=timedelta(0))
                recovery.recover_jobs(conn, utc_now())
            outbox = settings.logs / "notifications.jsonl"
            if not args.loop:
                result = operations.run_operation(conn, scheduler, worker, settings=settings, outbox=outbox)
                _scheduled_quality_scan(conn)
                _scheduled_media_sweep(conn)
                _scheduled_contact_purge(conn)
                _scheduled_social(conn, settings)
                return result
            while True:
                operations.run_operation(conn, scheduler, worker, command="run --loop", settings=settings,
                                         outbox=outbox)
                _scheduled_social(conn, settings)
                time.sleep(args.tick_seconds)
    except operations.AlreadyRunning as exc:
        operations.record_skipped(conn, str(exc))
        return {"status": "skipped", "reason": str(exc)}


def _scheduled_social(conn: sqlite3.Connection, settings: Settings) -> None:
    """Send queued social posts for the channels the owner switched live; a failure never breaks the run."""
    import logging
    try:
        from . import social
        social.send_due(conn, backup_dir=settings.backup_dir)
    except Exception:  # noqa: BLE001
        logging.getLogger("event_universe.social").exception("sending social posts failed")


def _scheduled_quality_scan(conn: sqlite3.Connection) -> None:
    """Refresh quality findings at most every few hours; a failure is logged and never breaks the scheduler run."""
    import logging
    last = conn.execute("SELECT MAX(started_at) FROM quality_runs").fetchone()[0]
    if last and utc_now() - datetime.fromisoformat(last) < QUALITY_SCAN_EVERY:
        return
    try:
        QualityEngine(conn).scan(actor="scheduler")
    except Exception:  # noqa: BLE001
        logging.getLogger("event_universe.quality").exception("quality scan failed")


def _scheduled_media_sweep(conn: sqlite3.Connection) -> None:
    """Record expired image rights (rendering already hides them); never breaks the scheduler run."""
    import logging
    try:
        from .media.registry import MediaRegistry
        MediaRegistry(conn).sweep_expired(actor="scheduler")
    except Exception:  # noqa: BLE001
        logging.getLogger("event_universe.media").exception("media expiry sweep failed")


def _scheduled_contact_purge(conn: sqlite3.Connection) -> None:
    """Delete handled contact-form messages after the retention period of the privacy policy."""
    import logging
    try:
        from . import contact
        contact.purge(conn)
    except Exception:  # noqa: BLE001
        logging.getLogger("event_universe.contact").exception("contact message retention failed")


def _editorial(args: argparse.Namespace, conn: sqlite3.Connection, settings: Settings) -> Any:
    from .intelligence import distribution as content_distribution, pipeline
    from .intelligence.dossiers import Dossiers
    from .intelligence.image_research import ImageResearch
    from .intelligence.planning import Planner
    from .intelligence.trends import Trends

    sub, now = args.editorial_command, utc_now()
    today = now.astimezone().date()
    if sub == "schedules":
        return {"created": pipeline.ensure_editorial_schedules(Scheduler(conn), now=now),
                "schedules": pipeline.schedule_overview(conn)}
    if sub == "dashboard":
        return pipeline.dashboard(conn, now=now)
    if sub == "dossier":
        dossier, created = Dossiers(conn).refresh(args.event_id, actor="cli")
        return {"new_version": created, **dossier}
    if sub == "dossiers":
        return Dossiers(conn).refresh_upcoming(today=today.isoformat(), actor="cli")
    if sub == "trends":
        return Trends(conn).scan(today=today, actor="cli")
    if sub == "plan":
        return Planner(conn).from_findings(actor="cli")
    if sub == "commission":
        from .agents.orchestrator import Orchestrator
        AgentRegistry(conn).sync(actor="cli")
        return Planner(conn).commission(args.brief_id, actor="cli", orchestrator=Orchestrator(conn))
    if sub == "images":
        return ImageResearch(conn).identify_needs(today=today, actor="cli")
    if sub == "distribution":
        return content_distribution.compute_all(conn, today=today)
    if sub == "trace":
        return pipeline.article_trace(conn, args.content_id, today=today)
    if sub == "exceptions":
        return pipeline.human_exceptions(conn, today=today)
    from .intelligence import demo
    return demo.build(args.output, replace=args.replace, real_database=settings.database_path)


def _handled() -> set[str]:
    return {INGEST_JOB, AGENT_CYCLE_JOB, *NOTIFICATION_JOBS, *EDITORIAL_JOBS}


def _run_extra(args: argparse.Namespace, conn: sqlite3.Connection, settings: Settings) -> Any:
    command = args.command
    if command == "pipeline":
        return _editorial(args, conn, settings)
    if command == "media":
        from .media.registry import MediaRegistry
        from .media.store import LocalMediaStore
        registry = MediaRegistry(conn, LocalMediaStore(settings.media))
        sub = args.media_command
        if sub == "stats":
            return registry.stats()
        if sub == "add":
            media_id, created = registry.register_file(
                args.file.read_bytes(), actor="cli", title=args.title, filename=args.file.name,
                source_name=args.source, creator=args.creator, alt_text=args.alt)
            return {"media_id": media_id, "created": created}
        if sub == "rights":
            status = registry.set_rights(
                args.media_id, args.status, actor="cli", license_type=args.license_type,
                license_name=args.license_name, license_url=args.license_url or None, evidence=args.evidence,
                attribution=args.attribution, expires_at=args.expires or None, allowed_sites=args.site,
                note=args.note)
            return {"media_id": args.media_id, "status": status}
        if sub == "link":
            if bool(args.event) == bool(args.article):
                raise ValueError("give exactly one of --event or --article")
            target = ("event", args.event) if args.event else ("article", args.article)
            registry.link(args.media_id, *target, actor="cli", role=args.role, caption=args.caption)
            return {"linked": f"{target[0]}:{target[1]}"}
        if sub == "import-legacy":
            return registry.import_legacy(actor="cli")
        return {"expired": registry.sweep_expired(actor="cli")}
    if command == "venue" and args.venue_command in ("report", "verify", "geocode"):
        venues = VenueRegistry(conn)
        if args.venue_command == "verify":
            venues.mark_verified(args.venue_id, actor="cli", reason=args.reason)
            return dict(venues.get(args.venue_id))
        if args.venue_command == "report":
            return [dict(row) for row in conn.execute(
                "SELECT name, city, address, postal_code, latitude, longitude, coordinate_source, "
                "coordinate_confidence, coordinate_status, verification_status, address_ref FROM venues ORDER BY name")]
        providers = build_geocoders(args.provider or ["dar"], os.environ)
        details: list[dict] = []
        counts = GeocodingService(conn, providers).geocode_venues(
            venues, limit=args.limit, details=details,
            replace_sources=("seed_approximate",) if args.replace_approximate else ())
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps({"counts": counts, "venues": details}, indent=2,
                                              ensure_ascii=False), encoding="utf-8")
        return {"counts": counts, "venues": details}
    if command == "source":
        store = EventStore(conn)
        if args.source_command == "list":
            return [dict(row) | {"precedence": {p["field"]: p["priority"] for p in conn.execute(
                "SELECT field, priority FROM field_precedence WHERE source_id = ?", (row["source_id"],))}}
                    for row in conn.execute("SELECT source_id, name, kind, trust_rank, editorial, active "
                                            "FROM event_sources ORDER BY source_id")]
        if args.source_command == "precedence":
            store.set_precedence(args.field, args.source_id, args.priority)
            return {"ok": True}
        enable = args.source_command == "enable"
        cursor = conn.execute("UPDATE event_sources SET active = ? WHERE source_id = ?",
                              (int(enable), args.source_id))
        if cursor.rowcount != 1:
            raise ValueError(f"unknown source {args.source_id!r}")
        schedule_id = f"ingest:{args.source_id}"
        if conn.execute("SELECT 1 FROM schedules WHERE schedule_id = ?", (schedule_id,)).fetchone():
            Scheduler(conn).set_enabled(schedule_id, enable)
        return {"source_id": args.source_id, "active": enable}
    if command == "review":
        queue = ReviewQueue(conn)
        if args.review_command == "list":
            return [dict(row) for row in queue.pending()]
        return dict(queue.resolve(args.review_id, accept=args.review_command == "accept", actor="cli",
                                  note=args.note))
    if command == "set-display-title":
        store = EventStore(conn)
        store.set_display_title(args.event_id, args.title, actor="cli")
        return dict(store.get(args.event_id))
    if command == "quality":
        report = quality_report.build_report(conn, limit=args.limit)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(quality_report.render_markdown(report), encoding="utf-8")
            return {c.key: c.count for c in report.checks}
        return report.to_dict()
    if command == "backlog":
        return operations.backlog_dicts(conn, _handled())
    if command == "quality-scan":
        return QualityEngine(conn).scan(actor="cli")
    if command == "alerts":
        return operations.evaluate_alerts(conn, Scheduler(conn), _handled())
    if command == "ops":
        spec = wintask.TaskSpec(PROJECT_ROOT, getattr(args, "minutes", 15))
        action = args.ops_command
        if action == "status":
            try:
                task = wintask.query()
            except wintask.TaskError as exc:
                task = {"error": str(exc)}
            return {"recent_runs": operations.recent_runs(conn), "watchdog": asdict(Scheduler(conn).watchdog()),
                    "alerts": [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE resolved_at IS NULL")],
                    "backlog": operations.backlog_dicts(conn, _handled()), "scheduled_task": task}
        if action == "recovery":
            from . import recovery
            return recovery.status(conn)
        if action == "quotas":
            from . import quotas
            return quotas.status(conn)
        if action == "notifications":
            from . import notifications
            return notifications.history(conn)
        if action == "ack":
            from . import notifications
            return notifications.acknowledge(conn, args.alert_key, actor="cli", note=args.note)
        if action == "install-task":
            return {"output": wintask.install(spec), "task": wintask.query()}
        if action == "uninstall-task":
            return {"output": wintask.uninstall()}
        if action == "run-task":
            return {"output": wintask.run_now()}
        return {"output": wintask.set_enabled(action == "enable-task")}
    return NotImplemented


def _platform(args: argparse.Namespace, conn: sqlite3.Connection, settings: Settings) -> Any:
    command = args.command
    if command == "config":
        return {"environment": settings.environment, "database": str(settings.database_path),
                "shadow_mode": settings.shadow_mode, "auto_migrate": settings.auto_migrate,
                "cookie_secure": settings.cookie_secure, "trust_proxy": settings.trust_proxy,
                "backups": str(settings.backups), "logs": str(settings.logs), "problems": settings.problems()}
    if command == "health":
        return health.report(conn, settings, deep=args.deep)
    if command == "migrate":
        status = migration_status(conn)
        if args.migrate_command == "status":
            return status
        if status["unknown"] or status["changed"]:
            raise MigrationError("the database does not match this code; refusing to migrate")
        safety = _pre_migration_backup(conn, settings, status)
        return {"backup": safety, "applied": migrate(conn)}
    if command == "backup":
        action = args.backup_command
        if action == "create":
            return {"created": backup.create(conn, settings.backups, label=args.label).name}
        if action == "list":
            return backup.listing(settings.backups)
        if action == "verify":
            return backup.verify(_backup_path(args.file, settings))
        if action == "prune":
            return {"removed": backup.prune(settings.backups, args.keep)}
        if not args.yes:
            raise ValueError("restore replaces the current database; repeat with --yes to confirm")
        return backup.restore(_backup_path(args.file, settings), settings.database_path, settings.backups,
                              lock_path=settings.database_path.resolve().parent / "event-universe.lock")
    return NotImplemented


def _backup_path(path: Path, settings: Settings) -> Path:
    return path if path.is_absolute() or path.exists() else settings.backups / path


def _pre_migration_backup(conn: sqlite3.Connection, settings: Settings, status: dict) -> str | None:
    """A database that already has data gets a labelled copy before any pending migration runs."""
    if not status["pending"] or not status["applied"] or str(settings.database_path) == ":memory:":
        return None
    return backup.create(conn, settings.backups, label="pre-migration").name


PLATFORM_COMMANDS = {"config", "health", "migrate", "backup"}


def _prepare(args: argparse.Namespace, conn: sqlite3.Connection, settings: Settings) -> list[str]:
    """Local profile: migrate implicitly (unchanged, now with a safety backup first) unless
    EVENT_UNIVERSE_AUTO_MIGRATE=0. Without auto-migration (and in online profiles) `init` only creates a new database
    and only `migrate apply` changes an existing one; every other command, including `web serve` and `site serve`,
    refuses to run against a pending schema."""
    if args.command in PLATFORM_COMMANDS:
        return []
    status = migration_status(conn)
    if status["unknown"]:
        raise MigrationError(f"the database was migrated by newer code ({', '.join(status['unknown'])}); "
                             f"update the code before running it")
    if not status["pending"]:
        return migrate(conn)  # still verifies checksums
    if settings.auto_migrate or (args.command == "init" and not status["applied"]):
        _pre_migration_backup(conn, settings, status)
        return migrate(conn)
    raise MigrationError(f"{len(status['pending'])} pending migration(s) ({', '.join(status['pending'])}); "
                         f"automatic migration is off, run `migrate apply` first")


def _synthetic(args: argparse.Namespace) -> Any:
    """Simulation and load test create their own synthetic database; the configured one is never opened."""
    if args.ops_command == "simulate":
        from . import simulation
        return simulation.run(args.db, events=args.events, days=args.days)
    if args.ops_command == "recovery-drill":
        from . import recovery
        return recovery.drill(args.dir, events=args.events)
    if args.ops_command == "capacity":
        from . import capacity
        return capacity.overview()
    if args.ops_command == "capacity-run":
        from . import capacity
        plan = [{"events": n, "scenario": s, "profile": None if p == "current" else p}
                for p in args.profile for s in args.scenario for n in args.events]
        report = capacity.run_matrix(args.out, plan, args.report)
        return {"report": str(args.report), "runs": {k: {"drained": v["drained"], "hours": v["simulated_hours"],
                                                         "failed": v["failed_runs"], "integrity": v["integrity"]}
                                                     for k, v in report["runs"].items()}}
    from . import loadtest
    result = loadtest.run(args.db, args.events, seed=args.seed, report_dir=args.report_dir, scenario=args.scenario)
    return {k: v for k, v in result.items() if k != "snapshots"}


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "ops" and args.ops_command in ("simulate", "loadtest", "capacity", "capacity-run",
                                                      "recovery-drill"):
        from .synthetic import IsolationError
        try:
            output = _synthetic(args)
        except (IsolationError, ValueError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
        return 0 if output.get("passed", True) else 1
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    conn = connect(settings.database_path)
    from . import ai_setup
    ai_setup.apply_env(settings.backup_dir)
    try:
        applied = _prepare(args, conn, settings)
        output = _platform(args, conn, settings)
        if output is NotImplemented:
            output = _run(args, conn, settings, applied)
    except (SiteError, VenueError, EventError, SchedulerError, SourceBusy, ReviewError, GeocoderError,
            wintask.TaskError, ProviderUnavailable, ProviderFailed, LimitReached, ValueError, OSError,
            MigrationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
    return 1 if args.command == "health" and output["status"] == "fail" else 0
