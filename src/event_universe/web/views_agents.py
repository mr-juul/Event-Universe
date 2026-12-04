"""Agent operations: agents, tasks, workflows, research and agent activity."""
from __future__ import annotations

import json

from . import ui
from .base import act, actor, can, cc, filters, found, render
from .http import Request, Response
from .ui import h

TASK_STATUSES = ("pending", "planned", "assigned", "running", "waiting", "awaiting_approval", "completed", "failed",
                 "cancelled")


def _agent_options(req: Request) -> list[tuple[str, str]]:
    return [(a["agent_id"], a["name"]) for a in cc(req).agents()]


# -- agents ------------------------------------------------------------------------------------------------------

def agents(req: Request) -> Response:
    s = cc(req)
    rows = s.agents()
    admin = can(req, "admin")
    paused = s.agents_paused()
    actions = ""
    if admin:
        actions = (ui.action_button(req, "/agents/resume", "Resume agent work", kind="good", icon_name="play", small=False)
                   if paused else
                   ui.action_button(req, "/agents/pause", "Pause queued agent work", icon_name="pause", small=False,
                                    confirm="Pause the agent cycle? Queued tasks stay queued until you resume."))
    table = ui.table(["Agent", "Status", "Version", "Mode", "Current task", ("Runs", "right"), ("Success", "right"),
                      ("Avg. time", "right"), "Last run"], (
        [ui.title_cell(f"/agents/{a['agent_id']}", a["name"], h(a["role"])),
         ui.badge("enabled" if a["enabled"] else "disabled", "ok" if a["enabled"] else "bad"),
         f'v{a["version"]} <span class="muted small">of {a["versions"]}</span>',
         ui.tag(a["execution"]),
         (ui.link(f"/tasks/{a['current_task']['task_id']}", a["current_task"]["task_type"]) if a["current_task"]
          else '<span class="muted">idle</span>'),
         ui.num(a["runs"]), f'{a["success_rate"]}%' if a["success_rate"] is not None else "—",
         f'{a["avg_seconds"]:.2f} s' if a["avg_seconds"] is not None else "—", ui.ago(a["last_run"], s.clock())]
        for a in rows))
    notice = ('<div class="notice warn">' + ui.icon("pause") + "<span>Agent work is paused. The scheduler will not run "
              "agent cycles until it is resumed.</span></div>") if paused else ""
    body = (ui.page_head("Agents", eyebrow="AGENT OPERATIONS",
                         text="Every agent runs deterministically in Shadow Mode with an explicit tool allowlist. "
                              "No AI provider is active; nothing is published.", actions=actions)
            + notice + ui.card("", table, flush=True))
    return render(req, "Agents", body, (("Agents", ""),))


def agent_detail(req: Request) -> Response:
    s = cc(req)
    agent_id = req.params["agent_id"]
    d = found(s.agent_detail, agent_id)
    a = d["definition"]
    admin = can(req, "admin")
    p = d["performance"]
    actions = ""
    if admin:
        actions = (ui.action_button(req, f"/agents/{agent_id}/disable", "Disable", kind="danger", icon_name="pause",
                                    small=False, confirm="Disable this agent? Its tasks wait until it is enabled.")
                   if a.enabled else ui.action_button(req, f"/agents/{agent_id}/enable", "Enable", kind="good",
                                                       icon_name="play", small=False))
    metrics = "".join([
        ui.metric("Runs", p["runs"], "activity"), ui.metric("Completed", p["completed"], "check"),
        ui.metric("Failed / denied", p["failed"] + p["denied"], "alert", cls="alert" if p["failed"] + p["denied"] else ""),
        ui.metric("Tool calls", p["tool_calls"], "tasks"), ui.metric("AI calls", p["ai_calls"], "spark",
                                                                      hint=f'estimated cost {p["estimated_cost"]:.2f}'),
    ])
    info = ui.kv([
        ("Status", ui.badge("enabled" if a.enabled else "disabled", "ok" if a.enabled else "bad")),
        ("Role", h(a.role)), ("Execution", ui.tag(a.execution)), ("Active version", f"v{a.version}"),
        ("Description", h(a.description)),
        ("Responsibilities", "<ul>" + "".join(f"<li>{h(r)}</li>" for r in a.responsibilities) + "</ul>"),
        ("Tools", " ".join(ui.tag(t) for t in a.tools) or "—"),
        ("Permissions", " ".join(ui.tag(x) for x in a.permissions) or "—"),
        ("Limits", " ".join(ui.tag(f"{k}: {v}") for k, v in a.limits.items())),
        ("Provider", h(json.dumps(a.provider))),
        ("Average duration", f'{p["avg_seconds"]:.2f} s' if p["avg_seconds"] is not None else "—"),
        ("Last run", ui.fmt_time(p["last_run"])),
    ])
    instructions = f'<pre>{h(a.instructions)}</pre>'
    if admin:
        instructions = ui.post_form(
            req, f"/agents/{agent_id}/instructions",
            f'<div class="field"><label for="f-instr">Instructions</label><textarea id="f-instr" class="code" '
            f'name="instructions" minlength="40" maxlength="8000" required>{h(a.instructions)}</textarea>'
            '<div class="help">Saving creates a new version and activates it. Tools, permissions and limits cannot be '
            "changed here; previous versions stay available for rollback.</div></div>"
            + ui.button("Save as new version", kind="primary", icon_name="edit"), cls="",
            confirm="Save these instructions as a new active version?")
    versions = ui.table(["Version", "Created", "By", ""], (
        [f'<a href="/agents/{h(agent_id)}/versions/{v["version"]}">v{v["version"]}</a>'
         + (' <span class="badge ok">active</span>' if v["version"] == a.version else ""),
         ui.fmt_time(v["created_at"]), h(v["created_by"]),
         (ui.action_button(req, f"/agents/{agent_id}/activate", "Activate", fields={"version": str(v["version"])},
                           confirm=f"Switch {agent_id} to version {v['version']}?")
          if admin and v["version"] != a.version else "")]
        for v in reversed(d["versions"])))
    runs = ui.table(["Started", "Task", "Status", "Mode", ("Tools", "right"), "Decision / error"], (
        [ui.fmt_time(r["started_at"]), ui.link(f"/tasks/{r['task_id']}", r["task_type"]), ui.badge(r["status"]),
         h(r["execution_mode"]), ui.num(r["tool_calls"]),
         f'<span class="small">{h((r["error"] or r["decision"] or "")[:160])}</span>'] for r in d["runs"]),
        empty_text="No runs yet")
    outputs = "".join(f'<details class="disclosure"><summary>{h(o["task_type"])} · {ui.fmt_time(o["completed_at"])}'
                      f'</summary><pre>{h(o["output"])}</pre></details>' for o in d["outputs"])
    current = "".join(f'<li>{ui.badge(t["status"])} {ui.link("/tasks/" + t["task_id"], t["task_type"])}</li>'
                      for t in d["current"])
    body = (ui.page_head(a.name, eyebrow="AGENT", text=h(a.description), actions=actions)
            + f'<div class="grid metrics">{metrics}</div>'
            + '<div class="split section-gap"><div class="stack">'
            + ui.card("Instructions", instructions, sub=f"active version v{a.version}")
            + ui.card("Recent runs", runs, flush=True)
            + ui.card("Recent outputs", outputs or ui.empty("No completed tasks yet"))
            + '</div><div class="stack">'
            + ui.card("Definition", info)
            + ui.card("Open tasks", f'<ul class="list">{current}</ul>' if current else ui.empty("No open tasks"))
            + ui.card("Versions", versions, flush=True)
            + "</div></div>")
    return render(req, a.name, body, (("Agents", "/agents"), (a.name, "")))


def agent_version(req: Request) -> Response:
    s = cc(req)
    agent_id = req.params["agent_id"]
    try:
        version = int(req.params["version"])
    except ValueError:
        version = 0
    a = found(s.agent_version, agent_id, version)
    body = (ui.page_head(f"{a.name} · v{a.version}", eyebrow="AGENT VERSION",
                         actions=f'<a class="btn" href="/agents/{h(agent_id)}">Back to agent</a>')
            + ui.card("Definition", f'<pre>{h(json.dumps(a.content(), indent=2, ensure_ascii=False))}</pre>'))
    return render(req, f"{a.name} v{a.version}", body,
                  (("Agents", "/agents"), (a.name, f"/agents/{agent_id}"), (f"v{a.version}", "")))


def agent_post(req: Request) -> Response:
    s, agent_id, action = cc(req), req.params["agent_id"], req.params["action"]
    data = {"version": req.field("version"), "instructions": req.field("instructions", limit=9000)}
    return act(f"/agents/{agent_id}", lambda: s.agent_action(agent_id, action, data, actor=actor(req)))


def agents_pause(req: Request) -> Response:
    paused = req.path.endswith("/pause")
    return act(req.field("back") or "/agents", lambda: cc(req).set_agents_paused(paused, actor=actor(req)))


# -- tasks -------------------------------------------------------------------------------------------------------

def tasks(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "status", "agent", "type", "workflow", "q")
    page = req.int_arg("page", 1)
    rows, total = s.tasks(f, page)
    types = [r["task_type"] for r in s.q("SELECT DISTINCT task_type FROM agent_tasks ORDER BY 1")]
    counts = {r["status"]: r["n"] for r in s.q("SELECT status, COUNT(*) AS n FROM agent_tasks GROUP BY 1")}
    tab_items = [("All", "/tasks", not f.get("status"))] + [
        (f"{ui.label(st).capitalize()} · {counts[st]}", f"/tasks?status={st}", f.get("status") == st)
        for st in TASK_STATUSES if counts.get(st)]
    bar = ui.filter_bar(req, ui.field("q", "Task id", f.get("q", ""), kind="search", placeholder="starts with")
                        + ui.select("agent", "Agent", _agent_options(req), f.get("agent", ""))
                        + ui.select("type", "Type", [(t, t) for t in types], f.get("type", ""))
                        + (f'<input type="hidden" name="status" value="{h(f["status"])}">' if f.get("status") else ""))
    table = ui.table(["Task", "Agent", "Status", ("Attempts", "right"), "Created", ("Duration", "right"), "Note"], (
        [ui.title_cell(f"/tasks/{t['task_id']}", t["task_type"], f'<code>{h(t["task_id"][:8])}</code>'),
         ui.link(f"/agents/{t['agent_id']}", t["agent_id"]), ui.badge(t["status"]),
         f'{t["attempts"]}/{t["max_attempts"]}', ui.fmt_time(t["created_at"]),
         f'{t["seconds"]:.2f} s' if t["seconds"] is not None else "—",
         f'<span class="small">{h((t["error"] or t["wait_reason"] or "")[:120])}</span>'] for t in rows),
        empty_text="No tasks match")
    body = (ui.page_head("Tasks", eyebrow="AGENT OPERATIONS", text=f"{ui.num(total)} tasks. Every task belongs to a "
                         "workflow; dependencies decide the order.")
            + ui.tabs(tab_items) + f'<section class="card">{bar}{table}{ui.pager(req, total, page, 25)}</section>')
    return render(req, "Tasks", body, (("Tasks", ""),))


def task_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.task_detail, req.params["task_id"])
    t = d["task"]
    tid = t["task_id"]
    admin = can(req, "admin")
    actions = ""
    if admin:
        if t["status"] in ("pending", "planned", "waiting", "awaiting_approval", "assigned"):
            actions += ui.action_button(req, f"/tasks/{tid}/cancel", "Cancel task", kind="danger", icon_name="x",
                                        small=False, confirm="Cancel this task? Dependent tasks will not run.")
        if t["status"] == "failed":
            actions += ui.action_button(req, f"/tasks/{tid}/retry", "Retry", kind="primary", icon_name="refresh",
                                        small=False)
        if t["status"] == "awaiting_approval":
            actions += ui.action_button(req, f"/tasks/{tid}/approve", "Approve", kind="good", icon_name="check",
                                        small=False, confirm="Approve this task to run?")
    info = ui.kv([
        ("Status", ui.badge(t["status"])), ("Agent", ui.link(f"/agents/{t['agent_id']}", t["agent_id"])
                                            + (f' <span class="muted">v{t["agent_version"]}</span>' if t["agent_version"] else "")),
        ("Workflow", ui.link(f"/workflows/{t['workflow_id']}", d["workflow"]["workflow_type"]) if d["workflow"] else "—"),
        ("Description", h(t["description"])), ("Priority", h(t["priority"])),
        ("Attempts", f'{t["attempts"]} of {t["max_attempts"]}'),
        ("Created", ui.fmt_time(t["created_at"], seconds=True)), ("Started", ui.fmt_time(t["started_at"], seconds=True)),
        ("Completed", ui.fmt_time(t["completed_at"], seconds=True)), ("Run after", ui.fmt_time(t["run_after"])),
        ("Wait reason", h(t["wait_reason"] or "—")), ("Error", h(t["error"] or "—")),
        ("Task id", f'<code>{h(tid)}</code>'),
    ])

    def task_list(items: list[dict]) -> str:
        return "".join(f'<li>{ui.badge(x["status"])} {ui.link("/tasks/" + x["task_id"], x["task_type"])} '
                       f'<span class="muted small">{h(x["agent_id"])}</span></li>' for x in items)

    runs = ui.table(["Started", "Status", "Mode", ("Tools", "right"), ("AI", "right"), "Decision / error"], (
        [ui.fmt_time(r["started_at"], seconds=True), ui.badge(r["status"]), h(r["execution_mode"]),
         ui.num(r["tool_calls"]), ui.num(r["ai_calls"]),
         f'<span class="small">{h((r["error"] or r["decision"] or "")[:300])}</span>'] for r in d["runs"]),
        empty_text="Not run yet")
    calls = ui.table(["Tool", "Status", ("ms", "right"), "Arguments", "Result"], (
        [f'<code>{h(c["tool"])}</code>', ui.badge(c["status"]), ui.num(c["duration_ms"]),
         f'<span class="mono small">{h(c["arguments_json"][:200])}</span>',
         f'<span class="small">{h((c["error"] or c["result_summary"] or "")[:200])}</span>'] for c in d["tool_calls"]),
        empty_text="No tool calls")
    deps = task_list(d["depends_on"])
    dependents = task_list(d["dependents"])
    body = (ui.page_head(t["task_type"], eyebrow="TASK", text=h(t["description"]), actions=actions)
            + '<div class="split"><div class="stack">'
            + ui.card("Runs", runs, flush=True)
            + ui.card("Tool calls", calls, flush=True, sub="secrets are redacted")
            + ui.card("Input", f'<pre>{h(t["input_json"])}</pre>')
            + ui.card("Output", f'<pre>{h(t["output_json"])}</pre>' if t["output_json"] else ui.empty("No output yet"))
            + '</div><div class="stack">'
            + ui.card("Task", info)
            + ui.card("Depends on", f'<ul class="list">{deps}</ul>' if deps else ui.empty("No dependencies"))
            + ui.card("Needed by", f'<ul class="list">{dependents}</ul>' if dependents else ui.empty("Nothing waits on it"))
            + "</div></div>")
    return render(req, t["task_type"], body, (("Tasks", "/tasks"), (t["task_type"], "")))


def task_post(req: Request) -> Response:
    s, tid, action = cc(req), req.params["task_id"], req.params["action"]
    return act(f"/tasks/{tid}", lambda: s.task_action(tid, action, actor=actor(req)))


# -- workflows ---------------------------------------------------------------------------------------------------

def workflows(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "status", "type")
    page = req.int_arg("page", 1)
    rows, total = s.workflows(f, page)
    types = [r["workflow_type"] for r in s.q("SELECT DISTINCT workflow_type FROM workflows ORDER BY 1")]
    bar = ui.filter_bar(req, ui.select("type", "Workflow", [(t, t) for t in types], f.get("type", ""))
                        + ui.select("status", "Status", [(x, x) for x in ("running", "waiting", "completed", "failed",
                                                                          "cancelled")], f.get("status", "")))
    table = ui.table(["Workflow", "Subject", "Status", "Progress", "Trigger", "Updated"], (
        [ui.title_cell(f"/workflows/{w['workflow_id']}", w["workflow_type"], f'<code>{h(w["workflow_id"][:8])}</code>'),
         f'{h(w["subject_type"])} <code class="small">{h(w["subject_id"][:8])}</code>', ui.badge(w["status"]),
         f'{ui.progress(w["done"], w["tasks"])}<span class="small muted">{w["done"]}/{w["tasks"]} tasks</span>',
         f'<span class="small">{h(w["trigger"])}</span>', ui.fmt_time(w["updated_at"])] for w in rows),
        empty_text="No workflows")
    body = (ui.page_head("Workflows", eyebrow="AGENT OPERATIONS",
                         text="Each workflow is a dependency graph of agent tasks for one subject.")
            + f'<section class="card">{bar}{table}{ui.pager(req, total, page, 25)}</section>')
    return render(req, "Workflows", body, (("Workflows", ""),))


def workflow_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.workflow_detail, req.params["workflow_id"])
    w = d["workflow"]
    graph = ""
    for i, layer in enumerate(d["layers"]):
        nodes = "".join(f'<a class="node {h(t["status"])}" href="/tasks/{h(t["task_id"])}"><div class="t">{h(t["task_type"])}'
                        f'</div><div class="a">{h(t["agent_id"])}</div><div>{ui.badge(t["status"])}</div></a>'
                        for t in layer)
        graph += f'<div class="layer" aria-label="step {i + 1}">{nodes}</div>'
    tasks_t = ui.table(["Task", "Agent", "Status", "Depends on", "Completed"], (
        [ui.link(f"/tasks/{t['task_id']}", t["task_type"]), h(t["agent_id"]), ui.badge(t["status"]),
         f'<span class="small">{len(t["depends_on"])}</span>', ui.fmt_time(t["completed_at"])] for t in d["tasks"]))
    info = ui.kv([("Status", ui.badge(w["status"])), ("Type", h(w["workflow_type"])),
                  ("Subject", ui.link(d["subject"]["href"], d["subject"]["label"]) if d["subject"] else
                   f'{h(w["subject_type"])} <code>{h(w["subject_id"])}</code>'),
                  ("Trigger", h(w["trigger"])), ("Priority", h(w["priority"])),
                  ("AI calls", f'{w["ai_calls"]} · estimated cost {w["estimated_cost"]:.2f}'),
                  ("Created", ui.fmt_time(w["created_at"])), ("Completed", ui.fmt_time(w["completed_at"]))])
    summary = f'<pre>{h(json.dumps(w["summary"], indent=2, ensure_ascii=False))}</pre>' if w["summary"] else \
        ui.empty("No summary")
    body = (ui.page_head(w["workflow_type"], eyebrow="WORKFLOW",
                         text=h(d["subject"]["label"]) if d["subject"] else "")
            + ui.card("Task graph", f'<div class="flow">{graph}</div>' if graph else ui.empty("No tasks"),
                      sub="left to right in dependency order; click a task for its runs and tool calls")
            + '<div class="grid cols-2 section-gap">' + ui.card("Workflow", info) + ui.card("Summary", summary) + "</div>"
            + '<div class="section-gap">' + ui.card("Tasks", tasks_t, flush=True) + "</div>")
    return render(req, w["workflow_type"], body, (("Workflows", "/workflows"), (w["workflow_type"], "")))


# -- research ----------------------------------------------------------------------------------------------------

def research(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "q", "verification", "status")
    page = req.int_arg("page", 1)
    rows, total = s.research_list(f, page)
    summary = {r["v"]: r["n"] for r in s.q(
        "SELECT json_extract(findings_json, '$[0].verification') AS v, COUNT(*) AS n FROM research WHERE status = "
        "'current' GROUP BY 1")}
    metrics = "".join(ui.metric(ui.label(k).capitalize(), summary.get(k, 0), icon_name,
                                href=f"/research?verification={k}&status=current")
                      for k, icon_name in (("verified", "quality"), ("partially_verified", "research"),
                                           ("unverified", "alert"), ("conflict", "x")))
    bar = ui.filter_bar(req, ui.field("q", "Subject", f.get("q", ""), kind="search").replace(
        'class="field"', 'class="field grow"', 1)
        + ui.select("verification", "Verification", [(k, ui.label(k)) for k in ("verified", "partially_verified",
                                                                               "unverified", "conflict")],
                    f.get("verification", ""))
        + ui.select("status", "Status", [(k, k) for k in ("current", "superseded", "expired")], f.get("status", "")))
    table = ui.table(["Subject", "Verification", ("Confidence", "right"), ("Facts", "right"), ("Claims", "right"),
                      ("Sources", "right"), "Status", "Researched"], (
        [ui.title_cell(f"/research/{r['research_id']}", r["subject"], h(r["agent_id"])),
         ui.badge(r["verification"]), f'{r["confidence"]:.2f}', ui.num(r["facts"]), ui.num(r["claims"]),
         ui.num(r["sources"]), ui.badge(r["status"]), ui.fmt_time(r["created_at"])] for r in rows),
        empty_text="No research matches")
    body = (ui.page_head("Research", eyebrow="AGENT OPERATIONS",
                         text="Verified facts always cite an official source. Everything else stays an unverified claim.")
            + f'<div class="grid metrics">{metrics}</div>'
            + f'<section class="card section-gap">{bar}{table}{ui.pager(req, total, page, 25)}</section>')
    return render(req, "Research", body, (("Research", ""),))


def research_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.research_detail, req.params["research_id"])
    r = d["research"]
    first = (r["findings"] or [{}])[0]
    facts = ui.table(["Fact", "Value", "Basis", "Sources"], (
        [h(k.split(":")[-1]), f'<strong>{h(v.get("value"))}</strong>', f'<span class="small">{h(v.get("basis", ""))}</span>',
         " ".join(ui.tag(x.split(":")[-1]) for x in v.get("sources", []))] for k, v in r["verified_facts"].items()),
        empty_text="No verified facts")
    claims = ui.table(["Field", "Value", "Why unverified"], (
        [h(c.get("field")), h(c.get("value")), f'<span class="small">{h(c.get("reason", ""))}</span>']
        for c in r["unverified_claims"]), empty_text="No open claims")
    sources = ui.table(["Ref", "Kind", "Source", "Observed"], (
        [ui.tag(x["source_ref"].split(":")[-1]), ui.badge(x["kind"], "ok" if x["kind"] == "official" else "warn"),
         ui.ext_link(x["url"], x["title"] or x["url"]) + (f'<div class="small muted">{h(x["excerpt"][:220])}</div>'
                                                          if x["excerpt"] else ""), ui.fmt_time(x["observed_at"])]
        for x in r["sources"]), empty_text="No sources")
    other = [f for f in r["findings"][1:] if f.get("kind") != "page_media"]
    findings = "".join(f'<pre>{h(json.dumps(f, indent=2, ensure_ascii=False))}</pre>' for f in other)
    info = ui.kv([("Verification", ui.badge(first.get("verification"))), ("Confidence", f'{r["confidence"]:.2f}'),
                  ("Status", ui.badge(r["status"])),
                  ("Agent", ui.link(f"/agents/{r['agent_id']}", r["agent_id"]) if ":" not in r["agent_id"]
                   else h(r["agent_id"])),
                  ("Task", ui.link(f"/tasks/{r['task_id']}", r["task_id"][:8]) if r["task_id"] else "—"),
                  ("Page check", f'<span class="small">{h(first.get("page", ""))}</span>'),
                  ("Researched", ui.fmt_time(r["created_at"])), ("Review after", ui.fmt_time(r["review_after"]))])
    events_l = "".join(f'<li>{ui.link("/events/" + e["event_id"], e["title"])} <span class="muted small">'
                       f'{ui.fmt_date(e["start_date"])}</span></li>' for e in d["events"])
    history = "".join(f'<li>{ui.badge(x["verification"])} {ui.badge(x["status"])} '
                      f'<a href="/research/{h(x["research_id"])}">{ui.fmt_time(x["created_at"])}</a></li>'
                      for x in d["history"])
    questions = "".join(f"<li>{h(q)}</li>" for q in r["questions"])
    body = (ui.page_head(r["subject"], eyebrow="RESEARCH", text=ui.badge(first.get("verification")))
            + '<div class="split"><div class="stack">'
            + ui.card("Verified facts", facts, flush=True)
            + ui.card("Unverified claims", claims, flush=True)
            + ui.card("Sources", sources, flush=True)
            + (ui.card("Other findings", findings) if findings else "")
            + '</div><div class="stack">' + ui.card("Summary", info)
            + ui.card("Questions", f'<ul>{questions}</ul>' if questions else ui.empty("None"))
            + ui.card("Events", f'<ul class="list">{events_l}</ul>' if events_l else ui.empty("None"))
            + ui.card("Research history", f'<ul class="list">{history}</ul>')
            + "</div></div>")
    return render(req, r["subject"], body, (("Research", "/research"), (r["subject"][:60], "")))


# -- agent activity ----------------------------------------------------------------------------------------------

def activity(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "agent", "status")
    page = req.int_arg("page", 1)
    rows, total = s.agent_activity(f, page)
    bar = ui.filter_bar(req, ui.select("agent", "Agent", _agent_options(req), f.get("agent", ""))
                        + ui.select("status", "Status", [(x, x) for x in ("completed", "failed", "waiting", "denied",
                                                                          "running")], f.get("status", "")))
    table = ui.table(["Started", "Agent", "Task", "Status", "Mode", ("Tools", "right"), ("AI", "right"), "Decision / error"], (
        [ui.fmt_time(r["started_at"], seconds=True), ui.link(f"/agents/{r['agent_id']}", r["agent_id"]),
         ui.link(f"/tasks/{r['task_id']}", r["task_type"]), ui.badge(r["status"]), h(r["execution_mode"]),
         ui.num(r["tool_calls"]), ui.num(r["ai_calls"]),
         f'<span class="small">{h((r["error"] or r["decision"] or "")[:200])}</span>'] for r in rows),
        empty_text="No agent runs")
    body = (ui.page_head("Agent activity", eyebrow="AGENT OPERATIONS", text=f"{ui.num(total)} agent runs, newest first.")
            + f'<section class="card">{bar}{table}{ui.pager(req, total, page, 40)}</section>')
    return render(req, "Agent activity", body, (("Agent activity", ""),))
