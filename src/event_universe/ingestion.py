from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from . import audit
from .db import iso, transaction, utc_now
from .events import EventError, EventStore
from .jobs import sanitize_error
from .sources.base import EventSource, Fetcher

RUN_LEASE = timedelta(minutes=30)


class SourceBusy(RuntimeError):
    pass


@dataclass
class RunSummary:
    run_id: str
    source_id: str
    status: str
    requests: int = 0
    not_modified: int = 0
    observed: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    possible_duplicates: int = 0
    rejected: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)
    event_ids: list[str] = field(default_factory=list)


class IngestionEngine:
    """Runs one source end to end: discover → validate/normalize → identity → store → distribute.

    Depends only on the EventSource/Fetcher interfaces, never on a concrete scraper.
    """

    def __init__(self, conn: sqlite3.Connection, store: EventStore | None = None):
        self.conn = conn
        self.store = store or EventStore(conn)

    def run(self, source: EventSource, fetcher: Fetcher, *, job_id: str | None = None,
            now: datetime | None = None) -> RunSummary:
        info = source.info
        self.store.register_source(info.source_id, info.name, info.kind, base_url=info.base_url,
                                   trust_rank=info.trust_rank, now=now)
        summary = RunSummary(self._start(info.source_id, job_id, now), info.source_id, "running")
        try:
            discovery = source.discover(fetcher)
        except Exception as exc:  # a broken scraper must never take down the scheduler
            summary.errors.append({"stage": "discover", "url": info.base_url, "error": sanitize_error(exc)})
            summary.status = "failed"
            return self._finish(summary, fetcher, now)
        summary.errors.extend({"stage": "parse", "url": issue.url, "error": issue.error}
                              for issue in discovery.issues)
        for item in discovery.events:
            summary.observed += 1
            try:
                result = self.store.ingest(item, actor=f"ingest:{info.source_id}", now=now)
            except EventError as exc:
                summary.rejected += 1
                summary.errors.append({"stage": "validate", "url": item.source_url or "",
                                       "error": sanitize_error(exc)})
                continue
            summary.event_ids.append(result.event_id)
            key = "possible_duplicates" if result.outcome == "possible_duplicate" else result.outcome
            setattr(summary, key, getattr(summary, key) + 1)
        if summary.errors:
            summary.status = "failed" if summary.observed == 0 else "partial"
        else:
            summary.status = "succeeded"
        return self._finish(summary, fetcher, now)

    def _start(self, source_id: str, job_id: str | None, now: datetime | None) -> str:
        now_dt = now or utc_now()
        now_s = iso(now_dt)
        run_id = str(uuid.uuid4())
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE source_runs SET status = 'interrupted', finished_at = ?, "
                "errors_json = json_array(json_object('stage', 'recovery', 'error', 'lease expired')) "
                "WHERE source_id = ? AND status = 'running' AND lease_expires_at < ?",
                (now_s, source_id, now_s))
            try:
                self.conn.execute(
                    "INSERT INTO source_runs(run_id, source_id, job_id, status, started_at, lease_expires_at) "
                    "VALUES (?, ?, ?, 'running', ?, ?)",
                    (run_id, source_id, job_id, now_s, iso(now_dt + RUN_LEASE)))
            except sqlite3.IntegrityError:
                raise SourceBusy(f"source {source_id} already has a running ingestion") from None
        return run_id

    def _finish(self, summary: RunSummary, fetcher: Fetcher, now: datetime | None) -> RunSummary:
        summary.requests = fetcher.requests
        summary.not_modified = fetcher.not_modified
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE source_runs SET status = ?, finished_at = ?, requests = ?, not_modified = ?, "
                "observed = ?, created = ?, updated = ?, unchanged = ?, possible_duplicates = ?, "
                "rejected = ?, errors_json = ? WHERE run_id = ?",
                (summary.status, iso(now or utc_now()), summary.requests, summary.not_modified,
                 summary.observed, summary.created, summary.updated, summary.unchanged,
                 summary.possible_duplicates, summary.rejected,
                 json.dumps(summary.errors, ensure_ascii=False), summary.run_id))
            audit.record(self.conn, "ingestion", f"source_run.{summary.status}", "source", summary.source_id,
                         {k: v for k, v in asdict(summary).items() if k not in ("errors", "event_ids")}, now)
        return summary
