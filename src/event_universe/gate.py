from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Mapping

from . import audit
from .db import iso, transaction, utc_now
from .jobs import sanitize_error

Adapter = Callable[[str, dict[str, Any]], Mapping[str, Any]]


class GateError(RuntimeError):
    pass


@dataclass(frozen=True)
class ActionOutcome:
    action_id: str
    mode: str
    state: str
    duplicate: bool
    result: dict[str, Any] | None = None
    error: str = ""


class ExternalActionGate:
    """Single path for every external side effect. In shadow mode actions are only recorded."""

    def __init__(self, conn: sqlite3.Connection, *, shadow_mode: bool,
                 adapters: Mapping[str, Adapter] | None = None):
        self.conn = conn
        self.shadow_mode = shadow_mode
        self.adapters = dict(adapters or {})

    def submit(self, action_type: str, destination: str, payload: Mapping[str, Any],
               idempotency_key: str, *, actor: str = "system",
               now: datetime | None = None) -> ActionOutcome:
        if not action_type or not destination or not idempotency_key:
            raise ValueError("action_type, destination and idempotency_key are required")
        payload_json = json.dumps(dict(payload), sort_keys=True)
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            row = self.conn.execute(
                "SELECT * FROM external_actions WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            retry_failed = (row is not None and row["state"] == "failed" and row["mode"] == "live"
                            and not self.shadow_mode)
            if row is not None and not retry_failed:
                return self._outcome(row, duplicate=True)
            if self.shadow_mode:
                action_id = str(uuid.uuid4())
                self.conn.execute(
                    "INSERT INTO external_actions(action_id, action_type, destination, idempotency_key, "
                    "payload_json, mode, state, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'shadow', 'recorded', ?, ?)",
                    (action_id, action_type, destination, idempotency_key, payload_json, now_s, now_s))
                audit.record(self.conn, actor, "external_action.shadow_recorded", "external_action",
                             action_id, {"type": action_type, "destination": destination}, now)
                return ActionOutcome(action_id, "shadow", "recorded", duplicate=False)
            adapter = self.adapters.get(action_type)
            if adapter is None:
                raise GateError(f"No adapter registered for {action_type!r}; live execution refused")
            if row is None:
                action_id = str(uuid.uuid4())
                self.conn.execute(
                    "INSERT INTO external_actions(action_id, action_type, destination, idempotency_key, "
                    "payload_json, mode, state, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'live', 'executing', ?, ?)",
                    (action_id, action_type, destination, idempotency_key, payload_json, now_s, now_s))
            else:
                action_id = row["action_id"]
                self.conn.execute(
                    "UPDATE external_actions SET state = 'executing', error = '', updated_at = ? "
                    "WHERE action_id = ?", (now_s, action_id))
            audit.record(self.conn, actor, "external_action.executing", "external_action", action_id,
                         {"type": action_type, "destination": destination}, now)
        # The 'executing' row is committed first, so a crash leaves an auditable unknown outcome
        # instead of a silent duplicate on the next attempt.
        try:
            result = dict(adapter(destination, json.loads(payload_json)))
        except Exception as exc:  # adapter failures are recorded, never propagated as crashes
            error = sanitize_error(exc)
            with transaction(self.conn):
                self.conn.execute(
                    "UPDATE external_actions SET state = 'failed', error = ?, updated_at = ? "
                    "WHERE action_id = ?", (error, iso(utc_now()), action_id))
            return ActionOutcome(action_id, "live", "failed", duplicate=False, error=error)
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE external_actions SET state = 'succeeded', result_json = ?, updated_at = ? "
                "WHERE action_id = ?", (json.dumps(result, sort_keys=True, default=str),
                                        iso(utc_now()), action_id))
        return ActionOutcome(action_id, "live", "succeeded", duplicate=False, result=result)

    @staticmethod
    def _outcome(row: sqlite3.Row, *, duplicate: bool) -> ActionOutcome:
        result = json.loads(row["result_json"]) if row["result_json"] else None
        return ActionOutcome(row["action_id"], row["mode"], row["state"], duplicate, result, row["error"])
