"""Incremental operational review (Phase 8.6).

The daily operations review (Platform Director) needs the data-quality counts. All but one are indexed aggregates
that cost milliseconds; the pairwise check "same title and venue on different dates" compares events with each other.
That check is maintained incrementally: only events created or changed since the last checkpoint are paired again
(both sides of every pair), and the set of conflicting pairs is carried in the checkpoint.

Checkpoint: one knowledge entry (`operational_summary`, `review:checkpoint`) with the cursor (updated_at, event_id),
the pairs and whether the pass completed. Each batch saves a checkpoint, so a stopped process resumes where it was;
an interrupted batch is simply processed again (pairing is idempotent). A full pass runs when there is no checkpoint,
the rules changed, or the last full pass is older than ``FULL_EVERY``. Editorial rules are untouched."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from .agents.knowledge import KnowledgeStore
from .db import iso, utc_now
from .quality import DATE_CONFLICT_JOIN, QualityReport, build_report

RULES_VERSION = 1
BATCH = 500
FULL_EVERY = timedelta(days=7)
KIND, SUBJECT = "operational_summary", "review:checkpoint"
# Critical first, so a person reads the urgent part of the review before the informational rest.
PRIORITY = {"missing_provenance": 0, "events_without_coordinates": 1, "disputed_events": 2, "pending_reviews": 3,
            "duplicate_candidates": 4, "missing_official_url": 5, "venues_without_coordinates": 6,
            "unverified_venues": 7, "date_conflicts": 8, "low_confidence_locations": 9, "events_without_start_time": 10,
            "cancelled_events": 11}


def load_checkpoint(conn: sqlite3.Connection, now: datetime | None = None) -> dict | None:
    entry = KnowledgeStore(conn).get(KIND, SUBJECT, now=now)
    return entry["content"] if entry else None


def _save(conn: sqlite3.Connection, state: dict, now: datetime) -> None:
    KnowledgeStore(conn).add(KIND, SUBJECT, state, provenance={"module": "ops_review", "version": RULES_VERSION},
                             agent_id="platform-director", now=now)


def _pairs_touching(conn: sqlite3.Connection, event_ids: list[str]) -> set[tuple[str, str]]:
    ids = json.dumps(event_ids)
    rows = conn.execute(f"SELECT a.event_id, b.event_id {DATE_CONFLICT_JOIN} WHERE a.event_id IN (SELECT value FROM "
                        f"json_each(?)) OR b.event_id IN (SELECT value FROM json_each(?))", (ids, ids)).fetchall()
    return {(r[0], r[1]) for r in rows}


def run(conn: sqlite3.Connection, *, now: datetime | None = None, full: bool = False, batch: int = BATCH,
        stop_after_batches: int | None = None) -> dict:
    """Bring the checkpoint up to date. ``stop_after_batches`` simulates an interruption (tests, drills)."""
    now = now or utc_now()
    cp = load_checkpoint(conn, now)
    if full or cp is None or cp.get("version") != RULES_VERSION or (
            cp.get("complete") and now - datetime.fromisoformat(cp["full_at"]) > FULL_EVERY):
        state = {"version": RULES_VERSION, "mode": "full", "since": "", "cursor": ["", ""], "pairs": [],
                 "complete": False, "full_at": iso(now), "started_at": iso(now), "processed": 0, "batches": 0}
    elif not cp.get("complete"):
        state = {**cp, "resumed": cp.get("resumed", 0) + 1}
    else:
        # A cursor in the checkpoint's own (still open) second is re-read: a change in that second after the pass
        # must not be missed. A cursor in a closed second continues strictly after it.
        cursor = cp["cursor"] if cp.get("closed") else [cp["cursor"][0], ""]
        state = {**cp, "mode": "incremental", "since": cp["cursor"][0], "cursor": cursor,
                 "complete": False, "started_at": iso(now), "processed": 0, "batches": 0, "resumed": 0}
    pairs = {tuple(p) for p in state["pairs"]}
    done = 0
    while True:
        rows = conn.execute(
            "SELECT event_id, updated_at FROM events WHERE updated_at > ? OR (updated_at = ? AND event_id > ?) "
            "ORDER BY updated_at, event_id LIMIT ?", (state["cursor"][0], state["cursor"][0], state["cursor"][1],
                                                      batch)).fetchall()
        if not rows:
            break
        ids = [r[0] for r in rows]
        touched = set(ids)
        pairs = {p for p in pairs if p[0] not in touched and p[1] not in touched} | _pairs_touching(conn, ids)
        state.update(cursor=[rows[-1][1], rows[-1][0]], pairs=sorted(pairs), processed=state["processed"] + len(ids),
                     batches=state["batches"] + 1)
        _save(conn, state, now)
        done += 1
        if stop_after_batches is not None and done >= stop_after_batches:
            return {**_summary(state), "interrupted": True}
    if pairs:  # an event that disappeared (merged duplicate) cannot keep a pair alive
        alive = {r[0] for r in conn.execute("SELECT event_id FROM events WHERE event_id IN (SELECT value FROM "
                                            "json_each(?))", (json.dumps(sorted({e for p in pairs for e in p})),))}
        pairs = {p for p in pairs if p[0] in alive and p[1] in alive}
    state.update(pairs=sorted(pairs), complete=True, finished_at=iso(now), closed=state["cursor"][0] < iso(now))
    _save(conn, state, now)
    return {**_summary(state), "interrupted": False}


def _summary(state: dict) -> dict:
    return {"mode": state["mode"], "processed": state["processed"], "batches": state["batches"],
            "date_conflicts": len(state["pairs"]), "resumed": state.get("resumed", 0), "complete": state["complete"]}


def report(conn: sqlite3.Connection, *, now: datetime | None = None, limit: int = 5) -> tuple[QualityReport, dict]:
    """The review's quality report: incremental pairs, indexed aggregates for everything else, critical first."""
    progress = run(conn, now=now)
    result = build_report(conn, limit=limit, now=now, precomputed={"date_conflicts": progress["date_conflicts"]})
    result.checks.sort(key=lambda c: (c.severity != "warning", PRIORITY.get(c.key, 99)))
    return result, progress
