"""Operations and platform pages: scheduler, health, logs, backups, sites and settings."""
from __future__ import annotations

import json
import os

from .. import update as update_module
from . import ui
from .base import act, actor, can, cc, filters, render
from .http import Request, Response
from .ui import h

SETTING_GROUPS = (
    ("Orchestrator", ("max_tasks_per_batch", "max_task_attempts", "max_concurrent_tasks", "max_new_workflows_per_cycle",
                      "task_lease_seconds", "retry_backoff_seconds")),
    ("AI usage and cost", ("max_ai_calls_per_workflow", "max_estimated_cost_per_workflow", "max_ai_calls_per_day",
                           "max_estimated_cost_per_day", "estimated_cost_per_ai_call", "provider_wait_seconds")),
    ("Research", ("research_ttl_days", "research_ttl_days_stable")),
    ("Editorial", ("max_revisions", "individual_article_threshold", "standout_threshold",
                   "max_selected_opportunities_per_week", "upcoming_window_days", "trend_window_days")),
)


# -- scheduler ---------------------------------------------------------------------------------------------------

def scheduler(req: Request) -> Response:
    s = cc(req)
    d = s.scheduler_view()
    w = d["watchdog"]
    admin = can(req, "admin")
    now = s.clock()
    actions = ""
    if admin:
        actions = (ui.action_button(req, "/scheduler/resume", "Resume scheduler", kind="good", icon_name="play",
                                    small=False) if w["paused"] else
                   ui.action_button(req, "/scheduler/pause", "Pause scheduler", icon_name="pause", small=False,
                                    confirm="Pause all scheduled work (scrapers, agents, notifications)?"))
        actions += ui.action_button(req, "/scheduler/diagnose", "Run diagnostics", icon_name="health", small=False)
        if s.task_run is not None:
            actions += ui.action_button(req, "/scheduler/trigger", "Run scheduler now", kind="primary",
                                        icon_name="refresh", small=False,
                                        confirm="Start the Windows scheduled task now?")
    state = ui.kv([
        ("State", ui.badge("paused" if w["paused"] else "healthy" if w["healthy"] else "attention",
                           "warn" if w["paused"] else "ok" if w["healthy"] else "bad")),
        ("Heartbeat", ui.ago(w["heartbeat_at"], now)),
        ("Overdue schedules", " ".join(ui.tag(x) for x in w["overdue_schedules"]) or "none"),
        ("Expired leases", ui.num(w["expired_leases"])), ("Failed jobs", ui.num(w["failed_jobs"])),
        ("Failing sources", " ".join(ui.tag(x) for x in w["failing_sources"]) or "none"),
    ])
    task = d["windows_task"]
    if task is None:
        task_html = ui.empty("Not checked", "The Windows task status is only read by the running server.")
    elif "error" in task:
        task_html = f'<div class="notice warn">{ui.icon("alert")}<span>{h(task["error"])}</span></div>'
    else:
        task_html = ui.kv([(k, h(v)) for k, v in list(task.items())[:18]])
    schedules = ui.table(["Schedule", "Job", "Every", "Enabled", "Next run", "Last enqueued"], (
        [f'<code>{h(x["schedule_id"])}</code>', h(x["job_type"]), f'{x["interval_seconds"] // 60} min',
         ui.badge("enabled" if x["enabled"] else "disabled", "ok" if x["enabled"] else "warn"),
         ui.ago(x["next_run_at"], now), ui.fmt_time(x["last_enqueued_at"])] for x in d["schedules"]))
    runs = ui.table(["Started", "Command", "Status", ("Jobs", "right"), ("Alerts", "right"), "Error"], (
        [ui.fmt_time(r["started_at"], seconds=True), f'<code>{h(r["command"])}</code>', ui.badge(r["status"]),
         ui.num(len(json.loads(r["jobs_json"]))), ui.num(r["alerts"]), f'<span class="small">{h(r["error"][:200])}</span>']
        for r in d["runs"]), empty_text="No scheduler runs recorded")
    failed = ui.table(["Job", "Type", ("Attempts", "right"), "Error", "Updated"], (
        [f'<code>{h(j["job_id"][:8])}</code>', h(j["job_type"]), ui.num(j["attempts"]),
         f'<span class="small">{h((j["last_error"] or "")[:200])}</span>', ui.fmt_time(j["updated_at"])]
        for j in d["failed_jobs"]), empty_text="No failed jobs")
    queue = ui.kv([(k, ui.num(v)) for k, v in sorted(d["queue"].items())]) if d["queue"] else ui.empty("Queue is empty")
    body = (ui.page_head("Scheduler", eyebrow="OPERATIONS",
                         text="A Windows scheduled task runs the scheduler every few minutes. It enqueues due "
                              "schedules and works the job queue under a lock.", actions=actions)
            + '<div class="grid cols-3">' + ui.card("Watchdog", state) + ui.card("Job queue", queue)
            + ui.card("Windows task", task_html) + "</div>"
            + '<div class="section-gap">' + ui.card("Schedules", schedules, flush=True) + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Recent scheduler runs", runs, flush=True)
            + ui.card("Failed jobs", failed, flush=True) + "</div>")
    return render(req, "Scheduler", body, (("Scheduler", ""),))


def scheduler_post(req: Request) -> Response:
    action = req.params["action"]
    return act("/scheduler", lambda: cc(req).scheduler_action(action, actor=actor(req)))


# -- health ------------------------------------------------------------------------------------------------------

def health(req: Request) -> Response:
    s = cc(req)
    deep = req.arg("deep") == "1"
    d = s.health(deep=deep)
    now = s.clock()
    sch, db, ag, prov = d["scheduler"], d["database"], d["agents"], d["provider"]

    def tile(title: str, value: str, tone: str, sub: str) -> str:
        return (f'<div class="tile"><span class="state-dot {tone}"></span><div><div class="k">{h(title)}</div>'
                f'<div class="v">{h(value)}</div><div class="small muted">{sub}</div></div></div>')

    integrity = db["integrity"]
    tiles = "".join([
        tile("Scheduler", "paused" if sch["paused"] else "healthy" if sch["healthy"] else "attention",
             "warn" if sch["paused"] else "ok" if sch["healthy"] else "bad", f'heartbeat {ui.ago(sch["heartbeat_at"], now)}'),
        tile("Next scheduled run", "", "ok", ui.ago(sch["next_run_at"], now)),
        tile("Database", f'{db["size_mb"]} MB', "ok" if integrity in (None, "ok") else "bad",
             f'schema {h(db["schema"])} · {h(db["journal"])}'
             + (f' · integrity {h(integrity)}' if integrity else ' · <a href="/health?deep=1">run integrity check</a>')),
        tile("Disk", f'{d["disk"]["free_gb"]} GB free' if d["disk"] else "unknown",
             "ok" if d["disk"] and d["disk"]["free_gb"] > 2 else "warn",
             f'of {d["disk"]["total_gb"]} GB' if d["disk"] else ""),
        tile("Backups", f'{d["backups"]["count"]}', "ok" if d["backups"]["count"] else "warn",
             f'latest {ui.ago(d["backups"]["latest"]["created"], now)}' if d["backups"]["latest"] else "none yet"),
        tile("Agents", f'{ag["enabled"]} / {ag["total"]} enabled', "ok" if ag["schedule_enabled"] else "warn",
             f'{ag["open_tasks"]} open · {ag["waiting"]} waiting · {ag["failed"]} failed'),
        tile("Last agent run", "", "ok", ui.ago(ag["last_run"], now)),
        tile("AI provider", h(prov.get("provider", "none")), "ok" if not prov.get("available") else "warn",
             h(prov.get("reason", "inactive"))),
        tile("Notification backlog", str(d["notification_backlog"]), "ok" if not d["notification_backlog"] else "warn",
             "queued notifications"),
        tile("Shadow mode", "on" if d["shadow_mode"] else "OFF", "ok" if d["shadow_mode"] else "bad",
             f'{d["external_actions"]} external actions recorded'),
    ])
    sources = ui.table(["Source", "Health", "Last run"], (
        [ui.link(f"/sources/{x['source_id']}", x["source_id"]), ui.badge(x["health"]), ui.badge(x["last_status"])]
        for x in d["sources"]))
    jobs = ui.kv([(k, ui.num(v)) for k, v in sorted(d["jobs"].items())]) if d["jobs"] else ui.empty("No jobs")
    alerts = ui.table(["Severity", "Alert", "Last seen"], (
        [ui.badge(a["severity"], "bad" if a["severity"] == "critical" else "warn"),
         f'<code>{h(a["alert_key"])}</code><div class="small">{h(a["message"])}</div>', ui.ago(a["last_seen_at"], now)]
        for a in d["alerts"]), empty_text="No active alerts")
    body = (ui.page_head("System health", eyebrow="OPERATIONS", text="Live checks of every component.",
                         actions='<a class="btn" href="/health?deep=1">' + ui.icon("database")
                                 + "Check database integrity</a>")
            + ui.card("Components", f'<div class="health">{tiles}</div>', flush=True)
            + '<div class="grid cols-3 section-gap">' + ui.card("Active alerts", alerts, flush=True, cls="span-2")
            + ui.card("Jobs by state", jobs) + "</div>"
            + '<div class="section-gap">' + ui.card("Scrapers", sources, flush=True) + "</div>"
            + '<div class="section-gap">' + ui.card("Database file", f'<code>{h(db["path"])}</code>') + "</div>")
    return render(req, "System health", body, (("System health", ""),))


# -- logs --------------------------------------------------------------------------------------------------------

def logs(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "component", "severity", "agent", "source", "task", "from", "to", "q")
    page = req.int_arg("page", 1)
    view = req.arg("view")
    tab_items = [("Structured events", "/logs", view != "file"), ("Log file", "/logs?view=file", view == "file")]
    if view == "file":
        lines = s.log_file(req.arg("q"))
        bar = ui.filter_bar(req, ui.field("q", "Search", req.arg("q"), kind="search").replace(
            'class="field"', 'class="field grow"', 1))
        content = "".join(f'<div class="log-line">{h(line)}</div>' for line in lines) or ui.empty("No matching lines")
        body = (ui.page_head("Logs", eyebrow="OPERATIONS", text="Last 200 matching lines of var/log/event-universe.log; "
                             "secrets are redacted.") + ui.tabs(tab_items)
                + f'<section class="card">{bar}<div class="card-body">{content}</div></section>')
        return render(req, "Logs", body, (("Logs", ""),))
    rows, total = s.logs(f, page)
    bar = ui.filter_bar(req, ui.field("q", "Search", f.get("q", ""), kind="search").replace(
        'class="field"', 'class="field grow"', 1)
        + ui.select("component", "Component", [(x, x) for x in ("audit", "agent", "source", "scheduler", "tool", "alert")],
                    f.get("component", ""))
        + ui.select("severity", "Severity", [(x, x) for x in ("info", "warning", "error", "critical")],
                    f.get("severity", ""))
        + ui.field("agent", "Agent", f.get("agent", "")) + ui.field("source", "Source", f.get("source", ""))
        + ui.field("from", "From", f.get("from", ""), kind="date") + ui.field("to", "To", f.get("to", ""), kind="date"))
    table = ui.table(["Time", "Component", "Severity", "Actor", "Event", "Detail"], (
        [ui.fmt_time(r["at"], seconds=True), ui.tag(r["component"]),
         ui.badge(r["severity"], {"info": "", "warning": "warn", "error": "bad", "critical": "bad"}.get(r["severity"], "")),
         f'<span class="small">{h(r["actor"])}</span>',
         (ui.link(f"/tasks/{r['task_id']}", r["event"]) if r["task_id"] else h(r["event"]))
         + f'<div class="small muted">{h(r["ref"])}</div>', f'<span class="mono small">{h(r["detail"][:300])}</span>']
        for r in rows), empty_text="No log entries match")
    body = (ui.page_head("Logs", eyebrow="OPERATIONS", text="Audit trail, agent runs, scraper runs, scheduler runs, "
                         "non-OK tool calls and alerts in one stream. Secrets are redacted.")
            + ui.tabs(tab_items) + f'<section class="card">{bar}{table}{ui.pager(req, total, page, 50)}</section>')
    return render(req, "Logs", body, (("Logs", ""),))


# -- backups -----------------------------------------------------------------------------------------------------

def backups(req: Request) -> Response:
    s = cc(req)
    rows = s.backups()
    admin = can(req, "admin")
    actions = ui.action_button(req, "/backups/create", "Create backup now", kind="primary", icon_name="backup",
                               small=False, allowed=admin)
    table = ui.table(["File", ("Size", "right"), "Created"], (
        [f'<code>{h(b["name"])}</code>', f'{b["size_mb"]} MB', ui.fmt_time(b["created"])] for b in rows),
        empty_text="No backups yet", empty_hint="Backups are consistent copies made with SQLite's online backup API.")
    body = (ui.page_head("Backups", eyebrow="OPERATIONS",
                         text="Backups are written to <code>var/backups</code> next to the database. Restoring is a "
                              "manual, offline operation (stop the scheduler, replace the file).", actions=actions)
            + ui.card("", table, flush=True))
    return render(req, "Backups", body, (("Backups", ""),))


def backups_post(req: Request) -> Response:
    return act("/backups", lambda: f"Backup {cc(req).create_backup(actor=actor(req))} created")


# -- settings ----------------------------------------------------------------------------------------------------

def _settings_tabs(active: str) -> str:
    return ui.tabs([("Configuration", "/settings", active == "config"), ("Agent settings", "/settings/agents",
                                                                         active == "agents"),
                    ("System settings", "/settings/system", active == "system"), ("Hosting", "/settings/hosting",
                                                                                   active == "hosting"),
                    ("Sociale medier", "/settings/social", active == "social"),
                    ("AI til agenterne", "/settings/ai", active == "ai"),
                    ("Updates", "/settings/updates", active == "updates")])


def settings(req: Request) -> Response:
    s = cc(req)
    d = s.settings_view()
    admin = can(req, "admin")
    rows = []
    for x in d["schedules"]:
        control = ""
        if admin:
            control = ui.post_form(req, "/settings/interval",
                                   f'<input type="hidden" name="schedule_id" value="{h(x["schedule_id"])}">'
                                   f'<input type="number" name="minutes" min="5" max="10080" value="{x["interval_seconds"] // 60}" '
                                   f'aria-label="Minutes"> ' + ui.button("Save", small=True))
        rows.append([f'<code>{h(x["schedule_id"])}</code>', f'{x["interval_seconds"] // 60} min',
                     ui.badge("enabled" if x["enabled"] else "disabled", "ok" if x["enabled"] else "warn"), control])
    prov = d["provider"]
    general = ui.kv([
        ("Shadow mode", ui.badge("on", "ok") + ' <span class="small muted">set by EVENT_UNIVERSE_SHADOW_MODE; it cannot '
                                                "be switched off from the web interface</span>" if d["shadow_mode"]
         else ui.badge("OFF", "bad")),
        ("Database", f'<code>{h(d["database"])}</code>'),
        ("AI provider", f'{h(prov.get("provider", "none"))} · {ui.badge("inactive", "ok") if not prov.get("available") else ui.badge("available", "warn")}'
                        f' <span class="small muted">{h(prov.get("reason", ""))}</span>'),
        ("Publishing", ui.badge("not available", "plain") + ' <span class="small muted">no publishing integration exists</span>'),
    ])
    body = (ui.page_head("Configuration", eyebrow="PLATFORM", text="Changes are validated and written to the audit log.")
            + _settings_tabs("config") + ui.card("General", general)
            + '<div class="section-gap">' + ui.card("Schedule intervals", ui.table(["Schedule", "Every", "State", ""], rows),
                                                     flush=True, sub="5 minutes to 7 days") + "</div>")
    return render(req, "Configuration", body, (("Configuration", ""),))


def settings_agents(req: Request) -> Response:
    s = cc(req)
    d = s.settings_view()
    admin = can(req, "admin")
    cards = ""
    for group, keys in SETTING_GROUPS:
        rows = []
        for key in keys:
            value, default = d["values"][key], d["defaults"][key]
            change = d["changes"].get(key)
            control = h(json.dumps(value))
            if admin:
                control = ui.post_form(req, "/settings/agents",
                                       f'<input type="hidden" name="key" value="{h(key)}">'
                                       f'<input type="text" name="value" value="{h(json.dumps(value))}" aria-label="{h(key)}"> '
                                       + ui.button("Save", small=True))
            rows.append([f'<code>{h(key)}</code>' + (' <span class="badge accent plain">changed</span>'
                                                      if value != default else ""),
                         control, f'<span class="muted">{h(json.dumps(default))}</span>',
                         (f'<span class="small">{h(change["updated_by"])} · {ui.fmt_time(change["updated_at"])}</span>'
                          if change else "")])
        cards += '<div class="section-gap">' + ui.card(group, ui.table(["Setting", "Value", "Default", "Changed"], rows),
                                                        flush=True) + "</div>"
    history = ui.table(["When", "Who", "Setting", "Change"], (
        [ui.fmt_time(x["occurred_at"]), h(x["actor"]), f'<code>{h(x["entity_id"])}</code>',
         f'<span class="mono small">{h(x["detail_json"])}</span>'] for x in d["history"]), empty_text="No changes yet")
    body = (ui.page_head("Agent settings", eyebrow="PLATFORM", text="Resource limits and editorial thresholds for the "
                         "agent engine. Agents can read these values but never change them.")
            + _settings_tabs("agents") + cards + '<div class="section-gap">' + ui.card("Change history", history, flush=True)
            + "</div>")
    return render(req, "Agent settings", body, (("Agent settings", ""),))


def settings_system(req: Request) -> Response:
    users = req.auth.users() if can(req, "admin") else []
    table = ui.table(["User", "Role", "Status", "Last login"], (
        [f'<strong>{h(u["display_name"])}</strong><div class="small muted">{h(u["username"])}</div>', ui.tag(u["role"]),
         ui.badge("disabled", "bad") if u["disabled"] else ui.badge("active"), ui.fmt_time(u["last_login_at"])]
        for u in users), empty_text="Only administrators can see users")
    security = ui.kv([
        ("Binding", "loopback only (127.0.0.1); remote use only through the Cloudflare tunnel behind Cloudflare "
                    "Access (requests without an Access signature are refused)"),
        ("Passwords", "PBKDF2-SHA256, 390 000 iterations, per-user salt; at least 12 characters"),
        ("Sessions", "server-side, HttpOnly + SameSite=Strict cookie; 8 h idle, 7 days maximum"),
        ("CSRF", "per-session token on every form, plus an Origin check"),
        ("Login throttling", "5 failures per 15 minutes per user or address"),
        ("Roles", "viewer (read) · editor (review, drafts, images, events, venues) · admin (everything)"),
        ("Audit", "every change is recorded in the append-only audit log with the acting user"),
    ])
    commands = ("<pre>python -m event_universe web user add NAME --role admin\n"
                "python -m event_universe web user passwd NAME\n"
                "python -m event_universe web user disable NAME\n"
                "python -m event_universe web user list</pre>")
    body = (ui.page_head("System settings", eyebrow="PLATFORM",
                         text="Users are managed from the command line so that no web session can create an "
                              "administrator.")
            + _settings_tabs("system")
            + '<div class="grid cols-2">' + ui.card("Users", table, flush=True) + ui.card("Security", security) + "</div>"
            + '<div class="section-gap">' + ui.card("Managing users", commands) + "</div>")
    return render(req, "System settings", body, (("System settings", ""),))


_TUNNEL_STATE = {"healthy": ("forbundet", "ok"), "degraded": ("delvist forbundet", "warn"), "down": ("nede", "bad"),
                 "inactive": ("ikke forbundet endnu", "warn")}
_TOKEN_STEPS = (
    'Åbn ' + ui.ext_link("https://dash.cloudflare.com/profile/api-tokens", "Cloudflare → My Profile → API Tokens")
    + " (log ind, eller opret en gratis konto).",
    "Klik <strong>Create Token</strong> og vælg <strong>Create Custom Token → Get started</strong>.",
    "Token name: <code>Event Universe</code>.",
    "Permissions – tilføj fire linjer: <code>Account · Cloudflare Tunnel · Edit</code>, <code>Zone · DNS · Edit</code>, "
    "<code>Zone · Zone · Read</code> og (til Control Center online) <code>Account · Access: Apps and Policies · Edit</code>.",
    "Account Resources: <code>Include · din konto</code>. Zone Resources: <code>Include · All zones from an account · "
    "din konto</code>.",
    "Klik <strong>Continue to summary → Create Token</strong>, kopiér nøglen og indsæt den herunder.",
)


def _wizard_step(number: int, title: str, state: str, body: str) -> str:
    tone, text = {"done": ("ok", "Færdig"), "todo": ("warn", "Mangler"), "wait": ("plain", "Venter")}[state]
    if state == "wait":
        body = '<p class="small muted">Gør de forrige trin færdige først.</p>'
    return '<div class="section-gap">' + ui.card(f"{number}. {title}", body, actions=ui.badge(state, tone, text=text)) \
        + "</div>"


def _wizard_error(text: str | None) -> str:
    return f'<div class="notice err" role="alert">{ui.icon("alert")}<span>{h(text)}</span></div>' if text else ""


def _cloudflare_wizard(req: Request, values: dict[str, str]) -> str:
    """Four steps; only the API token is typed in, accounts, tunnels and domains are looked up in Cloudflare."""
    from .. import hosting
    from ..sites import SiteRegistry

    s = cc(req)
    token, account_id, tunnel_id = values["token"], values["account_id"], values["tunnel_id"]
    setup = hosting.CloudflareSetup(token) if token else None
    errors: dict[int, str] = {}
    accounts = tunnels = zones = None
    account = tunnel = None
    if setup:
        try:
            accounts = setup.accounts()
        except hosting.HostingError as exc:
            errors[1] = str(exc)
    if accounts:
        account = next((a for a in accounts if a["id"] == account_id), None)
        if account_id and account is None:
            errors[2] = "Den gemte konto findes ikke for denne API-nøgle. Vælg en konto."
    if account:
        try:
            tunnels = setup.tunnels(account["id"])
        except hosting.HostingError as exc:
            errors[2] = str(exc)
    if tunnels is not None and tunnel_id:
        tunnel = next((t for t in tunnels if t["id"] == tunnel_id), None)
        if tunnel is None:
            errors[2] = "Den gemte tunnel findes ikke længere. Vælg eller opret en ny."
    if tunnel:
        try:
            zones = setup.zones(account["id"])
        except hosting.HostingError as exc:
            errors[4] = str(exc)

    def form(step: str, inner: str, confirm: str = "") -> str:
        return ui.post_form(req, "/settings/hosting", f'<input type="hidden" name="step" value="{step}">' + inner,
                            confirm=confirm, cls="")

    token_form = form("token", ui.field("token", "API-nøgle (API token)", kind="password", required=True,
                                        attrs='autocomplete="off"')
                      + ui.button("Gem og test", kind="primary", icon_name="check"))
    steps_list = '<ol class="list small">' + "".join(f"<li>{x}</li>" for x in _TOKEN_STEPS) + "</ol>"
    if accounts:
        step1 = (ui.kv([("API-nøgle", ui.badge("ok", "ok", text="virker")),
                        ("Konti", h(", ".join(a["name"] for a in accounts)))])
                 + '<details class="disclosure"><summary>Skift API-nøgle</summary>' + steps_list + token_form
                 + "</details>")
    else:
        step1 = (_wizard_error(errors.get(1)) + "<p>Programmet skal have en API-nøgle fra Cloudflare for at kunne "
                 "oprette tunnel og DNS for dine domæner. Sådan laver du den:</p>" + steps_list + token_form)
    out = _wizard_step(1, "API-nøgle fra Cloudflare", "done" if accounts else "todo", step1)

    step2 = _wizard_error(errors.get(2))
    if accounts and (len(accounts) > 1 or account is None):
        step2 += form("account", ui.select("account_id", "Cloudflare-konto", [(a["id"], a["name"]) for a in accounts],
                                           account["id"] if account else "", blank=None)
                      + ui.button("Vælg konto", icon_name="check"))
    if account and tunnels is not None:
        usable = [t for t in tunnels if t["remote_config"]]
        step2 += ('<p>En tunnel er en sikker forbindelse fra denne PC ud til Cloudflare. Der skal ikke åbnes porte '
                  "i routeren, og din IP-adresse bliver ikke vist.</p>")
        if tunnel:
            label, tone = _TUNNEL_STATE.get(tunnel["status"], (tunnel["status"], "warn"))
            step2 += ui.kv([("Valgt tunnel", f'<strong>{h(tunnel["name"])}</strong>'),
                            ("Tunnel ID", f'<code>{h(tunnel["id"])}</code>'), ("Status", ui.badge(label, tone))])
        choices = ""
        if usable:
            choices += form("tunnel", ui.select("tunnel_id", "Brug en eksisterende tunnel", [
                (t["id"], f'{t["name"]} ({_TUNNEL_STATE.get(t["status"], (t["status"],))[0]})') for t in usable],
                tunnel["id"] if tunnel else "", blank=None) + ui.button("Brug denne tunnel", icon_name="check"))
        locked = [t["name"] for t in tunnels if not t["remote_config"]]
        if locked:
            choices += (f'<p class="small muted">Styres lokalt med en config-fil og kan ikke bruges her: '
                        f'{h(", ".join(locked))}.</p>')
        choices += form("create_tunnel", ui.button(f"Opret ny tunnel ‘{hosting.TUNNEL_NAME}’",
                                                   kind="" if tunnel else "primary", icon_name="globe"))
        step2 += (f'<details class="disclosure"><summary>Skift tunnel</summary>{choices}</details>' if tunnel
                  else choices)
    out += _wizard_step(2, "Konto og tunnel", "done" if tunnel else ("todo" if accounts else "wait"), step2)

    healthy = bool(tunnel and tunnel["status"] == "healthy")
    if healthy:
        step3 = ("<p>Denne PC er forbundet til Cloudflare. Forbindelsen (Windows-tjenesten <code>cloudflared</code>) "
                 "starter automatisk, når PC'en tændes.</p>")
    else:
        step3 = ("<p>Cloudflares lille program <code>cloudflared</code> skal køre på denne PC. Klik på knappen: Windows "
                 "spørger om administrator-tilladelse, og et vindue henter og installerer programmet som en tjeneste, "
                 "der starter automatisk med Windows. Når vinduet skriver <strong>OK</strong>, klikker du "
                 "<strong>Tjek igen</strong>.</p>"
                 + '<div class="grid cols-2">' + form("connect", ui.button("Installer forbindelsen på denne PC",
                                                                         kind="primary", icon_name="download"))
                 + '<a class="btn" href="/settings/hosting">' + ui.icon("refresh") + "Tjek igen</a></div>"
                 + '<details class="disclosure"><summary>Gør det selv i stedet</summary><ol class="list small">'
                   "<li>Installer cloudflared: <code>winget install --id Cloudflare.cloudflared</code></li>"
                   "<li>Find tunnel-nøglen i Cloudflare: Zero Trust → Networks → Tunnels → din tunnel → Configure.</li>"
                   "<li>Kør i en kommandoprompt som administrator: <code>cloudflared service install &lt;nøgle&gt;</code></li>"
                   "</ol></details>")
    out += _wizard_step(3, "Forbind denne PC", "done" if healthy else ("todo" if tunnel else "wait"), step3)

    active = [z for z in zones or [] if z["status"] == "active"]
    step4 = _wizard_error(errors.get(4))
    if zones is not None:
        rows = []
        for site in SiteRegistry(s.conn).list():
            zone = hosting.zone_for(site.domain, zones)
            state = (ui.badge("ok", "ok", text="klar") if zone and zone["status"] == "active" else
                     ui.badge("pending", "warn", text="venter på nameservers") if zone else
                     ui.badge("missing", "bad", text="ikke i Cloudflare"))
            button = (ui.post_form(req, f"/sites/{site.site_id}/publish",
                                   f'<input type="hidden" name="site_id" value="{h(site.site_id)}">'
                                   + ui.button("Opret/tjek DNS og tunnel", small=True, icon_name="globe"))
                      if zone and zone["status"] == "active" and healthy else "")
            rows.append([h(site.name or site.domain), f"<code>{h(site.domain)}</code>", state, button])
        pending = [z for z in zones if z["status"] != "active"]
        step4 += ("<p>Hvert websites domæne skal ligge i din Cloudflare-konto: "
                  + ui.ext_link("https://dash.cloudflare.com/?to=/:account/add-site", "Cloudflare → Add a domain")
                  + " → vælg <strong>Free</strong> → skift nameservers hos din domæneudbyder til dem, Cloudflare viser. "
                  "Det kan tage op til et døgn. Klik derefter <strong>Opret/tjek DNS og tunnel</strong> ud for "
                  "sitet.</p>"
                  + ui.table(["Site", "Domæne", "Cloudflare", ""], rows, empty_text="Ingen sites endnu",
                             empty_hint="Opret et site under Sites først."))
        if pending:
            step4 += ui.kv([(z["name"], "Nameservers: " + h(", ".join(z["name_servers"]) or "se Cloudflare"))
                            for z in pending])
        step4 += ('<p class="small muted">Websites er kun online, mens Event Universe kører på denne PC (genvejen på '
                  "skrivebordet), og PC'en er tændt.</p>")
    out += _wizard_step(4, "Domæner og websites", "done" if active and healthy else ("todo" if tunnel else "wait"),
                        step4)
    out += _remote_step(req, s, form, healthy, active)
    if any(values.values()):
        out += '<div class="section-gap">' + form("forget", ui.button("Nulstil Cloudflare-opsætning",
                                                                     icon_name="refresh"),
                                                  confirm="Glem API-nøgle, konto og tunnel på denne PC? Intet ændres "
                                                          "i Cloudflare.") + "</div>"
    return out


def _remote_step(req: Request, s, form, healthy: bool, zones: list[dict]) -> str:
    """Step 5: the Control Center at its own address (e.g. admin.eventcph.dk), behind Cloudflare Access."""
    from .. import hosting
    current = hosting.admin_host(s.env, s.settings.backup_dir)
    if current:
        body = (f'<p>Control Center kan bruges overalt på <a href="https://{h(current)}/" target="_blank" '
                f'rel="noopener">https://{h(current)}/</a>. Cloudflare beder først om din e-mail og sender en '
                "engangskode; derefter logger du ind i Control Center som normalt.</p>"
                '<p class="small muted">Adgangen styres i Cloudflare under Zero Trust → Access → Applications '
                f'(‘{h(hosting.ACCESS_APP_NAME)}’). Control Center er kun online, mens denne PC er tændt og Event '
                "Universe kører.</p>")
        return _wizard_step(5, "Control Center online (valgfrit)", "done", body)
    guess = f"admin.{zones[0]['name']}" if zones else ""
    owner = s.conn.execute("SELECT email FROM web_users WHERE role = 'admin' AND email LIKE '%@%' LIMIT 1").fetchone() \
        if _has_column(s.conn, "web_users", "email") else None
    body = ("<p>Brug Control Center fra telefon, arbejde eller ferie. Det får sin egen adresse gennem den samme "
            "tunnel, og <strong>Cloudflare Access</strong> står foran: kun din e-mail kommer ind (engangskode pr. "
            "e-mail), før Control Centers eget login overhovedet vises. Ingen porte åbnes i routeren.</p>"
            '<ol class="list small"><li>Første gang: åbn ' + ui.ext_link("https://one.dash.cloudflare.com/",
                                                                          "Cloudflare Zero Trust")
            + ", vælg et teamnavn og <strong>Free</strong>-planen (gratis op til 50 brugere; Cloudflare kan bede "
            "om et betalingskort, men trækker intet).</li>"
            "<li>Giv API-nøglen én rettighed mere: " + ui.ext_link("https://dash.cloudflare.com/profile/api-tokens",
                                                                 "API Tokens")
            + " → <em>Event Universe</em> → <strong>Edit</strong> → tilføj <code>Account · Access: Apps and Policies "
            "· Edit</code> → Continue → Update token. Nøglen er den samme, så du skal ikke indsætte den igen.</li>"
            "<li>Skriv adressen og din e-mail herunder og klik på knappen.</li></ol>"
            + form("remote", ui.field("admin_host", "Adresse til Control Center", value=guess, required=True,
                                      help_text="Et underdomæne af et af dine domæner, fx admin.eventcph.dk")
                   + ui.field("emails", "E-mail der må logge ind", value=(owner[0] if owner else ""), required=True,
                              help_text="Flere adskilles med komma")
                   + ui.button("Gør Control Center tilgængeligt", kind="primary", icon_name="globe")))
    return _wizard_step(5, "Control Center online (valgfrit)", "todo" if healthy and zones else "wait", body)


def _has_column(conn, table: str, column: str) -> bool:
    return any(r[1] == column for r in conn.execute(f"PRAGMA table_info({table})"))


def settings_hosting(req: Request) -> Response:
    from .. import hosting
    s = cc(req)
    backup_dir = s.settings.backup_dir
    values = hosting.current_values(s.env, backup_dir)
    connected = all(values.values())
    cf_data = [("Status", ui.badge("on" if connected else "off", "ok" if connected else "warn",
                                   text=hosting.status(s.env, backup_dir)))]
    if values["account_id"]:
        cf_data.append(("Account ID", f'<code>{h(values["account_id"])}</code>'))
    if values["tunnel_id"]:
        cf_data.append(("Tunnel ID", f'<code>{h(values["tunnel_id"])}</code>'))
    cf_data.append(("Gemt i", f'<code>{h(hosting.settings_file(backup_dir))}</code>'))
    public_url = s.env.get("EVENT_UNIVERSE_PUBLIC_URL", "").strip()
    public_data = [
        ("Public URL", f'<code>{h(public_url)}</code>' if public_url else "not set (using localhost:8800)"),
        ("Preview mode", "Live domains" if public_url else "Local development")]
    public_card = ui.card("Public sites", ui.kv(public_data) + '<p class="small muted section-gap">The website server '
                          "(port 8800) is started together with the Control Center by START.cmd.</p>")
    body = (ui.page_head("Hosting settings", eyebrow="PLATFORM", text="Gør dine websites tilgængelige på internettet "
                         "via Cloudflare – guiden tager dig igennem det trin for trin.")
            + _settings_tabs("hosting")
            + '<div class="grid cols-2 section-gap">' + ui.card("Cloudflare status", ui.kv(cf_data)) + public_card
            + "</div>")
    if can(req, "admin"):
        body += _cloudflare_wizard(req, values)
    return render(req, "Hosting settings", body, (("Hosting settings", ""),))


def _hosting_post(req: Request) -> Response:
    from .. import hosting
    s = cc(req)
    backup_dir = s.settings.backup_dir
    step = req.field("step", limit=40)
    values = hosting.current_values(s.env, backup_dir)

    def run() -> str:
        if step == "forget":
            hosting.forget_values(backup_dir)
            return "Cloudflare-opsætningen er nulstillet på denne PC."
        if step == "token":
            token = req.field("token", limit=1000).strip()
            if not token:
                raise ValueError("Indsæt API-nøglen fra Cloudflare.")
            accounts = hosting.CloudflareSetup(token).accounts()
            ids = {a["id"] for a in accounts}
            account = accounts[0]["id"] if len(accounts) == 1 else (values["account_id"] if values["account_id"] in ids
                                                                    else "")
            hosting.save_values(backup_dir, token=token, account_id=account,
                                tunnel_id=None if account and account == values["account_id"] else "")
            return "API-nøglen virker. " + ("Fortsæt med trin 2." if account else "Vælg konto i trin 2.")
        if not values["token"]:
            raise ValueError("Gør trin 1 (API-nøgle) færdigt først.")
        setup = hosting.CloudflareSetup(values["token"])
        if step == "account":
            account_id = req.field("account_id", limit=100)
            if account_id not in {a["id"] for a in setup.accounts()}:
                raise ValueError("Ukendt konto.")
            hosting.save_values(backup_dir, account_id=account_id,
                                tunnel_id=None if account_id == values["account_id"] else "")
            return "Kontoen er valgt."
        account_id = values["account_id"]
        if not account_id:
            raise ValueError("Vælg en konto i trin 2 først.")
        if step == "tunnel":
            tunnel_id = req.field("tunnel_id", limit=100)
            tunnel = next((t for t in setup.tunnels(account_id) if t["id"] == tunnel_id), None)
            if tunnel is None:
                raise ValueError("Ukendt tunnel.")
            if not tunnel["remote_config"]:
                raise ValueError("Den tunnel styres lokalt med en config-fil og kan ikke bruges. Opret en ny tunnel.")
            hosting.save_values(backup_dir, tunnel_id=tunnel_id)
            return f"Tunnelen ‘{tunnel['name']}’ er valgt."
        if step == "create_tunnel":
            tunnel = setup.create_tunnel(account_id)
            hosting.save_values(backup_dir, tunnel_id=tunnel["id"])
            return f"Tunnelen ‘{tunnel['name']}’ er oprettet. Forbind nu denne PC i trin 3."
        if step == "connect":
            if not values["tunnel_id"]:
                raise ValueError("Vælg eller opret en tunnel i trin 2 først.")
            if os.name != "nt":
                raise ValueError("Automatisk installation findes kun til Windows. Følg vejledningen under ‘Gør det "
                                 "selv i stedet’.")
            hosting.install_connector(setup.tunnel_token(account_id, values["tunnel_id"]))
            return ("Windows beder nu om administrator-tilladelse i et nyt vindue. Når vinduet skriver OK, klik "
                    "‘Tjek igen’.")
        if step == "remote":
            config = hosting.CloudflareConfig.from_env(s.env, backup_dir)
            if config is None:
                raise ValueError("Gør trin 1-3 færdige først.")
            emails = [e for e in req.field("emails", limit=500).replace(";", ",").split(",")]
            lines = hosting.publish_control_center(req.field("admin_host", limit=253), emails, config,
                                                   backup_dir=backup_dir)
            return "Control Center er online bag Cloudflare Access. " + " · ".join(lines)
        raise ValueError("Ukendt trin.")

    return act("/settings/hosting", run)


def _short(sha: str) -> str:
    return (sha or "")[:7]


def _commit_rows(commits: list[dict]) -> str:
    return ui.table(["Dato", "Ændring", "Version"], [
        [ui.fmt_time(c["date"]), h(c["message"]), f'<code>{h(_short(c["sha"]))}</code>'] for c in commits],
        empty_text="Ingen ændringer")


def settings_updates(req: Request) -> Response:
    s = cc(req)
    admin = can(req, "admin")
    try:
        state = update_module.check(refresh=req.arg("refresh") == "1")
        error = ""
    except update_module.UpdateError as exc:
        state, error = None, str(exc)
    record = update_module.installed()
    rows = [("Installeret version", (f'<code>{h(_short(record["sha"]))}</code> · {h(record["message"])}'
                                     f'<div class="small muted">fra {ui.fmt_time(record["date"])}</div>')
             if record else '<span class="muted">ukendt (installeret før versionssporing)</span>')]
    if state:
        latest = state["latest"]
        rows.append(("Nyeste på GitHub", f'<code>{h(_short(latest["sha"]))}</code> · {h(latest["message"])}'
                                         f'<div class="small muted">fra {ui.fmt_time(latest["date"])}</div>'))
        rows.append(("Status", ui.badge("ok", "ok", text="Opdateret") if state["up_to_date"] else
                     ui.badge("update", "warn", text=f"Ny version klar ({len(state['changed'])} filer er ændret)")))
        rows.append(("Tjekket", ui.fmt_time(state["checked_at"])))
    else:
        rows.append(("Nyeste på GitHub", f'<span class="muted">{h(error)}</span>'))
    rows.append(("Kilde", ui.ext_link(f"https://github.com/{update_module.REPO}", update_module.REPO)))
    status_card = ui.card("Version", ui.kv(rows))

    check_again = ('<a class="btn" href="/settings/updates?refresh=1">' + ui.icon("refresh") + "Tjek igen</a>")
    if state and not state["up_to_date"] and admin:
        restart_note = ("Event Universe genstarter af sig selv bagefter; siden genindlæses, når det er sket."
                        if update_module.supervised() else
                        "Bagefter skal Event Universe genstartes: luk vinduet og start igen fra genvejen.")
        action = ('<p>Der er en ny version. Opdateringen tager typisk under et minut:</p><ol class="list small">'
                  "<li>Databasen og de filer, der udskiftes, sikkerhedskopieres i <code>var\\backups</code>.</li>"
                  "<li>De nye filer hentes fra GitHub og lægges ind. Dine data (mappen <code>var</code>) røres "
                  "ikke.</li><li>Databasen opdateres, og de automatiske kørsler sikres.</li>"
                  f"<li>{h(restart_note)}</li></ol>"
                  + ui.post_form(req, "/settings/updates", '<input type="hidden" name="action" value="install">'
                                 + ui.button("Opdatér nu", kind="primary", icon_name="download"),
                                 confirm="Opdatér Event Universe nu? Websites og Control Center er væk i et "
                                         "øjeblik under genstarten.", cls="")
                  + '<div class="section-gap">' + check_again + "</div>")
    elif state and not state["up_to_date"]:
        action = '<p>Der er en ny version. Kun administratorer kan opdatere.</p>' + check_again
    elif state:
        action = "<p>Du har den nyeste version.</p>" + check_again
    else:
        action = (f'<div class="notice err" role="alert">{ui.icon("alert")}<span>{h(error)}</span></div>'
                  + check_again)
    action_card = ui.card("Opdatering", action)
    news = ""
    if state:
        title, commits = (("Det er nyt", state["news"]) if state["news"] and state["installed"]
                          else ("Seneste ændringer på GitHub", state["recent"]))
        news = '<div class="section-gap">' + ui.card(title, _commit_rows(commits), flush=True) + "</div>"
    body = (ui.page_head("Updates", eyebrow="PLATFORM", text="Hent og installér den nyeste version fra GitHub med ét "
                         "klik.")
            + _settings_tabs("updates")
            + '<div class="grid cols-2 section-gap">' + status_card + action_card + "</div>" + news)
    return render(req, "Updates", body, (("Updates", ""),))


def _restarting_page(message: str) -> Response:
    body = (f'<main class="login"><section class="panel"><h2>Opdaterer</h2><p>{h(message)}</p>'
            '<p class="muted">Event Universe genstarter nu. Siden genindlæses af sig selv om et øjeblik.</p>'
            '<p><a class="btn" href="/settings/updates">Genindlæs</a></p></section></main>')
    html = ui.bare_page("Opdaterer", body).replace(
        "<head>", '<head><meta http-equiv="refresh" content="12;url=/settings/updates">', 1)
    return Response(html)


def settings_updates_post(req: Request) -> Response:
    s = cc(req)
    if req.field("action") != "install":
        return Response.redirect("/settings/updates?refresh=1")
    try:
        result = update_module.install(database=s.settings.database_path, backups=s.settings.backups)
    except update_module.UpdateError as exc:
        return Response.redirect("/settings/updates", error=str(exc))
    if not result["updated"]:
        return Response.redirect("/settings/updates", notice="Du har allerede den nyeste version.")
    from .. import audit
    from ..db import transaction
    with transaction(s.conn):
        audit.record(s.conn, actor(req), "system.updated", "version", result["commit"]["sha"],
                     {"files": result["files"], "message": result["commit"]["message"]}, s.clock())
    message = (f"Opdateret til {_short(result['commit']['sha'])} ({result['commit']['message']}); "
               f"{result['files']} filer udskiftet.")
    if update_module.supervised():
        update_module.restart_soon()
        return _restarting_page(message)
    return Response.redirect("/settings/updates", notice=message + " Genstart Event Universe (luk vinduet og start "
                                                                   "fra genvejen) for at bruge den nye version.")


def settings_post(req: Request) -> Response:
    target = req.params["target"]
    s = cc(req)
    if target == "agents":
        return act("/settings/agents", lambda: s.set_setting(req.field("key"), req.field("value"), actor=actor(req)))
    if target == "interval":
        return act("/settings", lambda: s.set_schedule_interval(req.field("schedule_id"), req.field("minutes"),
                                                                actor=actor(req)))
    if target == "hosting":
        return _hosting_post(req)
    if target == "updates":
        return settings_updates_post(req)
    if target == "social":
        from .views_autonomy import social_post
        return social_post(req)
    return Response.redirect("/settings", error="unknown setting")
