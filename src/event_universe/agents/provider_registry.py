"""Provider profiles and per-role routing. Agents never name a provider: each agent role resolves to a profile, and
a profile is used only when it is active, approved by the owner (EVENT_UNIVERSE_AI_APPROVED) and healthy. Otherwise
the role falls back to the deterministic default. Profiles store credential *references* (variable names), never
secrets. In this phase every model profile is inactive; activation is not offered in the Control Center."""
from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Mapping

from . import providers as p
from .. import ai_budget, audit
from ..db import iso, transaction, utc_now

ROLE_OF_AGENT = {
    "event-research": "research", "event-enrichment": "enrichment", "journalist": "writing",
    "editor-in-chief": "editorial_review", "seo": "seo", "geo": "geo", "image-research": "image_research",
    "editorial-director": "planning", "trend-intelligence": "planning", "platform-director": "operations",
    "geo-distribution": "operations", "site-design": "operations",
}
ROLES = ("research", "enrichment", "writing", "editorial_review", "seo", "geo", "image_research", "planning",
         "operations")


@dataclass(frozen=True)
class ProviderProfile:
    profile_id: str
    kind: str
    model: str | None
    capabilities: tuple[str, ...]
    config: dict
    auth_ref: str | None
    timeout_seconds: int
    max_retries: int
    rate_limit_per_minute: int
    max_input_tokens: int
    max_output_tokens: int
    cost_per_1k_input: float | None
    cost_per_1k_output: float | None
    active: bool
    note: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "ProviderProfile":
        return cls(row["profile_id"], row["kind"], row["model"], tuple(json.loads(row["capabilities_json"])),
                   json.loads(row["config_json"]), row["auth_ref"], row["timeout_seconds"], row["max_retries"],
                   row["rate_limit_per_minute"], row["max_input_tokens"], row["max_output_tokens"],
                   row["cost_per_1k_input"], row["cost_per_1k_output"], bool(row["active"]), row["note"])

    def estimate_cost(self, input_tokens: int, output_tokens: int) -> float | None:
        if self.cost_per_1k_input is None or self.cost_per_1k_output is None:
            return None
        return round(input_tokens / 1000 * self.cost_per_1k_input + output_tokens / 1000 * self.cost_per_1k_output, 6)


class ProfiledProvider:
    """Wraps a provider with a profile's limits: input-token cap, per-minute rate limit, bounded retries of a
    submission that never reached the provider (ProviderUnavailable), and cost estimates from declared prices.
    Model failures are never retried (ADR-0026)."""

    def __init__(self, provider: p.Provider, profile: ProviderProfile, conn: sqlite3.Connection,
                 clock: Callable[[], datetime] = utc_now, sleep: Callable[[float], None] | None = None):
        self.inner, self.profile, self.conn, self.clock = provider, profile, conn, clock
        self.sleep = sleep or (lambda seconds: None)
        self.name = provider.name
        self.model = profile.model or provider.model
        self.approval_required = provider.approval_required
        self.min_interval_seconds = provider.min_interval_seconds

    def health(self) -> tuple[bool, str]:
        return self.inner.health()

    def _guard(self, request: p.ProviderRequest) -> None:
        estimated = len(request.prompt()) // 4
        if estimated > self.profile.max_input_tokens:
            raise p.ProviderFailed(f"prompt of about {estimated} tokens exceeds the profile limit "
                                   f"{self.profile.max_input_tokens}; no request sent")
        since = iso(self.clock() - timedelta(minutes=1))
        recent = self.conn.execute("SELECT COUNT(*) FROM provider_calls WHERE provider = ? AND started_at >= ?",
                                   (self.name, since)).fetchone()[0]
        if recent >= self.profile.rate_limit_per_minute:
            raise p.ProviderUnavailable(f"profile rate limit of {self.profile.rate_limit_per_minute} calls per minute")

    def _finish(self, response: p.ProviderResponse) -> p.ProviderResponse:
        if response.output_tokens and response.output_tokens > self.profile.max_output_tokens:
            raise p.ProviderFailed(f"response of {response.output_tokens} tokens exceeds the profile output limit")
        if response.actual_cost is None:
            estimate = self.profile.estimate_cost(response.input_tokens or 0, response.output_tokens or 0)
            if estimate is not None:
                response.detail = {**response.detail, "estimated_cost_from_profile": estimate}
        response.detail = {**response.detail, "profile": self.profile.profile_id}
        return response

    def submit(self, request: p.ProviderRequest) -> p.ProviderResponse:
        self._guard(request)
        for attempt in range(self.profile.max_retries + 1):
            try:
                return self._finish(self.inner.submit(request))
            except p.ProviderUnavailable:
                if attempt == self.profile.max_retries:
                    raise
                self.sleep(2 ** attempt)
        raise p.ProviderUnavailable("unreachable")

    def poll(self, handle: str) -> p.ProviderResponse:
        return self._finish(self.inner.poll(handle))


def build_for_profile(profile: ProviderProfile, env: Mapping[str, str]) -> p.Provider:
    if profile.kind == "none":
        return p.NoAIProvider()
    if profile.kind == "mock":
        if env.get("EVENT_UNIVERSE_TEST_PROVIDER") != "1":
            raise p.ProviderConfigError("the mock profile is only allowed in tests")
        return p.MockProvider(lambda request: {}, model=profile.model or "mock-model")
    if profile.kind == "copilot-cli":
        return p.CopilotCliProvider(executable=env.get(profile.auth_ref or "") or None, model=profile.model,
                                    timeout=profile.timeout_seconds)
    if profile.kind == "copilot-actions":
        return p.CopilotActionsProvider(profile.config.get("repo"), env.get(profile.auth_ref or ""), model=profile.model)
    if profile.kind == "openai-api":
        raise p.ProviderConfigError("OpenAI API profiles are built by the registry (they need the budget ledger)")
    raise p.ProviderConfigError(f"unknown provider kind {profile.kind!r}")


class ProviderRegistry:
    def __init__(self, conn: sqlite3.Connection, *, env: Mapping[str, str] | None = None,
                 clock: Callable[[], datetime] = utc_now,
                 factory: Callable[[ProviderProfile, Mapping[str, str]], p.Provider] = build_for_profile):
        self.conn = conn
        self.env = os.environ if env is None else env
        self.clock = clock
        self.factory = factory

    def profiles(self) -> list[ProviderProfile]:
        return [ProviderProfile.from_row(r) for r in self.conn.execute("SELECT * FROM provider_profiles ORDER BY "
                                                                       "profile_id")]

    def profile(self, profile_id: str) -> ProviderProfile:
        row = self.conn.execute("SELECT * FROM provider_profiles WHERE profile_id = ?", (profile_id,)).fetchone()
        if row is None:
            raise p.ProviderConfigError(f"unknown provider profile {profile_id!r}")
        return ProviderProfile.from_row(row)

    def routes(self) -> dict[str, str]:
        return {r["role"]: r["profile_id"] for r in self.conn.execute("SELECT role, profile_id FROM provider_routes")}

    def set_route(self, role: str, profile_id: str, *, actor: str) -> None:
        if role not in ROLES:
            raise p.ProviderConfigError(f"unknown role {role!r}")
        target = self.profile(profile_id)
        if target.kind == "openai-api" and not ai_budget.agent_calls_authorized(self.conn):
            raise p.ProviderConfigError("no agent role may be routed to the OpenAI API: agent use is not authorized")
        with transaction(self.conn):
            self.conn.execute("UPDATE provider_routes SET profile_id = ?, updated_by = ?, updated_at = ? WHERE role = ?",
                              (profile_id, actor, iso(self.clock()), role))
            audit.record(self.conn, actor, "provider.route", "provider_route", role, {"profile": profile_id},
                         self.clock())

    def engine(self) -> ProviderProfile | None:
        """The AI engine the owner chose: the active model profile (OpenAI before Copilot), or None."""
        active = [x for x in self.profiles() if x.active and x.kind in ("openai-api", "copilot-cli")]
        return sorted(active, key=lambda x: x.kind != "openai-api")[0] if active else None

    def agent_choice(self, agent_id: str) -> bool | None:
        try:
            row = self.conn.execute("SELECT use_ai FROM agent_ai_settings WHERE agent_id = ?", (agent_id,)).fetchone()
        except sqlite3.OperationalError:
            return None
        return None if row is None else bool(row[0])

    def resolve(self, agent_id: str) -> tuple[ProviderProfile, str]:
        """(profile actually used, explanation). Falls back to deterministic unless the routed profile is usable."""
        role = ROLE_OF_AGENT.get(agent_id, "operations")
        choice = self.agent_choice(agent_id)
        if choice is False:
            return self.profile("deterministic"), f"{agent_id}: AI slået fra for agenten"
        if choice is True:
            routed = self.engine()
            if routed is None:
                return self.profile("deterministic"), f"{agent_id}: ingen AI-motor er slået til"
        else:
            routed = self.profile(self.routes().get(role, "deterministic"))
        if routed.kind == "none":
            return routed, f"role {role}: deterministic"
        approved = {x.strip() for x in self.env.get("EVENT_UNIVERSE_AI_APPROVED", "").split(",") if x.strip()}
        if not routed.active:
            return self.profile("deterministic"), f"role {role}: profile {routed.profile_id} is inactive"
        if routed.kind != "mock" and routed.kind not in approved:
            return self.profile("deterministic"), f"role {role}: {routed.kind} not approved by the owner"
        if routed.kind == "openai-api" and not ai_budget.agent_calls_authorized(self.conn):
            return self.profile("deterministic"), f"role {role}: agent use of {routed.kind} is not authorized"
        return routed, f"role {role}: profile {routed.profile_id}"

    def _build(self, profile: ProviderProfile) -> p.Provider:
        if profile.kind == "openai-api":
            from .openai_provider import OpenAIProvider
            return OpenAIProvider(self.conn, profile, env=self.env, clock=self.clock)
        return self.factory(profile, self.env)

    def provider_for(self, agent_id: str) -> tuple[p.Provider, ProviderProfile, str]:
        profile, why = self.resolve(agent_id)
        provider = self._build(profile)
        if profile.kind != "none":
            provider = ProfiledProvider(provider, profile, self.conn, self.clock)
        return provider, profile, why

    def availability(self) -> list[dict]:
        """Read-only availability of every profile (no network: health checks of inactive profiles are not run)."""
        out = []
        for profile in self.profiles():
            if profile.kind == "none":
                state = (True, "always available (no model)")
            elif not profile.active:
                state = (False, "inactive")
            else:
                try:
                    state = self._build(profile).health()
                except p.ProviderConfigError as exc:
                    state = (False, str(exc))
            calls = self.conn.execute("SELECT COUNT(*), SUM(status = 'failed'), SUM(estimated_cost), SUM(actual_cost), "
                                      "SUM(input_tokens), SUM(output_tokens) FROM provider_calls WHERE provider = ?",
                                      (profile.kind,)).fetchone()
            out.append({"profile": profile, "available": state[0], "reason": state[1], "calls": calls[0] or 0,
                        "failures": calls[1] or 0, "estimated_cost": calls[2] or 0, "actual_cost": calls[3],
                        "input_tokens": calls[4] or 0, "output_tokens": calls[5] or 0,
                        "roles": sorted(r for r, pid in self.routes().items() if pid == profile.profile_id)})
        return out
