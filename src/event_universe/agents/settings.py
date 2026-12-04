"""Resource limits and editorial settings, stored in agent_settings (owner-editable via CLI, never by agents)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from .. import audit
from ..db import iso, transaction, utc_now

DEFAULTS: dict[str, Any] = {
    # Orchestrator
    "max_tasks_per_batch": 25,
    "max_task_attempts": 3,
    "max_concurrent_tasks": 1,
    "max_new_workflows_per_cycle": 10,
    "task_lease_seconds": 900,
    "retry_backoff_seconds": 300,
    # AI usage
    "max_ai_calls_per_workflow": 6,
    "max_estimated_cost_per_workflow": 0.50,
    "max_ai_calls_per_day": 20,
    "max_estimated_cost_per_day": 1.00,
    "estimated_cost_per_ai_call": 0.05,
    "provider_wait_seconds": 3600,
    # Research
    "research_ttl_days": 7,
    "research_ttl_days_stable": 30,
    # Editorial
    "max_revisions": 2,
    "individual_article_threshold": 0.65,
    "standout_threshold": 0.9,
    "max_selected_opportunities_per_week": 5,
    "upcoming_window_days": 45,
    "trend_window_days": 14,
    # Editorial planning (Phase 8.3): 1 lets the scheduled planner commission approved trend briefs within the
    # weekly selection cap; 0 leaves them for an editor in Editorial Studio. Off in code; the owner's installer
    # switches it on (tools/install.py), since the owner asked for an editorial line that runs by itself.
    "auto_commission_briefs": 0,
    # Operations (Phase 8.4), both off until the owner approves them for the real database: 1 classifies interrupted
    # tasks (resume / investigate / fail) instead of re-planning them blindly; 1 pauses work when a quota is reached.
    "operational_recovery": 0,
    "quota_enforcement": 0,
    # Autopilot: 1 starts the agents that take the remaining decisions themselves (Source Scout, Source Watch, Data
    # Steward, Image Rights, Social Media), so the sites run without anyone in the Control Center. Off in code; the
    # owner's installer switches it on. auto_press_images lets the Image Rights agent use an organiser's own
    # promotional image for that event (credited, until two months after it, removed on request); it is the owner's
    # legal call and also off in code. scout_hosts_per_run bounds how many new websites one scout run probes.
    "autopilot": 0,
    "auto_press_images": 0,
    "scout_hosts_per_run": 4,
}


class SettingsError(ValueError):
    pass


class AgentSettings:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def get(self, key: str) -> Any:
        if key not in DEFAULTS:
            raise SettingsError(f"unknown setting {key!r}")
        row = self.conn.execute("SELECT value_json FROM agent_settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value_json"]) if row else DEFAULTS[key]

    def all(self) -> dict[str, Any]:
        stored = {row["key"]: json.loads(row["value_json"])
                  for row in self.conn.execute("SELECT key, value_json FROM agent_settings")}
        return {key: stored.get(key, value) for key, value in DEFAULTS.items()}

    def set(self, key: str, value: Any, *, actor: str, now: datetime | None = None) -> None:
        default = self.get(key) if key in DEFAULTS else None
        if key not in DEFAULTS:
            raise SettingsError(f"unknown setting {key!r}")
        if isinstance(DEFAULTS[key], int) and not isinstance(DEFAULTS[key], bool):
            value = int(value)
        elif isinstance(DEFAULTS[key], float):
            value = float(value)
        if value < 0:
            raise SettingsError(f"{key} must not be negative")
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO agent_settings(key, value_json, updated_at, updated_by) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at, "
                "updated_by = excluded.updated_by", (key, json.dumps(value), iso(now or utc_now()), actor))
            audit.record(self.conn, actor, "settings.changed", "setting", key, {"from": default, "to": value}, now)
