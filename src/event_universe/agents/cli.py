"""CLI commands for the agent organization. Hooked into event_universe.cli; follows its JSON-output conventions."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from ..db import utc_now
from ..scheduler import Scheduler
from .editorial import ContentStore
from .orchestrator import AGENT_CYCLE_JOB, Orchestrator
from .providers import ProviderManager, ProviderRequest, build_provider
from .registry import AgentRegistry
from .research import ResearchService
from .settings import AgentSettings

AGENT_SCHEDULE = "agents:cycle"
TASK_STATUSES = ("pending", "planned", "assigned", "running", "waiting", "completed", "failed", "cancelled",
                 "awaiting_approval")


def add_parsers(commands: argparse._SubParsersAction) -> None:
    agents = commands.add_parser("agents", help="agent organization").add_subparsers(dest="agents_command",
                                                                                      required=True)
    agents.add_parser("sync", help="load data/agents/catalog.json (new versions for changed definitions)")
    agents.add_parser("list", help="agents with version, status and performance")
    show = agents.add_parser("show")
    show.add_argument("agent_id")
    for name in ("enable", "disable"):
        agents.add_parser(name).add_argument("agent_id")
    activate = agents.add_parser("activate", help="switch to an existing version (rollback)")
    activate.add_argument("agent_id")
    activate.add_argument("version", type=int)
    run = agents.add_parser("run", help="execute ready tasks now (bounded by limits)")
    run.add_argument("--max-tasks", type=int)
    agents.add_parser("cycle", help="one full cycle: intake notifications, daily workflows, tasks")
    schedule = agents.add_parser("schedule", help="run agent cycles from the existing scheduler")
    schedule.add_argument("--minutes", type=int, default=30)
    agents.add_parser("pause", help="disable the agent schedule")
    agents.add_parser("resume", help="enable the agent schedule")
    history = agents.add_parser("history", help="execution history")
    history.add_argument("--agent")
    history.add_argument("--limit", type=int, default=30)

    tasks = commands.add_parser("tasks", help="agent tasks").add_subparsers(dest="tasks_command", required=True)
    listing = tasks.add_parser("list")
    listing.add_argument("--status", choices=TASK_STATUSES)
    listing.add_argument("--agent")
    listing.add_argument("--workflow")
    listing.add_argument("--limit", type=int, default=50)
    for name in ("show", "cancel", "retry", "approve"):
        tasks.add_parser(name).add_argument("task_id")

    workflows = commands.add_parser("workflows", help="agent workflows").add_subparsers(dest="workflows_command",
                                                                                         required=True)
    wlist = workflows.add_parser("list")
    wlist.add_argument("--status")
    wlist.add_argument("--type")
    wlist.add_argument("--limit", type=int, default=50)
    workflows.add_parser("show").add_argument("workflow_id")
    start = workflows.add_parser("start", help="start a workflow manually")
    start.add_argument("kind", choices=("event", "trend", "operations", "opportunity"))
    start.add_argument("subject", nargs="?", help="event id or opportunity id")

    provider = commands.add_parser("provider", help="AI provider").add_subparsers(dest="provider_command",
                                                                                   required=True)
    provider.add_parser("status")
    test = provider.add_parser("test", help="explicitly authorized manual provider call (may cost credits)")
    test.add_argument("--confirm", action="store_true", required=True)

    usage = commands.add_parser("usage", help="AI and agent resource usage")
    usage.add_argument("--days", type=int, default=30)

    limits = commands.add_parser("limits", help="resource limits").add_subparsers(dest="limits_command", required=True)
    limits.add_parser("list")
    set_limit = limits.add_parser("set")
    set_limit.add_argument("key")
    set_limit.add_argument("value")
    set_limit.add_argument("--if-unset", action="store_true",
                           help="only when the owner has not chosen a value yet (used by the installer)")

    editorial = commands.add_parser("editorial", help="editorial queue").add_subparsers(dest="editorial_command",
                                                                                         required=True)
    queue = editorial.add_parser("queue")
    queue.add_argument("--status", action="append")
    content = editorial.add_parser("show")
    content.add_argument("content_id")
    content.add_argument("--revision", type=int)
    opportunities = editorial.add_parser("opportunities")
    opportunities.add_argument("--status")
    opportunities.add_argument("--limit", type=int, default=50)
    provenance = editorial.add_parser("provenance", help="full chain: events, research, decisions, reviews, runs")
    provenance.add_argument("content_id")
    provenance.add_argument("--report", type=Path, help="write a markdown report here")

    research = commands.add_parser("research", help="research store").add_subparsers(dest="research_command",
                                                                                      required=True)
    research.add_parser("list").add_argument("--limit", type=int, default=50)
    research.add_parser("show").add_argument("research_id")


def _rows(conn: sqlite3.Connection, sql: str, *params: Any) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]


def _decode(row: dict) -> dict:
    for key in list(row):
        if key.endswith("_json") and isinstance(row[key], str):
            row[key[:-5]] = json.loads(row.pop(key))
    return row


def provenance_chain(conn: sqlite3.Connection, content_id: str) -> dict:
    store = ContentStore(conn)
    content = store.get(content_id)
    draft = content["draft"] or {}
    research = ResearchService(conn)
    opportunity = _rows(conn, "SELECT * FROM opportunities WHERE opportunity_id = ?", content["opportunity_id"])
    workflows = _rows(conn, "SELECT workflow_id, workflow_type, status, trigger, created_at FROM workflows WHERE "
                            "(subject_type = 'opportunity' AND subject_id = ?) OR (subject_type = 'event' AND subject_id "
                            f"IN ({', '.join('?' for _ in draft.get('event_ids', [])) or 'NULL'})) ORDER BY created_at",
                      content["opportunity_id"], *draft.get("event_ids", []))
    ids = [w["workflow_id"] for w in workflows]
    tasks = _rows(conn, "SELECT t.task_id, t.workflow_id, t.task_type, t.agent_id, t.agent_version, t.status, t.attempts, "
                        "r.run_id, r.execution_mode, r.provider, r.tool_calls, r.ai_calls, r.decision, r.started_at, "
                        "r.finished_at FROM agent_tasks t LEFT JOIN agent_runs r ON r.task_id = t.task_id AND "
                        "r.status = 'completed' WHERE t.workflow_id IN (" + (", ".join("?" for _ in ids) or "NULL")
                  + ") ORDER BY t.created_at", *ids)
    return {"content": {k: v for k, v in content.items() if k not in ("draft", "reviews")}, "draft": draft,
            "events": _rows(conn, "SELECT event_id, canonical_title, display_title, start_datetime, venue_name, "
                                  "official_event_url, primary_source_id FROM events WHERE event_id IN ("
                            + (", ".join("?" for _ in draft.get("event_ids", [])) or "NULL") + ")",
                            *draft.get("event_ids", [])),
            "research": [research.get(r) for r in draft.get("research_refs", [])],
            "opportunity": _decode(opportunity[0]) if opportunity else None, "reviews": content["reviews"],
            "images": _rows(conn, "SELECT url, source_page, rights_status, license, suitability, notes FROM "
                                  "image_candidates WHERE content_id = ?", content_id),
            "workflows": workflows, "tasks": tasks,
            "external_actions": conn.execute("SELECT COUNT(*) FROM external_actions").fetchone()[0]}


def render_provenance(chain: dict) -> str:
    draft, content = chain["draft"], chain["content"]
    lines = [f"# Provenance: {draft.get('headline', content['content_id'])}", "",
             f"Content `{content['content_id']}` ({content['content_type']}), status **{content['status']}**, "
             f"revision {content['current_revision']}, generation `{draft.get('generation')}`, author "
             f"`{draft.get('author_agent')}`. Approval is not publication; nothing was published "
             f"(external actions recorded: {chain['external_actions']}).", "", "## Draft", "",
             f"**{draft.get('headline')}**", "", draft.get("introduction", ""), "", draft.get("body", ""), "",
             "## Claims and sources", "", "| Claim | Facts | Sources |", "|---|---|---|"]
    for claim in draft.get("claims", []):
        lines.append(f"| {claim['text']} | {', '.join(f.split(':', 1)[1] for f in claim['facts'])} | "
                     f"{len(claim['sources'])} |")
    lines += ["", "## Events", ""]
    lines += [f"- {e['display_title'] or e['canonical_title']} - {e['start_datetime']} - {e['venue_name']} - "
              f"{e['official_event_url']} (source {e['primary_source_id']})" for e in chain["events"]]
    lines += ["", "## Research", ""]
    for item in chain["research"]:
        lines.append(f"### {item['subject']} ({item['findings'][0]['verification']}, confidence {item['confidence']})")
        lines.append("")
        lines += [f"- verified `{key}` = {fact['value']} ({fact.get('basis', '')})"
                  for key, fact in item["verified_facts"].items()]
        lines += [f"- unverified `{c['field']}`: {c['value']} ({c['reason']})" for c in item["unverified_claims"]]
        lines += [f"- source [{s['kind']}] {s['url'] or s['publisher']} observed {s['observed_at']}"
                  for s in item["sources"]]
        lines.append("")
    opportunity = chain["opportunity"]
    if opportunity:
        lines += ["## Editorial opportunity", "", f"{opportunity['recommendation']}, score {opportunity['score']}, "
                  f"status {opportunity['status']}", "", "| Dimension | Score | Weight | Reason |", "|---|---|---|---|"]
        lines += [f"| {name} | {d['score']} | {d.get('weight', '')} | {d['reason']} |"
                  for name, d in opportunity["dimensions"].items()]
        lines += ["", f"Reasoning: {opportunity['reasoning']}", ""]
    lines += ["## Reviews", ""]
    for review in chain["reviews"]:
        lines.append(f"- revision {review['revision']} **{review['kind']}** by `{review['reviewer_agent']}`: "
                     f"{review['verdict']}")
        if review["kind"] == "editorial":
            lines += [f"  - {c['check']}: {c['status']} ({c['detail']})" for c in review["findings"]]
        lines += [f"  - feedback {f['check']}: {f['fix']}" for f in review["feedback"] if isinstance(f, dict)
                  and f.get("fix")]
    lines += ["", "## SEO metadata", "", "```json", json.dumps(draft.get("seo", {}), ensure_ascii=False, indent=2),
              "```", "", "## GEO metadata", "", "```json", json.dumps(draft.get("geo", {}), ensure_ascii=False, indent=2),
              "```", "", "## Images", ""]
    lines += [f"- {i['url']} - rights {i['rights_status']} - {i['suitability']} {i['notes']}" for i in chain["images"]]
    lines += ["", "## Workflow trail", "", "| Workflow | Task | Agent@version | Status | Mode | Tools | AI | Decision |",
              "|---|---|---|---|---|---|---|---|"]
    types = {w["workflow_id"]: w["workflow_type"] for w in chain["workflows"]}
    for task in chain["tasks"]:
        lines.append(f"| {types[task['workflow_id']]} | {task['task_type']} | {task['agent_id']}@{task['agent_version']} "
                     f"| {task['status']} | {task['execution_mode']} | {task['tool_calls']} | {task['ai_calls']} | "
                     f"{(task['decision'] or '').replace('|', '/')[:120]} |")
    return "\n".join(lines) + "\n"


def ensure_agent_schedule(conn: sqlite3.Connection, minutes: int = 30) -> bool:
    return Scheduler(conn).ensure(AGENT_SCHEDULE, AGENT_CYCLE_JOB, {}, timedelta(minutes=minutes))


def run(args: argparse.Namespace, conn: sqlite3.Connection) -> Any:
    command = args.command
    if command == "agents":
        registry = AgentRegistry(conn)
        sub = args.agents_command
        if sub == "sync":
            return registry.sync()
        if sub == "list":
            return registry.list()
        if sub == "show":
            definition = registry.get(args.agent_id)
            return {**definition.content(), "version": definition.version, "enabled": definition.enabled,
                    "instructions_hash": definition.instructions_hash, "versions": registry.versions(args.agent_id),
                    "performance": registry.performance(args.agent_id)}
        if sub in ("enable", "disable"):
            registry.set_enabled(args.agent_id, sub == "enable", actor="cli")
            return {"agent_id": args.agent_id, "enabled": sub == "enable"}
        if sub == "activate":
            registry.activate(args.agent_id, args.version, actor="cli")
            return registry.get(args.agent_id).version
        if sub == "run":
            return Orchestrator(conn).run(max_tasks=args.max_tasks)
        if sub == "cycle":
            return Orchestrator(conn).cycle()
        if sub == "schedule":
            return {"created": ensure_agent_schedule(conn, args.minutes), "schedule_id": AGENT_SCHEDULE}
        if sub in ("pause", "resume"):
            Scheduler(conn).set_enabled(AGENT_SCHEDULE, sub == "resume")
            return {"schedule_id": AGENT_SCHEDULE, "enabled": sub == "resume"}
        sql = "SELECT * FROM agent_runs"
        params: list = []
        if args.agent:
            sql += " WHERE agent_id = ?"
            params.append(args.agent)
        return [_decode(r) for r in _rows(conn, sql + " ORDER BY started_at DESC LIMIT ?", *params, args.limit)]
    if command == "tasks":
        orchestrator = Orchestrator(conn)
        sub = args.tasks_command
        if sub == "list":
            sql, params = ("SELECT task_id, workflow_id, task_type, agent_id, status, priority, attempts, max_attempts, "
                           "wait_reason, error, created_at, started_at, completed_at FROM agent_tasks WHERE 1 = 1"), []
            for column, value in (("status", args.status), ("agent_id", args.agent), ("workflow_id", args.workflow)):
                if value:
                    sql += f" AND {column} = ?"
                    params.append(value)
            return _rows(conn, sql + " ORDER BY updated_at DESC LIMIT ?", *params, args.limit)
        if sub == "show":
            task = _rows(conn, "SELECT * FROM agent_tasks WHERE task_id = ?", args.task_id)
            if not task:
                raise ValueError(f"unknown task {args.task_id}")
            data = _decode(task[0])
            data["depends_on"] = _rows(conn, "SELECT t.task_id, t.task_type, t.status FROM task_dependencies d JOIN "
                                             "agent_tasks t ON t.task_id = d.depends_on WHERE d.task_id = ?", args.task_id)
            data["runs"] = [_decode(r) for r in _rows(conn, "SELECT * FROM agent_runs WHERE task_id = ? ORDER BY "
                                                            "started_at", args.task_id)]
            data["tool_calls"] = _rows(conn, "SELECT c.tool, c.status, c.result_summary, c.error, c.duration_ms FROM "
                                             "tool_calls c JOIN agent_runs r ON r.run_id = c.run_id WHERE r.task_id = ? "
                                             "ORDER BY c.call_id", args.task_id)
            return data
        getattr(orchestrator, f"{sub}_task")(args.task_id, actor="cli")
        return _rows(conn, "SELECT task_id, status, error, wait_reason FROM agent_tasks WHERE task_id = ?",
                     args.task_id)[0]
    if command == "workflows":
        sub = args.workflows_command
        if sub == "list":
            sql, params = "SELECT * FROM workflows WHERE 1 = 1", []
            if args.status:
                sql += " AND status = ?"
                params.append(args.status)
            if args.type:
                sql += " AND workflow_type = ?"
                params.append(args.type)
            return [_decode(r) for r in _rows(conn, sql + " ORDER BY updated_at DESC LIMIT ?", *params, args.limit)]
        if sub == "show":
            rows = _rows(conn, "SELECT * FROM workflows WHERE workflow_id = ?", args.workflow_id)
            if not rows:
                raise ValueError(f"unknown workflow {args.workflow_id}")
            data = _decode(rows[0])
            data["tasks"] = _rows(conn, "SELECT task_id, task_type, agent_id, status, attempts, wait_reason, error, "
                                        "started_at, completed_at FROM agent_tasks WHERE workflow_id = ? ORDER BY "
                                        "created_at", args.workflow_id)
            return data
        orchestrator = Orchestrator(conn)
        now = utc_now()
        if args.kind == "event":
            event = conn.execute("SELECT content_hash FROM events WHERE event_id = ?", (args.subject,)).fetchone()
            if event is None:
                raise ValueError(f"unknown event {args.subject}")
            workflow_id, created = orchestrator.start_workflow("event_intake", "event", args.subject,
                                                               subject_hash=event["content_hash"], trigger="cli")
        elif args.kind == "opportunity":
            workflow_id, created = orchestrator.start_workflow("content_production", "opportunity", args.subject,
                                                               subject_hash="1", trigger="cli")
        else:
            workflow_type = "trend_scan" if args.kind == "trend" else "operations_review"
            workflow_id, created = orchestrator.start_workflow(
                workflow_type, "sites" if args.kind == "trend" else "platform",
                "all" if args.kind == "trend" else "operations", subject_hash=f"manual:{now.isoformat()}",
                trigger="cli")
        return {"workflow_id": workflow_id, "created": created}
    if command == "provider":
        manager = ProviderManager(conn, build_provider())
        if args.provider_command == "status":
            return {**manager.health(), "deterministic_mode": manager.deterministic,
                    "configured": os.environ.get("EVENT_UNIVERSE_AI_PROVIDER", "none")}
        request = ProviderRequest("manual-test", 0, "Reply with the requested JSON only.", "Provider connectivity test",
                                  {"ping": "EVENT_UNIVERSE_PROVIDER_OK"}, {"type": "object", "required": ["pong"],
                                                                           "properties": {"pong": {"type": "string"}}})
        response, reused = manager.call(request, task_id=f"manual:{uuid.uuid4()}", record_task=False)
        return {"output": response.output, "model": response.model, "usage_units": response.usage_units,
                "reused": reused}
    if command == "usage":
        manager = ProviderManager(conn, build_provider())
        since = utc_now() - timedelta(days=args.days)
        return {"providers": manager.usage(since),
                "agents": _rows(conn, "SELECT agent_id, COUNT(*) AS runs, SUM(status = 'completed') AS completed, "
                                      "SUM(status = 'failed') AS failed, SUM(status = 'waiting') AS waiting, "
                                      "SUM(ai_calls) AS ai_calls, SUM(tool_calls) AS tool_calls, "
                                      "SUM(estimated_cost) AS estimated_cost, ROUND(SUM((julianday(finished_at) - "
                                      "julianday(started_at)) * 86400), 1) AS seconds FROM agent_runs "
                                      "WHERE started_at >= ? GROUP BY agent_id", since.isoformat(timespec="seconds")),
                "workflows": _rows(conn, "SELECT workflow_type, status, COUNT(*) AS n, SUM(ai_calls) AS ai_calls, "
                                         "SUM(estimated_cost) AS estimated_cost FROM workflows GROUP BY "
                                         "workflow_type, status"),
                "limits": AgentSettings(conn).all()}
    if command == "limits":
        settings = AgentSettings(conn)
        if args.limits_command == "set":
            stored = conn.execute("SELECT 1 FROM agent_settings WHERE key = ?", (args.key,)).fetchone()
            if not (args.if_unset and stored):
                settings.set(args.key, json.loads(args.value), actor="cli")
        return settings.all()
    if command == "editorial":
        store = ContentStore(conn)
        if args.editorial_command == "queue":
            return store.queue(args.status)
        if args.editorial_command == "show":
            data = store.get(args.content_id, args.revision)
            data["images"] = _rows(conn, "SELECT url, rights_status, license, license_evidence, suitability, notes "
                                         "FROM image_candidates WHERE content_id = ?", args.content_id)
            return data
        if args.editorial_command == "provenance":
            chain = provenance_chain(conn, args.content_id)
            if args.report:
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(render_provenance(chain), encoding="utf-8")
                return {"report": str(args.report), "status": chain["content"]["status"]}
            return chain
        sql, params = "SELECT * FROM opportunities", []
        if args.status:
            sql += " WHERE status = ?"
            params.append(args.status)
        return [_decode(r) for r in _rows(conn, sql + " ORDER BY score DESC LIMIT ?", *params, args.limit)]
    if command == "research":
        service = ResearchService(conn)
        if args.research_command == "list":
            return service.list(args.limit)
        return service.get(args.research_id)
    return NotImplemented
