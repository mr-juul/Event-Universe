"""The owner's AI setup: which engine the agents may use (OpenAI API with the owner's key, or the GitHub Copilot CLI
signed in on this PC), the spending ceilings, and which agents use AI. The key lives in a local file next to the
Cloudflare settings (never in the database, never logged, never shown again); it is put into the process
environment when Event Universe starts and when the owner saves it."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from . import ai_budget, audit
from .db import iso, transaction, utc_now

ENGINES = {"none": "Ingen AI (regler)", "openai": "OpenAI (din API-nøgle)", "copilot-cli": "GitHub Copilot CLI"}
APPROVAL = {"openai": "openai-api", "copilot-cli": "copilot-cli"}
# Every agent can run locally (rules) or with AI; this is what the AI adds for each one.
AI_AGENTS = {
    "journalist": "skriver artiklerne ud fra de bekræftede fakta",
    "editor-in-chief": "læser artiklen igennem som en redaktør (kan kun gøre bedømmelsen strengere)",
    "event-enrichment": "skriver en kort, levende tekst til hver eventside ud fra eventets egne oplysninger",
    "social-media": "skriver fængende opslag til Facebook og Instagram",
    "seo": "skriver titel og beskrivelse til Google",
    "event-research": "læser arrangørens side, når reglerne ikke finder titel og dato (skal citere siden ordret)",
    "data-steward": "afgør tvivlsomme dubletter, som reglerne ville holde adskilt",
    "editorial-director": "forklarer dagens valg af historier og giver råd",
    "trend-intelligence": "forklarer trends og foreslår temaer",
    "image-research": "forklarer billedfundene og giver råd",
    "image-rights": "forklarer billedbeslutningerne og giver råd",
    "geo": "forklarer AI-søgeoptimeringen og giver råd",
    "geo-distribution": "forklarer dækningen og foreslår nye områder",
    "site-design": "forklarer designtjekket og giver råd",
    "source-scout": "forklarer kildefundene og foreslår nye steder at lede",
    "source-watch": "forklarer kildernes sundhed og giver råd",
    "platform-director": "skriver driftsstatus i klart sprog med råd",
}
# Where AI makes the sites better; the rest explain their work in plain Danish when switched on.
RECOMMENDED = ("journalist", "editor-in-chief", "event-enrichment", "social-media", "seo", "event-research",
               "data-steward")


class AISetupError(ValueError):
    pass


def settings_file(backup_dir: Path | None = None) -> Path:
    return backup_dir / ".ai.json" if backup_dir else Path.home() / ".event-universe" / ".ai.json"


def load(backup_dir: Path | None = None) -> dict[str, Any]:
    path = settings_file(backup_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        data = {}
    return {"engine": data.get("engine", "none"), "openai_api_key": data.get("openai_api_key", ""),
            "model": data.get("model", ""), "tested": data.get("tested") or {}}


def save(backup_dir: Path | None, **values: Any) -> None:
    data = load(backup_dir)
    data.update({k: v for k, v in values.items() if v is not None})
    path = settings_file(backup_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")


def apply_env(backup_dir: Path | None = None, env: dict | None = None) -> None:
    """Make the saved key and the owner's approval visible to the provider code in this process."""
    env = os.environ if env is None else env
    if not settings_file(backup_dir).exists():
        return  # never set up here: leave the environment exactly as it is
    data = load(backup_dir)
    if data["openai_api_key"] and not env.get("OPENAI_API_KEY"):
        env["OPENAI_API_KEY"] = data["openai_api_key"]
    approved = {x.strip() for x in env.get("EVENT_UNIVERSE_AI_APPROVED", "").split(",") if x.strip()}
    approved -= set(APPROVAL.values())
    if data["engine"] in APPROVAL:
        approved.add(APPROVAL[data["engine"]])
    env["EVENT_UNIVERSE_AI_APPROVED"] = ",".join(sorted(approved))


def copilot_installed() -> str | None:
    return shutil.which("copilot")


def set_engine(conn: sqlite3.Connection, backup_dir: Path | None, engine: str, *, actor: str,
               api_key: str = "", model: str = "", now: datetime | None = None) -> str:
    if engine not in ENGINES:
        raise AISetupError("ukendt AI-motor")
    now = now or utc_now()
    current = load(backup_dir)
    key = api_key.strip() or current["openai_api_key"]
    if engine == "openai" and not key.startswith("sk-"):
        raise AISetupError("indsæt en OpenAI API-nøgle (den starter med sk-)")
    if engine == "copilot-cli" and not copilot_installed():
        raise AISetupError("GitHub Copilot CLI er ikke installeret på denne PC (se vejledningen)")
    save(backup_dir, engine=engine, openai_api_key=key, model=model.strip() or current["model"])
    if api_key.strip():
        os.environ["OPENAI_API_KEY"] = api_key.strip()
    apply_env(backup_dir)
    with transaction(conn):
        conn.execute("UPDATE provider_profiles SET active = CASE WHEN profile_id = 'deterministic' THEN 1 "
                     "WHEN kind = ? THEN 1 ELSE 0 END, updated_by = ?, updated_at = ? WHERE kind != 'mock'",
                     (APPROVAL.get(engine, "none"), actor, iso(now)))
        if engine == "openai" and model.strip():
            conn.execute("UPDATE provider_profiles SET model = ? WHERE profile_id = 'openai'", (model.strip(),))
        audit.record(conn, actor, "ai.engine", "ai", "engine", {"engine": engine}, now)
    ai_budget.authorize_agents(conn, engine != "none", actor=actor)
    if engine != "none":
        from .agents.settings import AgentSettings
        settings = AgentSettings(conn)
        stored = {r[0] for r in conn.execute("SELECT key FROM agent_settings")}
        # Room for event texts and posts on a normal day (a short call costs well under a cent); the total ceiling
        # on the AI page still stops all spending.
        for key, value in (("max_ai_calls_per_day", 300), ("max_estimated_cost_per_day", 3.0),
                           ("estimated_cost_per_ai_call", 0.01)):
            if key not in stored:
                settings.set(key, value, actor=actor, now=now)
    if engine != "none" and not conn.execute("SELECT 1 FROM agent_ai_settings").fetchone():
        for agent_id in RECOMMENDED:  # a sensible start; the owner switches agents on and off afterwards
            set_agent(conn, agent_id, True, actor=actor, now=now)
    return ENGINES[engine]


def set_agent(conn: sqlite3.Connection, agent_id: str, use_ai: bool, *, actor: str,
              now: datetime | None = None) -> None:
    if agent_id not in AI_AGENTS:
        raise AISetupError("den agent har ikke et AI-trin")
    now = now or utc_now()
    with transaction(conn):
        conn.execute("INSERT INTO agent_ai_settings(agent_id, use_ai, updated_by, updated_at) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(agent_id) DO UPDATE SET use_ai = excluded.use_ai, updated_by = excluded.updated_by, "
                     "updated_at = excluded.updated_at", (agent_id, int(use_ai), actor, iso(now)))
        audit.record(conn, actor, "ai.agent", "agent", agent_id, {"use_ai": use_ai}, now)


def set_all(conn: sqlite3.Connection, use_ai: bool, *, actor: str, recommended_only: bool = False,
            now: datetime | None = None) -> int:
    agents = RECOMMENDED if recommended_only else tuple(AI_AGENTS)
    for agent_id in AI_AGENTS:
        set_agent(conn, agent_id, use_ai and agent_id in agents, actor=actor, now=now)
    return len(agents) if use_ai else 0


def agent_choices(conn: sqlite3.Connection) -> dict[str, bool]:
    return {r[0]: bool(r[1]) for r in conn.execute("SELECT agent_id, use_ai FROM agent_ai_settings")}


def test(conn: sqlite3.Connection, env: Mapping[str, str] | None = None) -> str:
    """One tiny request through the chosen engine. Returns a human answer; raises AISetupError on failure."""
    from .agents import providers as p
    from .agents.provider_registry import ProviderRegistry
    registry = ProviderRegistry(conn, env=env)
    profile = registry.engine()
    if profile is None:
        raise AISetupError("vælg en AI-motor først")
    try:
        if profile.kind == "openai-api":
            from .agents.openai_provider import SMOKE_SCHEMA, OpenAIProvider
            result = OpenAIProvider(conn, profile, env=env or os.environ).complete(
                instructions="Svar kort.", input_text="Sig 'ok'.", schema_name="smoke", schema=SMOKE_SCHEMA,
                purpose="smoke_test", budget_scope="phase71_test",
                idempotency_key=f"test:{iso(utc_now())}", max_output_tokens=50)
            return f"OpenAI svarede ({result.model}); prisen var ${result.cost_usd or 0:.5f}"
        provider = registry._build(profile)
        ok, why = provider.health()
        if not ok:
            raise AISetupError(why)
        response = provider.submit(p.ProviderRequest("ai-test", 1, "Svar kort.", "Return {\"ok\": true}.", {},
                                                     {"type": "object", "properties": {"ok": {"type": "boolean"}}}))
        return f"Copilot svarede: {json.dumps(response.output)[:80]}"
    except (p.ProviderUnavailable, p.ProviderFailed, ai_budget.BudgetError) as exc:
        raise AISetupError(f"testen fejlede: {exc}") from None
