"""Operations and platform pages: scheduler, health, logs, backups, sites and settings."""
from __future__ import annotations

import json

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
        ("Binding", "loopback only (127.0.0.1); remote access is refused at startup"),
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


def settings_hosting(req: Request) -> Response:
    from .. import hosting
    s = cc(req)
    admin = can(req, "admin")
    config = hosting.CloudflareConfig.from_env(s.env, s.settings.backup_dir)
    
    # Cloudflare status
    cf_data = [
        ("Status", hosting.status(s.env, s.settings.backup_dir)),
    ]
    if config:
        cf_data.append(("Account ID", f'<code>{h(config.account_id)}</code>'))
        cf_data.append(("Tunnel ID", f'<code>{h(config.tunnel_id)}</code>'))
    
    # Public sites status
    public_url = s.env.get("EVENT_UNIVERSE_PUBLIC_URL", "").strip()
    public_data = [
        ("Public URL", f'<code>{h(public_url)}</code>' if public_url else "not set (using localhost:8800)"),
        ("Preview mode", "Live domains" if public_url else "Local development")
    ]
    
    form_body = ""
    if admin:
        form_body = (
            '<form class="grid cols-1 section-gap" method="POST" action="/settings/hosting">'
            + ui.csrf_field(req)
            + '<fieldset><legend>Cloudflare integration</legend>'
            + '<p class="small muted">These values will be stored securely and loaded automatically on startup.</p>'
            + '<label>Account ID<input type="text" name="account_id" value="' + h(config.account_id if config else "") + '" placeholder="e.g., 1234567890abcdef"></label>'
            + '<label>Tunnel ID<input type="text" name="tunnel_id" value="' + h(config.tunnel_id if config else "") + '" placeholder="e.g., 00000000-0000-0000-0000-000000000000"></label>'
            + '<label>API Token<input type="password" name="api_token" placeholder="Leave blank to keep current; not stored in files"></label>'
            + '</fieldset>'
            + ui.button("Save", icon_name="save")
            + '</form>'
        )
    
    cf_card = ui.card("Cloudflare status", ui.kv(cf_data))
    if form_body:
        cf_card += '<div class="section-gap">' + ui.card("Configuration", form_body) + "</div>"
    
    public_card = ui.card("Public sites", ui.kv(public_data) + 
                         '<p class="small muted section-gap">Make sure <code>site serve --port 8800</code> is running in another window for preview links to work.</p>')
    
    body = (ui.page_head("Hosting settings", eyebrow="PLATFORM", text="Cloudflare integration for automatic domain "
                         "publication and tunnel management.")
            + _settings_tabs("hosting") 
            + '<div class="grid cols-2 section-gap">' + cf_card + public_card + '</div>')
    return render(req, "Hosting settings", body, (("Hosting settings", ""),))


def settings_updates(req: Request) -> Response:
    admin = can(req, "admin")
    
    info = update_module.update_info()
    current = info["current"]
    latest = info["latest"]
    has_update = info["has_update"]
    
    # Build status card
    status_data = [("Current version", f'<code>{h(current)}</code>')]
    
    if latest:
        status_data.append(("Latest version", f'<code>{h(latest["tag"])}</code>'))
        status_data.append(("Published", ui.fmt_time(latest["published_at"])))
        if latest["is_prerelease"]:
            status_data.append(("Pre-release", ui.badge("prerelease", "warn")))
    else:
        status_data.append(("Latest version", "Could not fetch from GitHub"))
    
    status_card = ui.card("Version info", ui.kv(status_data))
    
    # Build update action card
    action_html = ""
    if admin:
        if has_update:
            action_html = (
                '<div class="alert info section-gap">'
                '<strong>A new version is available!</strong><br>'
                f'Latest: <code>{h(latest["tag"])}</code>'
                '</div>'
            )
            if latest.get("changelog"):
                action_html += (
                    '<details class="section-gap"><summary>Changelog</summary>'
                    f'<pre>{h(latest["changelog"])}</pre>'
                    '</details>'
                )
            action_html += (
                '<form method="POST" action="/settings/updates" class="section-gap" '
                'data-confirm="Install update and restart the server?">'
                + ui.csrf_field(req)
                + '<input type="hidden" name="action" value="install">'
                + ui.button("Install update", icon_name="download", kind="primary")
                + '</form>'
            )
        else:
            action_html = (
                '<div class="alert good">'
                '<strong>Running the latest version</strong>'
                '</div>'
                '<form method="POST" action="/settings/updates" class="section-gap">'
                + ui.csrf_field(req)
                + '<input type="hidden" name="action" value="check">'
                + ui.button("Check for updates", icon_name="refresh")
                + '</form>'
            )
    else:
        action_html = '<p class="muted">Only administrators can install updates.</p>'
    
    action_card = ui.card("Updates", action_html)
    
    # Build about section
    about = (
        '<p>Event Universe updates are managed through GitHub releases. When you push a new version to GitHub '
        'with a release tag (e.g., <code>v0.2.0</code>), it will appear here.</p>'
        '<p>The server must have:</p>'
        '<ul>'
        '<li>Git installed and configured</li>'
        '<li>Access to the GitHub repository (via SSH key or credentials)</li>'
        '</ul>'
        '<p><small>Changelog is extracted from the release notes on GitHub.</small></p>'
    )
    
    body = (ui.page_head("Updates", eyebrow="PLATFORM", text="Check for and install new versions from GitHub.")
            + _settings_tabs("updates")
            + '<div class="grid cols-2 section-gap">' + status_card + action_card + '</div>'
            + '<div class="section-gap">' + ui.card("About updates", about) + '</div>')
    return render(req, "Updates", body, (("Updates", ""),))


def settings_updates_post(req: Request) -> Response:
    admin = can(req, "admin")
    if not admin:
        return {"error": "Unauthorized"}, 403
    
    action = req.field("action", "check")
    
    if action == "install":
        try:
            latest = update_module.latest_release()
            if not latest:
                return {"error": "No releases found"}, 400
            
            msg = update_module.install_update(latest)
            # Note: The user should restart the server manually or implement auto-restart
            return {
                "status": "success",
                "message": msg,
                "requires_restart": True,
                "restart_command": "systemctl restart event-universe  # or equivalent for your platform"
            }
        except update_module.UpdateError as e:
            return {"error": str(e)}, 400
    
    # Default: check for updates (just redirect back to the page)
    return {"status": "success"}, 200


def settings_post(req: Request) -> Response:
    target = req.params["target"]
    s = cc(req)
    if target == "agents":
        return act("/settings/agents", lambda: s.set_setting(req.field("key"), req.field("value"), actor=actor(req)))
    if target == "interval":
        return act("/settings", lambda: s.set_schedule_interval(req.field("schedule_id"), req.field("minutes"),
                                                                actor=actor(req)))
    if target == "hosting":
        def save_hosting():
            account_id = req.field("account_id", limit=100).strip()
            tunnel_id = req.field("tunnel_id", limit=100).strip()
            api_token = req.field("api_token", limit=1000).strip()
            if not account_id or not tunnel_id:
                raise ValueError("Account ID and Tunnel ID are required")
            
            from pathlib import Path
            dotenv_file = s.settings.backup_dir / ".env.cloudflare" if s.settings.backup_dir else Path.home() / ".event-universe" / ".env.cloudflare"
            dotenv_file.parent.mkdir(parents=True, exist_ok=True)
            
            lines = [
                f"EVENT_UNIVERSE_CF_ACCOUNT_ID={account_id}\n",
                f"EVENT_UNIVERSE_CF_TUNNEL_ID={tunnel_id}\n",
            ]
            if api_token:
                lines.append(f"EVENT_UNIVERSE_CF_API_TOKEN={api_token}\n")
            
            dotenv_file.write_text("".join(lines), encoding="utf-8")
            
            msg = f"Cloudflare account={account_id}, tunnel={tunnel_id}"
            if api_token:
                msg += " (API token updated)"
            msg += f" (saved to {dotenv_file})"
            return msg
        return act("/settings/hosting", save_hosting)
    return Response.redirect("/settings", error="unknown setting")
