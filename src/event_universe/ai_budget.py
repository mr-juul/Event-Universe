"""Persistent, transactional AI spending control (Phase 7.1, ADR-0054).

Every real provider request is *reserved* before it is sent: the worst-case cost (all permitted input tokens at the
highest input rate plus all permitted output tokens) must fit under the per-request ceiling, the Phase 7.1 test
ceiling (for smoke tests) and the cumulative Phase 7 ceiling. Reservations are written in a ``BEGIN IMMEDIATE``
transaction, so two processes cannot both pass the check, and only one request may be in flight at a time.

After the call the reservation is replaced by the actual cost computed from the reported usage. If the usage or
the outcome is unknown, the reserved amount stays counted and *every* further request is blocked until the owner
reconciles the record against the provider's usage dashboard. Ceilings can be lowered but never raised: a database
trigger rejects any increase and any deletion. Nothing here ever stores credentials or prompt/response payloads."""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from . import audit
from .db import iso, transaction, utc_now

LIMIT_KEYS = ("phase7_total_usd", "phase71_test_usd", "per_request_usd")
PRICING_KEYS = ("input_per_1m", "cached_input_per_1m", "cache_write_per_1m", "output_per_1m")
STALE_RESERVATION = timedelta(minutes=10)


class BudgetError(ValueError):
    """A request was refused before anything was sent."""


@dataclass(frozen=True)
class Pricing:
    input_per_1m: float
    cached_input_per_1m: float
    cache_write_per_1m: float
    output_per_1m: float
    long_context_threshold: int | None = None
    long_context_input_multiplier: float = 1.0
    long_context_output_multiplier: float = 1.0
    source: str = ""
    checked_at: str = ""

    @classmethod
    def from_config(cls, config: dict) -> "Pricing":
        """Fail closed: missing, non-numeric or negative prices mean the request cannot be costed and is refused."""
        raw = config.get("pricing")
        if not isinstance(raw, dict):
            raise BudgetError("no pricing is configured for this model; refusing to send a request")
        values = {}
        for key in PRICING_KEYS:
            value = raw.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or not math.isfinite(value):
                raise BudgetError(f"pricing field {key!r} is missing or invalid; refusing to send a request")
            values[key] = float(value)
        return cls(**values, long_context_threshold=raw.get("long_context_threshold"),
                   long_context_input_multiplier=float(raw.get("long_context_input_multiplier", 1.0)),
                   long_context_output_multiplier=float(raw.get("long_context_output_multiplier", 1.0)),
                   source=str(raw.get("source", "")), checked_at=str(raw.get("checked_at", "")))

    def as_dict(self) -> dict:
        return dict(self.__dict__)

    def worst_case(self, max_input_tokens: int, max_output_tokens: int) -> float:
        rate_in = max(self.input_per_1m, self.cache_write_per_1m, self.cached_input_per_1m)
        in_mult = out_mult = 1.0
        if self.long_context_threshold is not None and max_input_tokens > self.long_context_threshold:
            in_mult, out_mult = self.long_context_input_multiplier, self.long_context_output_multiplier
        cost = (max_input_tokens * rate_in * in_mult + max_output_tokens * self.output_per_1m * out_mult) / 1_000_000
        return math.ceil(cost * 1_000_000) / 1_000_000

    def actual(self, input_tokens: int, cached_tokens: int, cache_write_tokens: int, output_tokens: int) -> float:
        uncached = max(input_tokens - cached_tokens - cache_write_tokens, 0)
        in_mult = out_mult = 1.0
        if self.long_context_threshold is not None and input_tokens > self.long_context_threshold:
            in_mult, out_mult = self.long_context_input_multiplier, self.long_context_output_multiplier
        cost = ((uncached * self.input_per_1m + cached_tokens * self.cached_input_per_1m
                 + cache_write_tokens * self.cache_write_per_1m) * in_mult
                + output_tokens * self.output_per_1m * out_mult) / 1_000_000
        return round(cost, 8)


@dataclass(frozen=True)
class Reservation:
    request_id: str
    reserved_usd: float
    reused: bool = False


def limits(conn: sqlite3.Connection) -> dict[str, float]:
    return {r["key"]: r["value_usd"] for r in conn.execute("SELECT key, value_usd FROM ai_budget_limits")}


def agent_calls_authorized(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT granted FROM ai_authorizations WHERE key = 'agent_calls'").fetchone()
    return bool(row and row["granted"])


_COMMITTED = ("COALESCE(SUM(CASE cost_status WHEN 'actual' THEN actual_usd WHEN 'zero' THEN 0 "
              "ELSE reserved_usd END), 0)")


def committed(conn: sqlite3.Connection, scope: str | None = None) -> float:
    """Spent plus still-reserved plus unknown amounts. Unknown costs count at their full reservation."""
    if scope is None:
        return conn.execute(f"SELECT {_COMMITTED} FROM ai_requests").fetchone()[0]
    return conn.execute(f"SELECT {_COMMITTED} FROM ai_requests WHERE budget_scope = ?", (scope,)).fetchone()[0]


def summary(conn: sqlite3.Connection) -> dict:
    lim = limits(conn)
    total, test = committed(conn), committed(conn, "phase71_test")
    row = conn.execute(
        "SELECT COUNT(*) AS n, SUM(status = 'succeeded') AS ok, SUM(status IN ('failed', 'outcome_unknown')) AS bad, "
        "SUM(cost_status = 'unknown') AS unknown, SUM(status IN ('reserved', 'sent')) AS inflight, "
        "COALESCE(SUM(input_tokens), 0) AS tin, COALESCE(SUM(output_tokens), 0) AS tout, "
        "COALESCE(SUM(CASE WHEN cost_status = 'actual' THEN actual_usd ELSE 0 END), 0) AS spent "
        "FROM ai_requests").fetchone()
    return {"limits": lim, "committed_phase7": round(total, 8), "committed_phase71_test": round(test, 8),
            "spent_actual": round(row["spent"], 8),
            "remaining_phase7": round(max(lim.get("phase7_total_usd", 0) - total, 0), 8),
            "remaining_phase71_test": round(max(min(lim.get("phase71_test_usd", 0) - test,
                                                    lim.get("phase7_total_usd", 0) - total), 0), 8),
            "requests": row["n"], "succeeded": row["ok"] or 0, "failed": row["bad"] or 0,
            "unknown_cost": row["unknown"] or 0, "in_flight": row["inflight"] or 0,
            "input_tokens": row["tin"], "output_tokens": row["tout"]}


def recent(conn: sqlite3.Connection, limit: int = 20) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM ai_requests ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)))


def _sweep(conn: sqlite3.Connection, now: datetime, send_timeout: timedelta) -> None:
    """Reservations never sent are released; sends that never finished become outcome_unknown (cost kept)."""
    conn.execute("UPDATE ai_requests SET status = 'released', cost_status = 'zero', finished_at = ?, "
                 "error_class = 'abandoned_before_send' WHERE status = 'reserved' AND created_at < ?",
                 (iso(now), iso(now - STALE_RESERVATION)))
    conn.execute("UPDATE ai_requests SET status = 'outcome_unknown', cost_status = 'unknown', finished_at = ?, "
                 "error_class = 'abandoned_after_send' WHERE status = 'sent' AND sent_at < ?",
                 (iso(now), iso(now - send_timeout)))


def reserve(conn: sqlite3.Connection, *, profile_id: str, provider: str, model: str, pricing_config: dict,
            purpose: str, budget_scope: str, idempotency_key: str, max_input_tokens: int, max_output_tokens: int,
            agent_role: str | None = None, send_timeout_seconds: float = 120,
            clock: Callable[[], datetime] = utc_now) -> Reservation:
    pricing = Pricing.from_config(pricing_config)
    estimate = pricing.worst_case(max_input_tokens, max_output_tokens)
    now = clock()
    with transaction(conn):  # committed on its own so a refusal below does not undo it
        _sweep(conn, now, timedelta(seconds=send_timeout_seconds + 60))
    with transaction(conn):
        existing = conn.execute("SELECT request_id, status, reserved_usd FROM ai_requests WHERE idempotency_key = ?",
                                (idempotency_key,)).fetchone()
        if existing is not None:
            if existing["status"] == "succeeded":
                return Reservation(existing["request_id"], existing["reserved_usd"], reused=True)
            raise BudgetError(f"request {existing['request_id']} with this idempotency key already exists "
                              f"(status {existing['status']}); it is never resent automatically")
        unknown = conn.execute("SELECT request_id FROM ai_requests WHERE cost_status = 'unknown' "
                               "ORDER BY created_at LIMIT 1").fetchone()
        if unknown is not None:
            raise BudgetError(f"request {unknown['request_id']} has an unknown outcome or cost; reconcile it "
                              f"before any further AI request (web providers reconcile)")
        if conn.execute("SELECT 1 FROM ai_requests WHERE status IN ('reserved', 'sent')").fetchone():
            raise BudgetError("another AI request is in flight; concurrency is limited to 1")
        lim = limits(conn)
        if set(lim) != set(LIMIT_KEYS):
            raise BudgetError("budget ceilings are missing; refusing to send a request")
        if estimate > lim["per_request_usd"]:
            raise BudgetError(f"worst-case cost ${estimate:.6f} exceeds the per-request ceiling "
                              f"${lim['per_request_usd']:.2f}")
        total = committed(conn)
        if total + estimate > lim["phase7_total_usd"]:
            raise BudgetError(f"Phase 7 budget exhausted: ${total:.6f} committed of ${lim['phase7_total_usd']:.2f}")
        if budget_scope == "phase71_test":
            test = committed(conn, "phase71_test")
            if test + estimate > lim["phase71_test_usd"]:
                raise BudgetError(f"Phase 7.1 test budget exhausted: ${test:.6f} committed of "
                                  f"${lim['phase71_test_usd']:.2f}")
        request_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO ai_requests(request_id, idempotency_key, profile_id, provider, model, purpose, agent_role, "
            "budget_scope, status, cost_status, reserved_usd, max_input_tokens, max_output_tokens, pricing_json, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'reserved', 'reserved', ?, ?, ?, ?, ?)",
            (request_id, idempotency_key, profile_id, provider, model, purpose, agent_role, budget_scope, estimate,
             max_input_tokens, max_output_tokens, json.dumps(pricing.as_dict()), iso(now)))
    return Reservation(request_id, estimate)


def mark_sent(conn: sqlite3.Connection, request_id: str, clock: Callable[[], datetime] = utc_now) -> None:
    """Committed before any byte leaves the process: a crash after this point leaves an outcome_unknown record."""
    with transaction(conn):
        conn.execute("UPDATE ai_requests SET status = 'sent', sent_at = ? WHERE request_id = ? AND status = 'reserved'",
                     (iso(clock()), request_id))


def _pricing_of(conn: sqlite3.Connection, request_id: str) -> Pricing:
    raw = json.loads(conn.execute("SELECT pricing_json FROM ai_requests WHERE request_id = ?",
                                  (request_id,)).fetchone()[0])
    return Pricing(**raw)


def finish(conn: sqlite3.Connection, request_id: str, *, status: str, usage: dict | None,
           cost_if_no_usage: str, provider_request_id: str | None = None, response_id: str | None = None,
           error_class: str | None = None, error_message: str = "",
           clock: Callable[[], datetime] = utc_now) -> float | None:
    """Record the outcome. With usage the actual cost is computed; without it ``cost_if_no_usage`` decides between
    'zero' (the provider refused before doing work) and 'unknown' (blocks further calls until reconciled)."""
    assert status in ("succeeded", "failed", "outcome_unknown", "released")
    assert cost_if_no_usage in ("zero", "unknown")
    actual = None
    tokens = (None,) * 5
    if usage is not None:
        tokens = (usage["input_tokens"], usage["cached_tokens"], usage["cache_write_tokens"], usage["output_tokens"],
                  usage["reasoning_tokens"])
        actual = _pricing_of(conn, request_id).actual(*tokens[:4])
        cost_status = "actual"
    else:
        cost_status = cost_if_no_usage
        if cost_status == "zero":
            actual = 0.0
    with transaction(conn):
        conn.execute(
            "UPDATE ai_requests SET status = ?, cost_status = ?, actual_usd = ?, input_tokens = ?, cached_tokens = ?, "
            "cache_write_tokens = ?, output_tokens = ?, reasoning_tokens = ?, provider_request_id = ?, "
            "response_id = ?, error_class = ?, error_message = ?, finished_at = ? WHERE request_id = ?",
            (status, cost_status, actual, *tokens, provider_request_id, response_id, error_class,
             error_message[:500], iso(clock()), request_id))
    return actual


def reconcile(conn: sqlite3.Connection, request_id: str, *, actual_usd: float, note: str, actor: str,
              clock: Callable[[], datetime] = utc_now) -> None:
    """Owner records the cost observed on the provider's usage dashboard for a request whose cost was unknown.
    The request is never resent by reconciliation."""
    if not note.strip():
        raise BudgetError("a reconciliation note (where the figure came from) is required")
    if not math.isfinite(actual_usd) or actual_usd < 0:
        raise BudgetError("the reconciled cost must be a non-negative amount")
    row = conn.execute("SELECT cost_status FROM ai_requests WHERE request_id = ?", (request_id,)).fetchone()
    if row is None:
        raise BudgetError(f"unknown request {request_id}")
    if row["cost_status"] != "unknown":
        raise BudgetError(f"request {request_id} does not have an unknown cost (it is {row['cost_status']})")
    with transaction(conn):
        conn.execute("UPDATE ai_requests SET cost_status = ?, actual_usd = ?, reconciled_by = ?, reconciled_at = ?, "
                     "reconcile_note = ? WHERE request_id = ?",
                     ("zero" if actual_usd == 0 else "actual", actual_usd, actor, iso(clock()), note.strip()[:500],
                      request_id))
        audit.record(conn, actor, "ai.reconcile", "ai_request", request_id,
                     {"actual_usd": actual_usd, "note": note.strip()[:200]}, clock())


def set_limit(conn: sqlite3.Connection, key: str, value_usd: float, *, actor: str,
              clock: Callable[[], datetime] = utc_now) -> None:
    """The owner's budget in the Control Center (raise or lower). Ceilings can never be removed."""
    if key not in LIMIT_KEYS:
        raise BudgetError(f"unknown budget key {key!r}")
    if not math.isfinite(value_usd) or not 0 <= value_usd <= 10_000:
        raise BudgetError("a ceiling must be an amount between 0 and 10000 USD")
    current = limits(conn)[key]
    with transaction(conn):
        conn.execute("UPDATE ai_budget_limits SET value_usd = ?, updated_by = ?, updated_at = ? WHERE key = ?",
                     (value_usd, actor, iso(clock()), key))
        audit.record(conn, actor, "ai.budget.set", "ai_budget", key, {"from": current, "to": value_usd}, clock())


def authorize_agents(conn: sqlite3.Connection, granted: bool, *, actor: str,
                     clock: Callable[[], datetime] = utc_now) -> None:
    with transaction(conn):
        conn.execute("UPDATE ai_authorizations SET granted = ?, note = ? WHERE key = 'agent_calls'",
                     (int(granted), f"set by {actor}"))
        audit.record(conn, actor, "ai.agents_authorized" if granted else "ai.agents_revoked", "ai_budget",
                     "agent_calls", {}, clock())


def lower_limit(conn: sqlite3.Connection, key: str, value_usd: float, *, actor: str,
                clock: Callable[[], datetime] = utc_now) -> None:
    """Ceilings may only go down. Raising one requires a reviewed migration (and the owner's written approval)."""
    if key not in LIMIT_KEYS:
        raise BudgetError(f"unknown budget key {key!r}")
    if not math.isfinite(value_usd) or value_usd < 0:
        raise BudgetError("a ceiling must be a non-negative amount")
    current = limits(conn)[key]
    if value_usd > current:
        raise BudgetError(f"{key} can only be lowered (currently ${current:.2f}); raising requires owner approval "
                          f"and a migration")
    with transaction(conn):
        conn.execute("UPDATE ai_budget_limits SET value_usd = ?, updated_by = ?, updated_at = ? WHERE key = ?",
                     (value_usd, actor, iso(clock()), key))
        audit.record(conn, actor, "ai.budget.lower", "ai_budget", key, {"from": current, "to": value_usd}, clock())
