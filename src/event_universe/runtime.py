"""Wiring of sources, ingestion and scheduler for the operational process."""
from __future__ import annotations

import sqlite3
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from .ingestion import IngestionEngine
from .jobs import Job
from .scheduler import Handler, Scheduler
from .sources import available_sources
from .sources.base import EventSource, Fetcher
from .sources.http import HttpFetcher

INGEST_JOB = "ingest_source"
DEFAULT_INTERVAL = timedelta(hours=24)
FetcherFactory = Callable[[EventSource], Fetcher]


def http_fetchers(conn: sqlite3.Connection) -> FetcherFactory:
    def make(source: EventSource) -> Fetcher:
        accept = getattr(source, "accept_types", None)
        if accept:
            return HttpFetcher(conn, source.info.source_id, source.policy, accept_types=accept)
        return HttpFetcher(conn, source.info.source_id, source.policy)
    return make


def ingest_handler(conn: sqlite3.Connection, fetchers: FetcherFactory,
                   sources: Mapping[str, Callable[[], EventSource]] | None = None) -> Handler:
    registry = dict(sources or available_sources(conn))

    def handle(job: Job) -> Mapping[str, Any]:
        source_id = job.payload.get("source_id")
        if source_id not in registry and sources is None:
            registry.update(available_sources(conn))  # a source the agents added since the worker started
        if source_id not in registry:
            raise ValueError(f"unknown source {source_id!r}")
        state = conn.execute("SELECT active FROM event_sources WHERE source_id = ?", (source_id,)).fetchone()
        if state is not None and not state["active"]:
            return {"skipped": f"source {source_id} is disabled"}
        source = registry[source_id]()
        summary = IngestionEngine(conn).run(source, fetchers(source), job_id=job.job_id)
        result = {key: value for key, value in asdict(summary).items() if key not in ("event_ids", "errors")}
        from .web_sources import record_run
        record_run(conn, source_id, summary)
        if summary.status == "failed":
            # Raising lets the job queue retry with backoff; the run row keeps the details.
            raise RuntimeError(f"ingestion of {source_id} failed: {summary.errors[:3]}")
        # New events known only by their town reach their sites now, not at the next geography run.
        from .placement import place_by_town
        result["placed_by_town"] = place_by_town(conn)["linked"]
        return result

    return handle


def ensure_default_schedules(scheduler: Scheduler, *, interval: timedelta = DEFAULT_INTERVAL,
                             now: datetime | None = None) -> list[str]:
    created = []
    for source_id in sorted(available_sources(scheduler.conn)):
        if scheduler.ensure(f"ingest:{source_id}", INGEST_JOB, {"source_id": source_id}, interval, now=now):
            created.append(source_id)
    return created
