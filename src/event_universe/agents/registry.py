"""Central, versioned agent registry. Definitions come from data/agents/catalog.json; every change to a
definition creates a new immutable version. Agents cannot modify definitions."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import audit
from ..db import iso, transaction, utc_now
from .permissions import FORBIDDEN, PERMISSIONS, TOOL_PERMISSIONS

CATALOG = Path(__file__).resolve().parents[3] / "data" / "agents" / "catalog.json"
EXECUTION_MODES = ("deterministic", "ai_optional", "ai_required")
LIMIT_KEYS = ("max_tool_calls", "max_ai_calls", "max_web_reads", "timeout_seconds", "max_attempts")
_AGENT_ID = re.compile(r"^[a-z][a-z0-9-]{1,40}$")


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class AgentDefinition:
    agent_id: str
    name: str
    role: str
    description: str
    responsibilities: tuple[str, ...]
    instructions: str
    input_schema: dict
    output_schema: dict
    tools: tuple[str, ...]
    permissions: tuple[str, ...]
    limits: dict
    provider: dict
    enabled: bool = True
    version: int = 0
    performance: dict = field(default_factory=dict)

    @property
    def execution(self) -> str:
        return self.provider.get("execution", "deterministic")

    @property
    def instructions_hash(self) -> str:
        return hashlib.sha256(self.instructions.encode("utf-8")).hexdigest()

    def content(self) -> dict:
        data = asdict(self)
        for key in ("enabled", "version", "performance"):
            data.pop(key)
        data["responsibilities"] = list(self.responsibilities)
        data["tools"] = list(self.tools)
        data["permissions"] = list(self.permissions)
        return data


def definition_hash(definition: AgentDefinition) -> str:
    return hashlib.sha256(json.dumps(definition.content(), sort_keys=True).encode("utf-8")).hexdigest()


def parse_definition(data: dict) -> AgentDefinition:
    """Validate a raw definition. Forbidden capabilities and tools without a granted permission are refused."""
    missing = [key for key in ("agent_id", "name", "role", "description", "responsibilities", "instructions",
                               "input_schema", "output_schema", "tools", "permissions", "limits", "provider")
               if key not in data]
    if missing:
        raise RegistryError(f"agent definition is missing {missing}")
    agent_id = data["agent_id"]
    if not isinstance(agent_id, str) or not _AGENT_ID.match(agent_id):
        raise RegistryError(f"invalid agent id {agent_id!r}")
    permissions = tuple(data["permissions"])
    forbidden = [p for p in permissions if p in FORBIDDEN]
    if forbidden:
        raise RegistryError(f"{agent_id}: forbidden permissions {forbidden}")
    unknown = [p for p in permissions if p not in PERMISSIONS]
    if unknown:
        raise RegistryError(f"{agent_id}: unknown permissions {unknown}")
    tools = tuple(data["tools"])
    for tool in tools:
        if tool not in TOOL_PERMISSIONS:
            raise RegistryError(f"{agent_id}: unknown tool {tool!r}")
        if TOOL_PERMISSIONS[tool] not in permissions:
            raise RegistryError(f"{agent_id}: tool {tool} needs permission {TOOL_PERMISSIONS[tool]}")
    limits = dict(data["limits"])
    for key in LIMIT_KEYS:
        if not isinstance(limits.get(key), int) or limits[key] < 0:
            raise RegistryError(f"{agent_id}: limit {key} must be a non-negative integer")
    if limits["max_attempts"] < 1:
        raise RegistryError(f"{agent_id}: max_attempts must be at least 1")
    provider = dict(data["provider"])
    if provider.get("execution") not in EXECUTION_MODES:
        raise RegistryError(f"{agent_id}: provider.execution must be one of {EXECUTION_MODES}")
    if not str(data["instructions"]).strip():
        raise RegistryError(f"{agent_id}: instructions are required")
    for key in ("input_schema", "output_schema"):
        if not isinstance(data[key], dict) or data[key].get("type") != "object":
            raise RegistryError(f"{agent_id}: {key} must be an object schema")
    return AgentDefinition(agent_id, data["name"], data["role"], data["description"],
                           tuple(data["responsibilities"]), data["instructions"], data["input_schema"],
                           data["output_schema"], tools, permissions, limits, provider,
                           bool(data.get("enabled", True)))


class AgentRegistry:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def sync(self, path: Path = CATALOG, *, actor: str = "catalog", now: datetime | None = None) -> dict[str, list]:
        """Load the catalog file. Unchanged definitions are no-ops; changed ones become a new version."""
        data = json.loads(path.read_text(encoding="utf-8"))
        result: dict[str, list] = {"created": [], "new_version": [], "unchanged": []}
        definitions = [parse_definition(item) for item in data["agents"]]
        ids = [d.agent_id for d in definitions]
        if len(ids) != len(set(ids)):
            raise RegistryError("duplicate agent ids in catalog")
        for definition in definitions:
            version, status = self.register(definition, actor=actor, now=now, activate_existing=False)
            result[status].append(f"{definition.agent_id}@{version}")
        return result

    def update_instructions(self, agent_id: str, instructions: str, *, actor: str,
                            now: datetime | None = None) -> int:
        """Owner edit of an agent's instructions: validated and stored as a new active version."""
        instructions = (instructions or "").replace("\r\n", "\n").strip()
        if len(instructions) < 40 or len(instructions) > 8000:
            raise RegistryError("instructions must be between 40 and 8000 characters")
        current = self.get(agent_id)
        if instructions == current.instructions:
            return current.version
        changed = parse_definition({**current.content(), "instructions": instructions,
                                    "enabled": current.enabled})
        version, _ = self.register(changed, actor=actor, now=now)
        return version

    def register(self, definition: AgentDefinition, *, actor: str,
                 now: datetime | None = None, activate_existing: bool = True) -> tuple[int, str]:
        digest = definition_hash(definition)
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            existing = self.conn.execute(
                "SELECT version FROM agent_definitions WHERE agent_id = ? AND definition_hash = ?",
                (definition.agent_id, digest)).fetchone()
            agent = self.conn.execute("SELECT * FROM agents WHERE agent_id = ?", (definition.agent_id,)).fetchone()
            if existing is not None:
                if agent is not None and (agent["active_version"] == existing["version"] or not activate_existing):
                    # A periodic catalog sync never undoes an owner's newer version or rollback.
                    return existing["version"], "unchanged"
                version = existing["version"]
            else:
                version = (self.conn.execute("SELECT MAX(version) FROM agent_definitions WHERE agent_id = ?",
                                             (definition.agent_id,)).fetchone()[0] or 0) + 1
                self.conn.execute(
                    "INSERT INTO agent_definitions(agent_id, version, definition_hash, definition_json, created_at, "
                    "created_by) VALUES (?, ?, ?, ?, ?, ?)",
                    (definition.agent_id, version, digest, json.dumps(definition.content(), sort_keys=True),
                     now_s, actor))
            if agent is None:
                self.conn.execute("INSERT INTO agents(agent_id, active_version, enabled, updated_at) "
                                  "VALUES (?, ?, ?, ?)", (definition.agent_id, version, int(definition.enabled), now_s))
                status = "created"
            else:
                # The operator's enabled/disabled choice survives definition updates.
                self.conn.execute("UPDATE agents SET active_version = ?, updated_at = ? WHERE agent_id = ?",
                                  (version, now_s, definition.agent_id))
                status = "new_version"
            audit.record(self.conn, actor, f"agent.{status}", "agent", definition.agent_id,
                         {"version": version, "hash": digest}, now)
        return version, status

    def get(self, agent_id: str, version: int | None = None) -> AgentDefinition:
        agent = self.conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
        if agent is None:
            raise RegistryError(f"unknown agent {agent_id!r}")
        row = self.conn.execute("SELECT * FROM agent_definitions WHERE agent_id = ? AND version = ?",
                                (agent_id, version or agent["active_version"])).fetchone()
        if row is None:
            raise RegistryError(f"agent {agent_id} has no version {version}")
        definition = parse_definition(json.loads(row["definition_json"]))
        return AgentDefinition(**{**definition.__dict__, "enabled": bool(agent["enabled"]),
                                  "version": row["version"]})

    def list(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT a.agent_id, a.active_version, a.enabled, d.definition_json, "
                                 "(SELECT COUNT(*) FROM agent_definitions x WHERE x.agent_id = a.agent_id) AS versions "
                                 "FROM agents a JOIN agent_definitions d ON d.agent_id = a.agent_id "
                                 "AND d.version = a.active_version ORDER BY a.agent_id").fetchall()
        result = []
        for row in rows:
            data = json.loads(row["definition_json"])
            result.append({"agent_id": row["agent_id"], "name": data["name"], "role": data["role"],
                           "version": row["active_version"], "versions": row["versions"],
                           "enabled": bool(row["enabled"]), "execution": data["provider"]["execution"],
                           **self.performance(row["agent_id"])})
        return result

    def versions(self, agent_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute(
            "SELECT version, definition_hash, created_at, created_by FROM agent_definitions WHERE agent_id = ? "
            "ORDER BY version", (agent_id,))]

    def set_enabled(self, agent_id: str, enabled: bool, *, actor: str, now: datetime | None = None) -> None:
        self.get(agent_id)
        with transaction(self.conn):
            self.conn.execute("UPDATE agents SET enabled = ?, updated_at = ? WHERE agent_id = ?",
                              (int(enabled), iso(now or utc_now()), agent_id))
            audit.record(self.conn, actor, "agent.enabled" if enabled else "agent.disabled", "agent", agent_id, {}, now)

    def activate(self, agent_id: str, version: int, *, actor: str, now: datetime | None = None) -> None:
        """Roll back or forward to an existing version."""
        self.get(agent_id, version)
        with transaction(self.conn):
            self.conn.execute("UPDATE agents SET active_version = ?, updated_at = ? WHERE agent_id = ?",
                              (version, iso(now or utc_now()), agent_id))
            audit.record(self.conn, actor, "agent.activated", "agent", agent_id, {"version": version}, now)

    def performance(self, agent_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT COUNT(*) AS runs, SUM(status = 'completed') AS completed, SUM(status = 'failed') AS failed, "
            "SUM(status = 'waiting') AS waiting, SUM(status = 'denied') AS denied, SUM(ai_calls) AS ai_calls, "
            "SUM(tool_calls) AS tool_calls, SUM(estimated_cost) AS estimated_cost, "
            "AVG((julianday(finished_at) - julianday(started_at)) * 86400.0) AS avg_seconds, "
            "MAX(started_at) AS last_run FROM agent_runs WHERE agent_id = ?", (agent_id,)).fetchone()
        return {"runs": row["runs"], "completed": row["completed"] or 0, "failed": row["failed"] or 0,
                "waiting": row["waiting"] or 0, "denied": row["denied"] or 0, "ai_calls": row["ai_calls"] or 0,
                "tool_calls": row["tool_calls"] or 0, "estimated_cost": round(row["estimated_cost"] or 0, 4),
                "avg_seconds": round(row["avg_seconds"], 2) if row["avg_seconds"] is not None else None,
                "last_run": row["last_run"]}
