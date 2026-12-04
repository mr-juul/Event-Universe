"""Central agent orchestrator: plans workflows, persists tasks with dependencies, assigns them to agents,
enforces limits, retries safely, records every run and decision, and turns results into follow-up work.

Agents never start work themselves; every task is created here. The orchestrator is driven by the existing
persistent scheduler (job type `agent_cycle`) or manually from the CLI; it has no scheduler of its own.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from .. import audit
from ..db import iso, transaction, utc_now
from ..jobs import JobQueue, sanitize_error
from .editorial import RECOMMENDATION_TO_TYPE, ContentStore
from .implementations import GENERIC_AI, IMPLEMENTATIONS, AgentContext, ai_note
from .providers import LimitReached, ProviderManager, ProviderPending, ProviderUnavailable, build_provider
from .provider_registry import ProviderRegistry
from .registry import AgentRegistry
from .research import ResearchService
from .schema import validate
from .settings import AgentSettings
from .tools import ToolBox, ToolDenied, ToolEnv, ToolLimitReached
from .web import PageReader

AGENT_CYCLE_JOB = "agent_cycle"
NOTIFICATION_JOBS = ("event_site_linked", "event_updated")
TERMINAL = ("completed", "failed", "cancelled")
STORY_STEPS = ("research_story", "draft_content", "revise_content")

# step: (task_type, agent, depends_on, description)
PLANS: dict[str, list[tuple[str, str, str, list[str], str]]] = {
    "event_intake": [
        ("verify", "verify_event", "event-research", [], "Verify the event against official sources"),
        ("enrich", "enrich_event", "event-enrichment", ["verify"], "Enrich the event with categories and relations"),
        ("assess", "assess_event", "editorial-director", ["enrich"], "Assess the editorial opportunity"),
    ],
    "trend_scan": [
        ("scan", "scan_trends", "trend-intelligence", [], "Find clusters, recurring performers and themes"),
        ("select", "select_opportunities", "editorial-director", ["scan"], "Select guide and feature opportunities"),
    ],
    "content_production": [
        ("research", "research_story", "event-research", [], "Research (or reuse research for) the story's events"),
        ("draft", "draft_content", "journalist", ["research"], "Write the draft"),
        ("images", "research_images", "image-research", ["draft"], "Research images and their rights"),
        ("seo", "seo_review", "seo", ["draft"], "SEO review and metadata proposal"),
        ("geo", "geo_review", "geo", ["draft"], "GEO review and structured data proposal"),
        ("review", "editorial_review", "editor-in-chief", ["images", "seo", "geo"], "Editor-in-Chief review"),
    ],
    "operations_review": [
        ("review", "operations_review", "platform-director", [], "Operational health summary"),
    ],
    "geo_distribution": [
        ("distribute", "distribute_events", "geo-distribution", [], "Place upcoming events on the right sites"),
    ],
    "site_design": [
        ("design", "design_sites", "site-design", [], "Keep every site on the house style"),
    ],
    "source_scouting": [
        ("scout", "scout_sources", "source-scout", [], "Find new websites with upcoming events"),
    ],
    "source_watch": [
        ("watch", "watch_sources", "source-watch", [], "Pause sources that keep failing"),
    ],
    "data_stewardship": [
        ("steward", "steward_data", "data-steward", [], "Decide duplicates, corrections, held drafts and ticket links"),
    ],
    "image_rights": [
        ("rights", "decide_images", "image-rights", [], "Decide image rights"),
    ],
    "social_posting": [
        ("posts", "plan_posts", "social-media", [], "Write today's social posts"),
    ],
}
# Platform maintenance that runs on a clock instead of an event: (workflow, subject type, subject, every N hours).
PERIODIC = (("geo_distribution", "sites", "all", 1), ("site_design", "sites", "all", 6))
# Only while the owner's autopilot setting is on: the agents that take the decisions a person used to take.
AUTOPILOT = (("data_stewardship", "events", "all", 1), ("image_rights", "images", "all", 1),
             ("source_watch", "sources", "all", 3), ("social_posting", "sites", "all", 2),
             ("source_scouting", "sources", "all", 6))
AUTOPILOT_TYPES = frozenset(w for w, _, _, _ in AUTOPILOT)


class OrchestratorError(ValueError):
    pass


def _loads(value: str | None, default: Any) -> Any:
    return json.loads(value) if value else default


class Orchestrator:
    def __init__(self, conn: sqlite3.Connection, *, manager: ProviderManager | None = None,
                 page_reader: Callable[[], PageReader] | None = None, env: Mapping[str, str] | None = None,
                 clock: Callable[[], datetime] = utc_now, worker_id: str | None = None,
                 provider_registry: "ProviderRegistry | None" = None):
        self.conn = conn
        self.clock = clock
        self.env = env
        self.registry = AgentRegistry(conn)
        self.settings = AgentSettings(conn)
        self.manager = manager or ProviderManager(conn, build_provider(env), env=env, clock=clock)
        # An explicitly injected manager (tests, CLI) keeps full control; otherwise roles are routed by profile.
        self.provider_registry = provider_registry if provider_registry is not None else (
            None if manager is not None else ProviderRegistry(conn, env=env, clock=clock))
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self._reader: PageReader | None = None
        self.page_reader = page_reader or self._default_reader

    def _default_reader(self) -> PageReader:
        if self._reader is None:  # one reader per orchestrator so per-host throttling spans the whole batch
            self._reader = PageReader(clock=self.clock)
        return self._reader

    # -- workflows ------------------------------------------------------------------------------------------

    def start_workflow(self, workflow_type: str, subject_type: str, subject_id: str, *, subject_hash: str,
                       trigger: str, priority: int = 100, now: datetime | None = None,
                       force_research: bool = False) -> tuple[str, bool]:
        if workflow_type not in PLANS:
            raise OrchestratorError(f"unknown workflow {workflow_type!r}")
        now_dt = now or self.clock()
        key = f"{workflow_type}:{subject_type}:{subject_id}:{subject_hash}"
        existing = self.conn.execute("SELECT workflow_id FROM workflows WHERE idempotency_key = ?", (key,)).fetchone()
        if existing:
            return existing["workflow_id"], False
        paused = self._quota_pause(workflow_type, subject_id, now_dt)
        inputs, skip = self._plan_inputs(workflow_type, subject_id, now_dt)
        if force_research and "verify" in inputs:
            inputs["verify"]["force"] = True
        workflow_id = str(uuid.uuid4())
        now_s = iso(now_dt)
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO workflows(workflow_id, workflow_type, subject_type, subject_id, subject_hash, "
                "idempotency_key, status, priority, trigger, summary_json, created_at, updated_at, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (workflow_id, workflow_type, subject_type, subject_id, subject_hash, key,
                 "completed" if skip else "running", priority, trigger, json.dumps({"skipped": skip} if skip else {}),
                 now_s, now_s, now_s if skip else None))
            if not skip:
                from ..workflow_config import plan_for
                for step, task_type, agent_id, deps, description in plan_for(self.conn, workflow_type):
                    self._add_task(workflow_id, step, task_type, agent_id, deps, description, inputs.get(step, {}),
                                   priority, now_dt)
            audit.record(self.conn, "orchestrator", "workflow.skipped" if skip else "workflow.started", "workflow",
                         workflow_id, {"type": workflow_type, "subject": subject_id, "trigger": trigger,
                                       "reason": skip}, now_dt)
            if paused and not skip:
                # Paused, not dropped: the first tasks wait until the quota window has room again.
                self.conn.execute("UPDATE agent_tasks SET status = 'waiting', run_after = ?, wait_reason = ? WHERE "
                                  "workflow_id = ? AND status = 'planned'",
                                  (iso(paused.resume_at), f"quota: {paused}"[:500], workflow_id))
                self.conn.execute("UPDATE workflows SET status = 'waiting' WHERE workflow_id = ?", (workflow_id,))
                audit.record(self.conn, "orchestrator", "workflow.paused_quota", "workflow", workflow_id,
                             {"quota": paused.key, "resume_at": iso(paused.resume_at)}, now_dt)
        return workflow_id, True

    def _quota_pause(self, workflow_type: str, subject_id: str, now: datetime):
        from .. import quotas
        if not quotas.enforced(self.conn):
            return None
        if workflow_type == "event_intake":
            events = [subject_id]
            keys = ["quota_pipeline_runs_per_day", "quota_research_tasks_per_day", "quota_site_tasks_per_day"]
        elif workflow_type == "content_production":
            row = self.conn.execute("SELECT event_ids_json FROM opportunities WHERE opportunity_id = ?",
                                    (subject_id,)).fetchone()
            events = json.loads(row[0]) if row else []
            keys = ["quota_pipeline_runs_per_day", "quota_articles_per_week", "quota_site_articles_per_week",
                    "quota_site_tasks_per_day"]
        else:
            events, keys = [], ["quota_pipeline_runs_per_day"]
        sites = [r[0] for r in self.conn.execute(
            "SELECT DISTINCT site_id FROM event_site_links WHERE active = 1 AND event_id IN (SELECT value FROM "
            "json_each(?))", (json.dumps(events),))]
        try:
            quotas.check(self.conn, keys, site_ids=sites, now=now)
        except quotas.QuotaExceeded as exc:
            return exc
        return None

    def _plan_inputs(self, workflow_type: str, subject_id: str, now: datetime) -> tuple[dict, str | None]:
        """Decide whether the workflow is relevant and what each step receives."""
        ttl = int(self.settings.get("research_ttl_days"))
        if workflow_type == "event_intake":
            event = self.conn.execute("SELECT * FROM events WHERE event_id = ?", (subject_id,)).fetchone()
            if event is None:
                return {}, "event no longer exists"
            if event["event_status"] == "cancelled":
                return {}, "event is cancelled"
            if max(event["start_date"], (event["end_datetime"] or "")[:10]) < now.date().isoformat():
                return {}, "event is in the past"  # a running season or exhibition is still current
            if not self.conn.execute("SELECT 1 FROM event_site_links WHERE event_id = ? AND active = 1",
                                     (subject_id,)).fetchone():
                return {}, "event is not inside any active site"
            return {"verify": {"event_ids": [subject_id], "ttl_days": ttl}, "enrich": {"event_id": subject_id},
                    "assess": {"event_id": subject_id}}, None
        if workflow_type == "trend_scan":
            return {"scan": {"window_days": int(self.settings.get("trend_window_days"))},
                    "select": {"$from": {"opportunity_ids": "scan.opportunity_ids"}}}, None
        if workflow_type == "content_production":
            opportunity = self.conn.execute("SELECT * FROM opportunities WHERE opportunity_id = ?",
                                            (subject_id,)).fetchone()
            if opportunity is None:
                raise OrchestratorError(f"unknown opportunity {subject_id}")
            if opportunity["recommendation"] == "no_article":
                return {}, "opportunity recommends no article"
            content_id = ContentStore(self.conn).create(RECOMMENDATION_TO_TYPE[opportunity["recommendation"]],
                                                        subject_id, now=now)
            base = {"content_id": content_id, "opportunity_id": subject_id}
            return {"research": {"event_ids": json.loads(opportunity["event_ids_json"]), "ttl_days": ttl,
                                 "purpose": "story"},
                    "draft": base, "images": base, "seo": base, "geo": base, "review": base}, None
        if workflow_type == "geo_distribution":
            return {"distribute": {}}, None
        if workflow_type == "site_design":
            return {"design": {} if subject_id == "all" else {"site_id": subject_id}}, None
        if workflow_type in AUTOPILOT_TYPES:
            return {PLANS[workflow_type][0][0]: {}}, None
        return {"review": {"window_hours": 24}}, None

    def _add_task(self, workflow_id: str, step: str, task_type: str, agent_id: str, deps: list[str],
                  description: str, task_input: dict, priority: int, now: datetime) -> str:
        definition = self.registry.get(agent_id)
        attempts = min(definition.limits["max_attempts"], int(self.settings.get("max_task_attempts")))
        task_id = str(uuid.uuid4())
        dep_ids = []
        for dep in deps:
            row = self.conn.execute("SELECT task_id FROM agent_tasks WHERE idempotency_key = ?",
                                    (f"{workflow_id}:{dep}",)).fetchone()
            if row is None:
                raise OrchestratorError(f"dependency {dep} is not planned")
            dep_ids.append(row["task_id"])
        now_s = iso(now)
        self.conn.execute(
            "INSERT INTO agent_tasks(task_id, workflow_id, task_type, description, priority, status, agent_id, "
            "idempotency_key, input_json, max_attempts, run_after, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (task_id, workflow_id, task_type, description, priority, "pending" if dep_ids else "planned", agent_id,
             f"{workflow_id}:{step}", json.dumps(task_input), attempts, now_s, now_s, now_s))
        for dep_id in dep_ids:
            self.conn.execute("INSERT INTO task_dependencies(task_id, depends_on) VALUES (?, ?)", (task_id, dep_id))
        return task_id

    # -- scheduling of tasks --------------------------------------------------------------------------------

    def _maintain(self, now: datetime) -> dict[str, int]:
        now_s = iso(now)
        counts = {}
        from .. import recovery
        if recovery.enabled(self.conn):
            counts.update({f"recovery_{k}": v for k, v in recovery.recover_tasks(self.conn, now).items()})
        with transaction(self.conn):
            expired = self.conn.execute(
                "SELECT task_id FROM agent_tasks WHERE status IN ('assigned', 'running') AND lease_expires_at < ?",
                (now_s,)).fetchall()
            for row in expired:
                self.conn.execute("UPDATE agent_runs SET status = 'failed', error = 'lease expired (process stopped)', "
                                  "finished_at = ? WHERE task_id = ? AND status = 'running'", (now_s, row["task_id"]))
                self.conn.execute("UPDATE agent_tasks SET status = 'planned', lease_owner = NULL, lease_expires_at = NULL, "
                                  "error = 'recovered after lease expiry', updated_at = ? WHERE task_id = ?",
                                  (now_s, row["task_id"]))
            counts["recovered"] = len(expired)
            counts["resumed"] = self.conn.execute(
                "UPDATE agent_tasks SET status = 'planned', updated_at = ? WHERE status = 'waiting' AND run_after <= ?",
                (now_s, now_s)).rowcount
            counts["cancelled"] = self._cancel_orphans(now_s)
            counts["promoted"] = self.conn.execute(
                "UPDATE agent_tasks SET status = 'planned', updated_at = ? WHERE status = 'pending' AND NOT EXISTS ("
                "SELECT 1 FROM task_dependencies d JOIN agent_tasks t ON t.task_id = d.depends_on "
                "WHERE d.task_id = agent_tasks.task_id AND t.status != 'completed')", (now_s,)).rowcount
        return counts

    def _cancel_orphans(self, now_s: str) -> int:
        total = 0
        while True:
            changed = self.conn.execute(
                "UPDATE agent_tasks SET status = 'cancelled', error = 'dependency failed or was cancelled', "
                "updated_at = ? WHERE status = 'pending' AND EXISTS (SELECT 1 FROM task_dependencies d "
                "JOIN agent_tasks t ON t.task_id = d.depends_on WHERE d.task_id = agent_tasks.task_id "
                "AND t.status IN ('failed', 'cancelled'))", (now_s,)).rowcount
            total += changed
            if not changed:
                return total

    def _claim(self, now: datetime) -> sqlite3.Row | None:
        now_s = iso(now)
        lease = int(self.settings.get("task_lease_seconds"))
        with transaction(self.conn):
            busy = self.conn.execute("SELECT COUNT(*) FROM agent_tasks WHERE status IN ('assigned', 'running') "
                                     "AND lease_expires_at >= ?", (now_s,)).fetchone()[0]
            if busy >= int(self.settings.get("max_concurrent_tasks")):
                return None
            row = self.conn.execute(
                "SELECT t.task_id FROM agent_tasks t JOIN workflows w ON w.workflow_id = t.workflow_id "
                "WHERE t.status = 'planned' AND t.run_after <= ? AND w.status IN ('running', 'waiting') "
                "ORDER BY t.priority, w.priority, t.created_at LIMIT 1", (now_s,)).fetchone()
            if row is None:
                return None
            self.conn.execute(
                "UPDATE agent_tasks SET status = 'assigned', attempts = attempts + 1, lease_owner = ?, "
                "lease_expires_at = ?, updated_at = ? WHERE task_id = ? AND status = 'planned'",
                (self.worker_id, iso(now + timedelta(seconds=lease)), now_s, row["task_id"]))
            return self.conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (row["task_id"],)).fetchone()

    def _resolve_input(self, task: sqlite3.Row) -> dict:
        data = _loads(task["input_json"], {})
        for key, ref in data.pop("$from", {}).items():
            step, field = ref.split(".", 1)
            source = self.conn.execute("SELECT output_json FROM agent_tasks WHERE idempotency_key = ?",
                                       (f"{task['workflow_id']}:{step}",)).fetchone()
            data[key] = _loads(source["output_json"] if source else None, {}).get(field)
        return data

    def run(self, *, max_tasks: int | None = None, now: datetime | None = None) -> dict[str, Any]:
        limit = int(max_tasks if max_tasks is not None else self.settings.get("max_tasks_per_batch"))
        summary: dict[str, Any] = {"maintenance": self._maintain(now or self.clock()), "executed": 0,
                                   "outcomes": {}, "tasks": []}
        for _ in range(limit):
            moment = now or self.clock()
            task = self._claim(moment)
            if task is None:
                self._maintain(moment)
                task = self._claim(moment)
                if task is None:
                    break
            outcome = self.execute(task, moment)
            summary["executed"] += 1
            summary["outcomes"][outcome] = summary["outcomes"].get(outcome, 0) + 1
            summary["tasks"].append({"task_id": task["task_id"], "agent": task["agent_id"],
                                     "type": task["task_type"], "outcome": outcome})
        summary["limit_reached"] = summary["executed"] >= limit
        return summary

    def run_parallel(self, workers: int, *, max_tasks: int | None = None, now: datetime | None = None
                     ) -> dict[str, Any]:
        """Several workers take tasks at the same time, each on its own database connection (SQLite in WAL mode
        with BEGIN IMMEDIATE serialises the short writes; agents mostly wait for web pages or an AI provider).
        Dependencies still hold: a task is only claimable once the tasks it depends on are completed, and no more
        than ``max_concurrent_tasks`` are ever leased at once. In-memory databases run on one worker."""
        path = self.conn.execute("PRAGMA database_list").fetchone()[2]
        if workers <= 1 or not path:
            return self.run(max_tasks=max_tasks, now=now)
        import threading
        from ..db import connect
        limit = int(max_tasks if max_tasks is not None else self.settings.get("max_tasks_per_batch"))
        share = -(-limit // workers)
        results: list[dict] = []
        errors: list[BaseException] = []

        def work(index: int) -> None:
            conn = connect(path)
            try:
                worker = Orchestrator(conn, env=self.env, clock=self.clock, worker_id=f"{self.worker_id}#{index}",
                                      page_reader=self.page_reader)  # one shared reader: per-host pauses hold
                results.append(worker.run(max_tasks=share, now=now))
            except BaseException as exc:  # noqa: BLE001 - reported below, the other workers finish their tasks
                errors.append(exc)
            finally:
                conn.close()

        threads = [threading.Thread(target=work, args=(i,), name=f"agent-worker-{i}") for i in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if errors and not results:
            raise errors[0]
        summary: dict[str, Any] = {"maintenance": {}, "executed": 0, "outcomes": {}, "tasks": [],
                                   "workers": workers}
        for r in results:
            summary["executed"] += r["executed"]
            summary["tasks"] += r["tasks"]
            for key, value in r["outcomes"].items():
                summary["outcomes"][key] = summary["outcomes"].get(key, 0) + value
        summary["limit_reached"] = summary["executed"] >= limit
        if errors:
            summary["worker_errors"] = [str(e)[:200] for e in errors]
        return summary

    # -- execution ------------------------------------------------------------------------------------------

    def _manager_for(self, agent_id: str) -> ProviderManager:
        """Per-role provider routing; the default manager is kept while the role routes to deterministic mode."""
        if self.provider_registry is None:
            return self.manager
        provider, profile, _ = self.provider_registry.provider_for(agent_id)
        if profile.kind == "none":
            return self.manager
        return ProviderManager(self.conn, provider, env=self.env, clock=self.clock)

    def execute(self, task: sqlite3.Row, now: datetime) -> str:
        definition = self.registry.get(task["agent_id"])
        now_s = iso(now)
        if not definition.enabled:
            self._wait(task, None, "agent is disabled", now + timedelta(hours=1), now)
            return "waiting"
        if task["task_type"] in STORY_STEPS and self._story_expired(task, now):
            return "cancelled"
        task_input = self._resolve_input(task)
        manager = self._manager_for(definition.agent_id)
        run_id = str(uuid.uuid4())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO agent_runs(run_id, task_id, workflow_id, agent_id, agent_version, attempt, execution_mode, "
                "provider, status, input_refs_json, started_at) VALUES (?, ?, ?, ?, ?, ?, 'deterministic', ?, "
                "'running', ?, ?)",
                (run_id, task["task_id"], task["workflow_id"], definition.agent_id, definition.version,
                 task["attempts"], manager.provider.name, json.dumps(_refs(task_input)), now_s))
            self.conn.execute("UPDATE agent_tasks SET status = 'running', agent_version = ?, "
                              "started_at = COALESCE(started_at, ?), updated_at = ? WHERE task_id = ?",
                              (definition.version, now_s, now_s, task["task_id"]))
        env = ToolEnv(self.conn, now, definition.agent_id, task["task_id"], task["workflow_id"], run_id,
                      self.page_reader)
        tools = ToolBox(env, definition)
        ctx = AgentContext(definition, {**dict(task), "input": task_input}, tools, manager, now, run_id,
                           approved_over_limit=bool(task_input.get("approved_over_limit")))
        ctx.owner_ai = bool(self.provider_registry and self.provider_registry.agent_choice(definition.agent_id))
        outcome, error, output = "completed", "", None
        try:
            output = IMPLEMENTATIONS[definition.agent_id](ctx)
            problems = validate(output, definition.output_schema)
            if problems:
                raise OrchestratorError(f"output violates the agent's schema: {problems[:3]}")
            if ctx.owner_ai and definition.agent_id in GENERIC_AI:
                note = ai_note(ctx, output)
                if note:
                    output = {**output, "ai_note": note}
        except ProviderPending:
            outcome, error = "waiting", "AI result pending at the provider"
            self._wait(task, run_id, error, now + timedelta(minutes=2), now)
        except ProviderUnavailable as exc:
            outcome, error = "waiting", f"AI provider unavailable: {exc}"
            self._wait(task, run_id, error, now + timedelta(seconds=int(self.settings.get("provider_wait_seconds"))), now)
        except LimitReached as exc:
            error = f"resource limit: {exc}"
            if str(exc).startswith("workflow"):
                outcome = "awaiting_approval"
                self._wait(task, run_id, error, now, now, status="awaiting_approval")
            else:
                outcome = "waiting"
                self._wait(task, run_id, error, now + timedelta(hours=1), now)
        except (ToolDenied, ToolLimitReached) as exc:
            outcome, error = "denied" if isinstance(exc, ToolDenied) else "failed", f"{type(exc).__name__}: {exc}"
            self._fail(task, run_id, error, now, permanent=True)
        except Exception as exc:  # recorded; retried with backoff until max_attempts
            error = sanitize_error(exc) or type(exc).__name__
            outcome = self._fail(task, run_id, error, now)
        else:
            self._complete(task, run_id, output, ctx.output_refs, now)
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE agent_runs SET status = CASE WHEN status = 'running' THEN ? ELSE status END, finished_at = ?, "
                "execution_mode = ?, model = ?, tool_calls = ?, ai_calls = ?, usage_json = ?, estimated_cost = ?, "
                "decision = ?, output_refs_json = ?, error = ? WHERE run_id = ?",
                ({"completed": "completed", "failed": "failed", "retry": "failed", "denied": "denied"}.get(
                    outcome, "waiting"),
                 iso(self.clock() if now is None else now), "ai" if ctx.ai_calls else "deterministic", ctx.model,
                 tools.calls, ctx.ai_calls, json.dumps(ctx.usage),
                 ctx.ai_calls * float(self.settings.get("estimated_cost_per_ai_call")),
                 "; ".join(ctx.decisions)[:4000], json.dumps(ctx.output_refs), error[:2000], run_id))
        return outcome

    def _story_expired(self, task: sqlite3.Row, now: datetime) -> bool:
        """A story whose events are all past or cancelled is closed instead of failing the journalist three times."""
        workflow = self.conn.execute("SELECT workflow_type, subject_id FROM workflows WHERE workflow_id = ?",
                                     (task["workflow_id"],)).fetchone()
        if workflow is None or workflow["workflow_type"] != "content_production":
            return False
        row = self.conn.execute("SELECT event_ids_json FROM opportunities WHERE opportunity_id = ?",
                                (workflow["subject_id"],)).fetchone()
        event_ids = _loads(row["event_ids_json"] if row else None, [])
        if not event_ids or self.conn.execute(
                "SELECT 1 FROM events WHERE event_id IN (SELECT value FROM json_each(?)) AND event_status != 'cancelled' "
                "AND start_date >= ? LIMIT 1", (json.dumps(event_ids), now.date().isoformat())).fetchone():
            return False
        reason = "story expired: every event is past or cancelled"
        now_s = iso(now)
        with transaction(self.conn):
            self.conn.execute("UPDATE agent_tasks SET status = 'cancelled', error = ?, attempts = CASE WHEN task_id = ? "
                              "THEN MAX(0, attempts - 1) ELSE attempts END, lease_owner = NULL, lease_expires_at = NULL, "
                              "updated_at = ? WHERE workflow_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')",
                              (reason, task["task_id"], now_s, task["workflow_id"]))
            item = self.conn.execute("SELECT content_id, status, current_revision FROM content_items WHERE "
                                     "opportunity_id = ?", (workflow["subject_id"],)).fetchone()
            if item and item["status"] in ("drafting", "in_review", "revision_requested"):
                # Never written: nothing to keep. Written: a person decides what happens to the text.
                status = "rejected" if item["status"] == "drafting" else "unresolved"
                self.conn.execute("UPDATE content_items SET status = ?, updated_at = ? WHERE content_id = ?",
                                  (status, now_s, item["content_id"]))
                ContentStore(self.conn).record_decision(item["content_id"], item["current_revision"] or None, status,
                                                        actor="agent:orchestrator",
                                                        reasons=[{"code": "story_expired", "detail": reason}], now=now)
            self.conn.execute("UPDATE workflows SET summary_json = ? WHERE workflow_id = ?",
                              (json.dumps({"skipped": reason}), task["workflow_id"]))
            audit.record(self.conn, "orchestrator", "workflow.story_expired", "workflow", task["workflow_id"],
                         {"opportunity": workflow["subject_id"], "task": task["task_id"]}, now)
        self._finish_workflow(task["workflow_id"], now)
        return True

    def _wait(self, task: sqlite3.Row, run_id: str | None, reason: str, until: datetime, now: datetime,
              status: str = "waiting") -> None:
        with transaction(self.conn):
            # Waiting is not a failure: the attempt is given back.
            self.conn.execute("UPDATE agent_tasks SET status = ?, wait_reason = ?, run_after = ?, attempts = MAX(0, "
                              "attempts - 1), lease_owner = NULL, lease_expires_at = NULL, updated_at = ? "
                              "WHERE task_id = ?", (status, reason[:500], iso(until), iso(now), task["task_id"]))
            self.conn.execute("UPDATE workflows SET status = 'waiting', updated_at = ? WHERE workflow_id = ? "
                              "AND status = 'running'", (iso(now), task["workflow_id"]))

    def _fail(self, task: sqlite3.Row, run_id: str, error: str, now: datetime, *, permanent: bool = False) -> str:
        current = self.conn.execute("SELECT attempts, max_attempts FROM agent_tasks WHERE task_id = ?",
                                    (task["task_id"],)).fetchone()
        now_s = iso(now)
        with transaction(self.conn):
            if not permanent and current["attempts"] < current["max_attempts"]:
                backoff = int(self.settings.get("retry_backoff_seconds")) * current["attempts"]
                retry_at, reason = now + timedelta(seconds=backoff), error
                from .. import quotas
                try:
                    quotas.check(self.conn, ["quota_retries_per_day"], now=now)
                except quotas.QuotaExceeded as exc:
                    retry_at, reason = max(retry_at, exc.resume_at), f"{error} (retry paused: {exc})"
                self.conn.execute("UPDATE agent_tasks SET status = 'planned', error = ?, run_after = ?, "
                                  "lease_owner = NULL, lease_expires_at = NULL, updated_at = ? WHERE task_id = ?",
                                  (reason[:2000], iso(retry_at), now_s, task["task_id"]))
                return "retry"
            self.conn.execute("UPDATE agent_tasks SET status = 'failed', error = ?, completed_at = ?, lease_owner = NULL, "
                              "lease_expires_at = NULL, updated_at = ? WHERE task_id = ?",
                              (error[:2000], now_s, now_s, task["task_id"]))
            self._cancel_orphans(now_s)
            audit.record(self.conn, "orchestrator", "task.failed", "task", task["task_id"],
                         {"agent": task["agent_id"], "error": error[:300]}, now)
        self._finish_workflow(task["workflow_id"], now)
        return "failed"

    def _complete(self, task: sqlite3.Row, run_id: str, output: dict, refs: list[str], now: datetime) -> None:
        now_s = iso(now)
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE agent_tasks SET status = 'completed', output_json = ?, output_refs_json = ?, error = '', "
                "wait_reason = '', completed_at = ?, lease_owner = NULL, lease_expires_at = NULL, updated_at = ? "
                "WHERE task_id = ?", (json.dumps(output, ensure_ascii=False, default=str), json.dumps(refs), now_s,
                                      now_s, task["task_id"]))
            self.conn.execute("UPDATE workflows SET status = 'running', updated_at = ? WHERE workflow_id = ? "
                              "AND status = 'waiting'", (now_s, task["workflow_id"]))
            self.conn.execute(
                "UPDATE agent_tasks SET status = 'planned', updated_at = ? WHERE status = 'pending' AND task_id IN "
                "(SELECT task_id FROM task_dependencies WHERE depends_on = ?) AND NOT EXISTS (SELECT 1 FROM "
                "task_dependencies d JOIN agent_tasks t ON t.task_id = d.depends_on WHERE d.task_id = agent_tasks.task_id "
                "AND t.status != 'completed')", (now_s, task["task_id"]))
        self._follow_up(task, output, now)
        self._finish_workflow(task["workflow_id"], now)

    def _follow_up(self, task: sqlite3.Row, output: dict, now: datetime) -> None:
        from ..intelligence import pipeline

        pipeline.after_task(self.conn, task, self._resolve_input(task), output, now)
        if task["task_type"] in ("assess_event", "select_opportunities"):
            for decision in output.get("decisions", []):
                if decision["status"] == "selected" and decision["recommendation"] != "no_article" and \
                        pipeline.gate_production(self.conn, decision["opportunity_id"], now):
                    self.start_workflow("content_production", "opportunity", decision["opportunity_id"],
                                        subject_hash="1", trigger=f"task:{task['task_id']}", now=now)
        elif task["task_type"] == "editorial_review" and output.get("status") == "revision_requested":
            workflow = self.conn.execute("SELECT * FROM workflows WHERE workflow_id = ?",
                                         (task["workflow_id"],)).fetchone()
            self._add_revision_cycle(task["workflow_id"], output["content_id"], workflow["subject_id"],
                                     output.get("feedback", []), task["priority"], now)

    def _add_revision_cycle(self, wf: str, content_id: str, opportunity_id: str, feedback: list, priority: int,
                            now: datetime) -> None:
        cycle = self.conn.execute("SELECT COUNT(*) FROM agent_tasks WHERE workflow_id = ? AND task_type = "
                                  "'revise_content'", (wf,)).fetchone()[0] + 1
        base = {"content_id": content_id, "opportunity_id": opportunity_id}
        with transaction(self.conn):
            self._add_task(wf, f"revise-{cycle}", "revise_content", "journalist", [],
                           f"Revision {cycle}: address the review feedback", {**base, "feedback": feedback}, priority, now)
            self._add_task(wf, f"seo-{cycle}", "seo_review", "seo", [f"revise-{cycle}"],
                           f"SEO review of revision {cycle}", base, priority, now)
            self._add_task(wf, f"geo-{cycle}", "geo_review", "geo", [f"revise-{cycle}"],
                           f"GEO review of revision {cycle}", base, priority, now)
            self._add_task(wf, f"review-{cycle}", "editorial_review", "editor-in-chief",
                           [f"seo-{cycle}", f"geo-{cycle}"], f"Editor-in-Chief review of revision {cycle}",
                           base, priority, now)
            self.conn.execute("UPDATE workflows SET status = 'running', completed_at = NULL, updated_at = ? "
                              "WHERE workflow_id = ?", (iso(now), wf))
            audit.record(self.conn, "orchestrator", "workflow.revision", "workflow", wf, {"cycle": cycle}, now)

    def request_revision(self, content_id: str, note: str, *, actor: str, now: datetime | None = None) -> str:
        """A person asks for a revision: the content goes back through journalist, SEO, GEO and Editor-in-Chief."""
        now_dt = now or self.clock()
        store = ContentStore(self.conn)
        item = store.get(content_id)
        if not item["opportunity_id"]:
            raise OrchestratorError("content has no opportunity to revise against")
        workflow = self.conn.execute("SELECT * FROM workflows WHERE workflow_type = 'content_production' AND "
                                     "subject_id = ?", (item["opportunity_id"],)).fetchone()
        if workflow is None:
            raise OrchestratorError("no production workflow for this content")
        if self.conn.execute("SELECT 1 FROM agent_tasks WHERE workflow_id = ? AND status NOT IN "
                             "('completed', 'failed', 'cancelled')", (workflow["workflow_id"],)).fetchone():
            raise OrchestratorError("the workflow still has open tasks")
        store.human_decide(content_id, "revise", actor=actor, note=note, now=now_dt)
        self._add_revision_cycle(workflow["workflow_id"], content_id, item["opportunity_id"],
                                 [{"check": "human_review", "problem": note, "fix": note}], workflow["priority"],
                                 now_dt)
        return workflow["workflow_id"]

    def _finish_workflow(self, workflow_id: str, now: datetime) -> None:
        open_tasks = self.conn.execute("SELECT COUNT(*) FROM agent_tasks WHERE workflow_id = ? AND status NOT IN "
                                       "('completed', 'failed', 'cancelled')", (workflow_id,)).fetchone()[0]
        if open_tasks:
            return
        failed = self.conn.execute("SELECT COUNT(*) FROM agent_tasks WHERE workflow_id = ? AND status = 'failed'",
                                   (workflow_id,)).fetchone()[0]
        workflow = self.conn.execute("SELECT * FROM workflows WHERE workflow_id = ?", (workflow_id,)).fetchone()
        summary = _loads(workflow["summary_json"], {})
        if workflow["workflow_type"] == "content_production":
            item = self.conn.execute("SELECT content_id, status, current_revision, revision_cycles FROM content_items "
                                     "WHERE opportunity_id = ?", (workflow["subject_id"],)).fetchone()
            summary["content"] = dict(item) if item else None
        summary["failed_tasks"] = failed
        with transaction(self.conn):
            self.conn.execute("UPDATE workflows SET status = ?, summary_json = ?, completed_at = ?, updated_at = ? "
                              "WHERE workflow_id = ?", ("failed" if failed else "completed", json.dumps(summary),
                                                        iso(now), iso(now), workflow_id))

    # -- manual control --------------------------------------------------------------------------------------

    def cancel_task(self, task_id: str, *, actor: str, now: datetime | None = None) -> None:
        now_dt = now or self.clock()
        with transaction(self.conn):
            changed = self.conn.execute("UPDATE agent_tasks SET status = 'cancelled', error = ?, updated_at = ? "
                                        "WHERE task_id = ? AND status NOT IN ('completed', 'failed', 'cancelled', "
                                        "'running', 'assigned')", (f"cancelled by {actor}", iso(now_dt), task_id)).rowcount
            if not changed:
                raise OrchestratorError("task is not cancellable (unknown, running or finished)")
            self._cancel_orphans(iso(now_dt))
            audit.record(self.conn, actor, "task.cancelled", "task", task_id, {}, now_dt)
        row = self.conn.execute("SELECT workflow_id FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
        self._finish_workflow(row["workflow_id"], now_dt)

    def retry_task(self, task_id: str, *, actor: str, now: datetime | None = None) -> None:
        now_dt = now or self.clock()
        with transaction(self.conn):
            task = self.conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if task is None or task["status"] != "failed":
                raise OrchestratorError("only failed tasks can be retried")
            self.conn.execute("UPDATE agent_tasks SET status = 'planned', attempts = 0, run_after = ?, updated_at = ?, "
                              "completed_at = NULL WHERE task_id = ?", (iso(now_dt), iso(now_dt), task_id))
            self.conn.execute("UPDATE agent_tasks SET status = 'pending', error = '', updated_at = ? WHERE status = "
                              "'cancelled' AND task_id IN (SELECT task_id FROM task_dependencies WHERE depends_on = ?)",
                              (iso(now_dt), task_id))
            self.conn.execute("UPDATE workflows SET status = 'running', completed_at = NULL, updated_at = ? "
                              "WHERE workflow_id = ?", (iso(now_dt), task["workflow_id"]))
            audit.record(self.conn, actor, "task.retried", "task", task_id, {}, now_dt)

    def approve_task(self, task_id: str, *, actor: str, now: datetime | None = None) -> None:
        """Owner approval to exceed the per-workflow AI limits for one task (daily limits still apply)."""
        now_dt = now or self.clock()
        with transaction(self.conn):
            task = self.conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if task is None or task["status"] != "awaiting_approval":
                raise OrchestratorError("task is not awaiting approval")
            data = {**_loads(task["input_json"], {}), "approved_over_limit": True, "approved_by": actor}
            self.conn.execute("UPDATE agent_tasks SET status = 'planned', input_json = ?, run_after = ?, "
                              "wait_reason = '', updated_at = ? WHERE task_id = ?",
                              (json.dumps(data), iso(now_dt), iso(now_dt), task_id))
            audit.record(self.conn, actor, "task.approved", "task", task_id, {}, now_dt)

    # -- triggers ----------------------------------------------------------------------------------------------

    def consume_notifications(self, *, limit: int, now: datetime | None = None) -> dict[str, int]:
        """Turn event notifications into intake workflows. Superseded, past and unchanged events are skipped."""
        now_dt = now or self.clock()
        queue = JobQueue(self.conn)
        counts = {"workflows": 0, "skipped": 0, "unchanged": 0}
        while counts["workflows"] < limit:
            job = queue.claim(self.worker_id, job_types=NOTIFICATION_JOBS, now=now_dt)
            if job is None:
                break
            payload = job.payload
            event = self.conn.execute("SELECT * FROM events WHERE event_id = ?", (payload.get("event_id"),)).fetchone()
            reason = None
            if event is None:
                reason = "event no longer exists"
            elif job.job_type == "event_site_linked":
                link = self.conn.execute("SELECT link_version, active FROM event_site_links WHERE event_id = ? AND "
                                         "site_id = ?", (event["event_id"], payload.get("site_id"))).fetchone()
                if link is None or not link["active"] or link["link_version"] > payload.get("link_version", 0):
                    reason = "superseded link"
            elif payload.get("event_version", 0) < event["version"]:
                reason = "superseded by a newer version"
            if reason:
                queue.complete(job.job_id, self.worker_id, {"skipped": reason}, now=now_dt)
                counts["skipped"] += 1
                continue
            workflow_id, created = self.start_workflow("event_intake", "event", event["event_id"],
                                                       subject_hash=event["content_hash"],
                                                       trigger=f"job:{job.job_type}", now=now_dt)
            queue.complete(job.job_id, self.worker_id, {"workflow_id": workflow_id, "created": created}, now=now_dt)
            counts["workflows" if created else "unchanged"] += 1
        return counts

    def ensure_daily(self, now: datetime | None = None) -> list[str]:
        now_dt = now or self.clock()
        day = now_dt.date().isoformat()
        started = []
        for workflow_type, subject_type, subject in (("trend_scan", "sites", "all"),
                                                     ("operations_review", "platform", "operations")):
            if self.conn.execute("SELECT 1 FROM workflows WHERE idempotency_key = ?",
                                 (f"{workflow_type}:{subject_type}:{subject}:{day}",)).fetchone() is None:
                self._supersede_daily(workflow_type, day, now_dt)
            workflow_id, created = self.start_workflow(workflow_type, subject_type, subject, subject_hash=day,
                                                       trigger="daily", priority=120, now=now_dt)
            if created:
                started.append(workflow_id)
        return started

    def _supersede_daily(self, workflow_type: str, day: str, now: datetime) -> int:
        """A daily scan that never started is replaced by today's: under a backlog the old scans would otherwise all
        run later, back to back, on the same data."""
        now_s = iso(now)
        superseded = 0
        rows = self.conn.execute(
            "SELECT workflow_id, subject_hash FROM workflows w WHERE workflow_type = ? AND trigger = 'daily' AND status "
            "IN ('running', 'waiting') AND subject_hash < ? AND NOT EXISTS (SELECT 1 FROM agent_tasks t WHERE "
            "t.workflow_id = w.workflow_id AND (t.started_at IS NOT NULL OR t.status IN ('assigned', 'running', "
            "'completed', 'failed', 'awaiting_approval')))", (workflow_type, day)).fetchall()
        for row in rows:
            reason = f"superseded by the {day} run before it started"
            with transaction(self.conn):
                self.conn.execute("UPDATE agent_tasks SET status = 'cancelled', error = ?, updated_at = ? WHERE "
                                  "workflow_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')",
                                  (reason, now_s, row["workflow_id"]))
                self.conn.execute("UPDATE workflows SET status = 'completed', summary_json = ?, completed_at = ?, "
                                  "updated_at = ? WHERE workflow_id = ?",
                                  (json.dumps({"skipped": reason}), now_s, now_s, row["workflow_id"]))
                audit.record(self.conn, "orchestrator", "workflow.superseded", "workflow", row["workflow_id"],
                             {"type": workflow_type, "day": row["subject_hash"], "by": day}, now)
            superseded += 1
        return superseded

    def ensure_periodic(self, now: datetime | None = None) -> list[str]:
        """Start each periodic maintenance workflow once per period, and never while the previous one still runs.
        They go before event intake (priority 90 < 100): they are short, and under a backlog of hundreds of new events
        placement, duplicates and image rights must not wait for hours."""
        now_dt = now or self.clock()
        started = []
        from ..workflow_config import periodic as configured
        periodic = configured(self.conn, PERIODIC + (AUTOPILOT if int(self.settings.get("autopilot")) else ()))
        for workflow_type, subject_type, subject, hours, enabled in periodic:
            if not enabled or self.conn.execute(
                    "SELECT 1 FROM workflows WHERE workflow_type = ? AND status IN ('running', 'waiting')",
                    (workflow_type,)).fetchone():
                continue
            bucket = (f"{now_dt.date().isoformat()}T{now_dt.hour // hours * hours:02d}" if hours <= 24 else
                      f"h{int(now_dt.timestamp() // 3600) // hours}")
            workflow_id, created = self.start_workflow(workflow_type, subject_type, subject, subject_hash=bucket,
                                                       trigger="periodic", priority=90, now=now_dt)
            if created:
                started.append(workflow_id)
        return started

    def cycle(self, now: datetime | None = None) -> dict[str, Any]:
        now_dt = now or self.clock()
        notifications = self.consume_notifications(limit=int(self.settings.get("max_new_workflows_per_cycle")),
                                                   now=now_dt)
        daily = self.ensure_daily(now_dt)
        periodic = self.ensure_periodic(now_dt)
        expired = ResearchService(self.conn).expire(now_dt)
        result = self.run_parallel(int(self.settings.get("max_concurrent_tasks")), now=now)
        return {"notifications": notifications, "daily_workflows": len(daily), "periodic_workflows": len(periodic),
                "research_expired": expired, **{k: v for k, v in result.items() if k != "tasks"}}


def _refs(data: dict) -> list[str]:
    refs = []
    for key, value in data.items():
        if key.endswith("_id") and isinstance(value, str):
            refs.append(f"{key[:-3]}:{value}")
        elif key.endswith("_ids") and isinstance(value, list):
            refs.extend(f"{key[:-4]}:{v}" for v in value if isinstance(v, str))
    return refs


def agent_cycle_handler(conn: sqlite3.Connection, factory: Callable[[], Orchestrator] | None = None):
    def handle(job) -> dict:
        AgentRegistry(conn).sync(actor="agent_cycle")
        orchestrator = factory() if factory else Orchestrator(conn)
        return orchestrator.cycle()
    return handle
