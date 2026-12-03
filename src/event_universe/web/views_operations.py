"""Operations dashboard (/operations, Phase 8.4): system health, pipeline, performance, editorial production and
quotas. Every number comes from the database; load-test figures are labelled as synthetic test data."""
from __future__ import annotations

from . import ui
from .base import act, actor, can, cc, render
from .http import Request, Response
from .ui import h
from .. import ops_dashboard, recovery

TONE = {"ok": "ok", "warn": "warn", "fail": "bad"}


def _counts(data: dict) -> str:
    return ui.kv([(k, ui.num(v)) for k, v in sorted(data.items())]) if data else ui.empty("None")


def operations(req: Request) -> Response:
    s = cc(req)
    now = s.clock()
    d = ops_dashboard.build(s.conn, s.settings, now=now, loadtest_dir=s.root / "var" / "loadtests",
                            capacity_report=s.root / "var" / "capacity" / "capacity_report.json")
    sysd, pipe, perf, ed, quota = d["system"], d["pipeline"], d["performance"], d["editorial"], d["quotas"]
    rec, orch, sch = sysd["recovery"], sysd["orchestrator"], sysd["scheduler"]
    checks = ui.table(["Check", "Status", "Detail"], (
        [h(c["check"]), ui.badge(c["status"], TONE.get(c["status"])), f'<span class="small">{h(c["detail"])}</span>']
        for c in sysd["checks"]))
    last = sysd["last_successful_pipeline"]
    cycle = orch["last_cycle"]
    state = ui.kv([
        ("Overall", ui.badge(sysd["status"], TONE.get(sysd["status"]))),
        ("Scheduler", ui.badge("paused" if sch["paused"] else "healthy" if sch["healthy"] else "attention",
                               "warn" if sch["paused"] else "ok" if sch["healthy"] else "bad")
         + f' <span class="small muted">heartbeat {ui.ago(sch["heartbeat_at"], now)}</span>'),
        ("Orchestrator", ("schedule on" if orch["agents_schedule_enabled"] else "schedule off")
         + (f' · last cycle {h(cycle["state"])} {ui.ago(cycle["finished_at"], now)}' if cycle else " · no cycle yet")),
        ("Running tasks", ui.num(orch["running_tasks"])),
        ("Job queue", " ".join(f"{h(k)} {ui.num(v)}" for k, v in sorted(sysd["queue"].items())) or "empty"),
        ("Last successful pipeline", f'{h(last["workflow_type"])} {ui.ago(last["completed_at"], now)}' if last
         else "none yet"),
    ])
    recovery_rows = ui.table(["Task", "Type", "Reason", "Since", ""], (
        [f'<a href="/tasks/{h(t["task_id"])}"><code>{h(t["task_id"][:8])}</code></a>', h(t["task_type"]),
         f'<span class="small">{h(t["wait_reason"])}</span>', ui.ago(t["updated_at"], now),
         (ui.action_button(req, f'/operations/recovery/{t["task_id"]}', "Re-plan", fields={"action": "requeue",
                                                                                          "note": "re-planned after review"},
                           allowed=can(req, "editor"))
          + ui.action_button(req, f'/operations/recovery/{t["task_id"]}', "Cancel", fields={
              "action": "cancel", "note": "cancelled after review"}, allowed=can(req, "editor"),
              confirm="Cancel this interrupted task and its dependants?"))]
        for t in rec["awaiting_decision"]), empty_text="Nothing waits for a recovery decision")
    recovery_card = ui.kv([
        ("Automatic recovery", ui.badge("on" if rec["enabled"] else "off (owner decision)",
                                        "ok" if rec["enabled"] else "warn")),
        ("Expired task leases", ui.num(rec["expired_task_leases"])),
        ("Expired job leases", ui.num(rec["expired_job_leases"])),
        ("Interrupted scheduler runs", ui.num(rec["stale_runs"])),
        ("Recovery events", ui.num(len(rec["events"]))),
    ]) + recovery_rows
    errors = ui.table(["When", "Kind", "Subject", "Error"], (
        [ui.fmt_time(e["at"]), h(e["kind"]), h(e["subject"]), f'<span class="small">{h((e["error"] or "")[:200])}</span>']
        for e in sysd["errors"]), empty_text="No recorded errors")
    pipeline_card = ui.kv([
        ("Active", ui.num(pipe["active"])), ("Waiting", ui.num(pipe["waiting"])),
        ("Completed", ui.num(pipe["completed"])), ("Failed", ui.num(pipe["failed"])),
        ("Skipped (nothing to do)", ui.num(pipe["skipped"])),
        ("Tasks in retry", ui.num(pipe["tasks_in_retry"])), ("Tasks paused", ui.num(pipe["tasks_paused"])),
        ("… paused by a quota", ui.num(pipe["tasks_paused_quota"])),
        ("Tasks in exception handling", ui.num(pipe["tasks_in_exception"])),
        ("Articles on hold", ui.num(pipe["articles_on_hold"])),
    ])
    perf_card = ui.kv([
        ("Average workflow time (7 days)", f'{perf["avg_workflow_minutes"]} min'),
        ("Tasks completed 24 h / 7 days", f'{ui.num(perf["tasks_completed_24h"])} / {ui.num(perf["tasks_completed_7d"])}'),
        ("Agent runs (7 days)", ui.num(perf["runs_7d"])),
        ("Error rate", f'{perf["error_rate"] * 100:.1f} %'), ("Retry rate", f'{perf["retry_rate"] * 100:.1f} %'),
        ("Queued jobs", ui.num(perf["queue_length"])), ("Open tasks", ui.num(perf["open_tasks"])),
    ])
    loads = ui.table([("Events", "right"), "Drained", ("Sim. hours", "right"), ("Wall s", "right"),
                      ("SQL/event", "right"), ("Heap MB", "right"), ("Retries", "right"), ("Failed", "right"),
                      "Bottlenecks"], (
        [ui.num(t["events"]), ui.badge("yes" if t["drained"] else "no", "ok" if t["drained"] else "bad"),
         h(t["simulated_hours"]), h(t["wall_seconds"]), h(t["sql_per_event"]), h(t["heap_peak_mb"]),
         ui.num(t["retries"]), ui.num(t["failed_runs"]),
         f'<span class="small">{h("; ".join(t["bottlenecks"]))}</span>'] for t in perf["load_tests"]),
        empty_text="No load test reports in var/loadtests")
    eligibility = ui.table(["Site", ("Eligible", "right"), ("Articles assessed", "right")], (
        [h(e["domain"]), ui.num(e["eligible"] or 0), ui.num(e["total"])] for e in ed["eligibility"]))
    editorial_card = ui.kv([
        ("Current research dossiers", ui.num(ed["dossiers"])),
        ("Briefs", " · ".join(f"{h(k)} {ui.num(v)}" for k, v in sorted(ed["briefs"].items())) or "none"),
        ("Articles", " · ".join(f"{h(k)} {ui.num(v)}" for k, v in sorted(ed["articles"].items())) or "none"),
        ("Approved automatically", ui.num(ed["auto_approved"])), ("In exception handling", ui.num(ed["in_exception"])),
    ]) + eligibility
    quota_rows = ui.table(["Quota", "Scope", ("Limit", "right"), ("Used", "right"), ("Estimated", "right"),
                           ("Remaining", "right"), "Window", "State"], (
        [h(r["label"]), h(r["scope"]), ui.num(r["limit"]) if r["limit"] else "no limit", ui.num(r["used"]),
         ui.num(r["estimated"]), ui.num(r["remaining"]) if r["remaining"] is not None else "–", h(r["window"]),
         ui.badge("exceeded", "bad") if r["exceeded"] else ui.badge("ok", "ok")] for r in quota["rows"]))
    ai = quota["ai_budget"]
    quota_head = ui.kv([
        ("Enforcement", ui.badge("on" if quota["enforced"] else "off (owner decision)",
                                 "ok" if quota["enforced"] else "warn")),
        ("Exceeded now", ui.num(len(quota["exceeded"]))),
        ("AI budget", ui.badge("agent AI calls not authorized" if not ai["authorized"] else "AUTHORIZED",
                               "ok" if not ai["authorized"] else "bad") + " · no spend, no transactions"),
    ])
    body = (ui.page_head("Operations", eyebrow="OPERATIONS",
                         text="Operational readiness of the autonomous pipeline. Figures come from this database; "
                              "load-test rows are synthetic test data.")
            + '<div class="grid cols-2">' + ui.card("System health", state) + ui.card("Recovery", recovery_card) + "</div>"
            + '<div class="section-gap">' + ui.card("Health checks", checks, flush=True) + "</div>"
            + '<div class="section-gap">' + ui.card("Latest errors", errors, flush=True) + "</div>"
            + '<div class="grid cols-3 section-gap">' + ui.card("Pipeline", pipeline_card)
            + ui.card("Performance", perf_card) + ui.card("Editorial production", editorial_card) + "</div>"
            + '<div class="section-gap">' + ui.card("Latest load tests", loads, flush=True,
                                                    sub="SYNTHETIC TEST DATA — isolated databases, not production")
            + "</div>"
            + '<div class="section-gap">' + ui.card("Quotas", quota_head + quota_rows, flush=True) + "</div>"
            + _capacity(d["capacity"])
            + _readiness(req, ops_dashboard.readiness_view(s.conn, s.settings, now=now, root=s.root), now))
    return render(req, "Operations", body, (("Operations", ""),))


STATE_TONE = {"active": "ok", "disabled": "warn", "recommended": "info", "simulated": "info"}
CHECK_TONE = {"ready": "ok", "not_ready": "bad", "owner_decision": "warn", "external_setup": "warn",
              "not_yet_relevant": None}


def _readiness(req: Request, r: dict, now) -> str:
    """Phase 8.6 readiness: every figure says whether it is active, recommended, simulated or disabled."""
    features = ui.table(["Function", "State", "Note"], (
        [h(name), ui.badge(state.upper(), STATE_TONE.get(state)), f'<span class="small">{h(note)}</span>']
        for name, state, note in r["features"]))
    checklist = ui.table(["Item", "Status", "Detail", "Evidence"], (
        [h(c["item"]), ui.badge(c["label"], CHECK_TONE.get(c["status"])), f'<span class="small">{h(c["detail"])}</span>',
         f'<span class="small">{h(", ".join(c["documents"] + ([c["evidence"]] if c["evidence"] else [])))}</span>']
        for c in r["checklist"]))
    review = r["review"]
    review_card = ui.kv([
        ("Last pass", f'{h(review["mode"])} · {ui.num(review["processed"])} event(s) · '
                      f'{"complete" if review["complete"] else "interrupted, resumes at the next run"}'),
        ("Finished", ui.ago(review.get("finished_at"), now) if review.get("finished_at") else "–"),
        ("Date conflicts (pairs)", ui.num(review["date_conflicts"])),
    ]) if review else ui.empty("No review checkpoint yet; the first daily operations review creates it")
    img = r["images"]
    sim_rows = ui.table(["Cap per day", ("Created", "right"), ("Queued (events)", "right"),
                         ("Events ≤ 7 days without image work", "right"), ("Articles without", "right"),
                         "Per site"], (
        [h(k), ui.num(v["requests_created"]), ui.num(v["deferrals_recorded"]),
         ui.num(v["events_within_7_days_without_coverage"]), ui.num(v["articles_without_image_coverage"]),
         f'<span class="small">{h(", ".join(f"{s} {n}" for s, n in v["requests_by_site"].items()))}</span>']
        for k, v in ((img["simulation"] or {}).get("runs") or {}).items()), empty_text="No image-cap simulation")
    image_card = ui.kv([
        ("Cap", ui.badge("ACTIVE" if img["enforced"] and img["daily_cap"] else "NOT ACTIVE",
                         "ok" if img["enforced"] and img["daily_cap"] else "warn")
         + f' configured {ui.num(img["daily_cap"]) if img["daily_cap"] else "no limit"}'),
        ("Requests created (24 h)", ui.num(img["created_24h"])),
        ("Needs queued for a later window", ui.num(img["queued_needs"])),
        ("Deferrals (7 days)", ui.num(img["deferrals_7d"])),
    ]) + sim_rows
    alerts = r["alerts"]
    active_rows = ui.table(["Severity", "Alert", "Since", "Seen", ""], (
        [ui.badge(a["severity"], {"critical": "bad", "warning": "warn"}.get(a["severity"])),
         f'{h(a["message"])} <span class="small muted"><code>{h(a["alert_key"])}</code></span>',
         ui.ago(a["first_seen_at"], now), ui.num(a["occurrences"]),
         "acknowledged" if a["acknowledged"] else ui.action_button(
             req, f'/operations/alerts/{a["alert_key"]}/ack', "Acknowledge", fields={"note": "seen"},
             allowed=can(req, "editor"))] for a in alerts["active"]), empty_text="No active alerts")
    history = ui.table(["Queued", "Severity", "Alert", "Delivery", ("Attempts", "right"), "Reminder"], (
        [ui.fmt_time(n["created_at"]), h(n["severity"]), h(n["alert_key"]),
         ui.badge(n["state"], {"succeeded": "ok", "failed": "bad"}.get(n["state"], "warn"))
         + (f' <span class="small">{h(n["last_error"])}</span>' if n["last_error"] else ""),
         ui.num(n["attempts"]), ui.num(n["reminder"])] for n in alerts["history"]),
        empty_text="No notifications yet")
    channels = ui.kv([("Active channels", h(", ".join(alerts["channels"]["active"]))),
                      ("Disabled channels", h("; ".join(f"{k}: {v}" for k, v in alerts["channels"]["disabled"].items())))])
    p = r["profiles"]
    names = list(p["profiles"])
    compare = ui.table(["Setting"] + [(p["profiles"][n]["label"] + (" (recommended start)" if n == p["recommended_start"]
                                                                   else ""), "right") for n in names] +
                       [("Active", "right"), "Why"], (
        [h(row["key"])] + [ui.num(row["values"][n]) if row["values"][n] is not None else "–" for n in names]
        + [ui.num(p["active"]["settings"].get(row["key"], p["active"].get(row["key"])))
           if row["kind"] != "quotas" else "not active", f'<span class="small">{h(row["reason"])}</span>']
        for row in p["compare"]))
    previews = ui.table(["Switch to (preview)", ("New events/day", "right"), ("Backlog absorbed in", "right"),
                         "Settings that would change"], (
        [h(p["profiles"][n]["label"]),
         f'{ui.num(v["new_events_per_day"]["active"])} → {ui.num(v["new_events_per_day"]["profile"])}',
         f'{v["queue_delay_hours"]["active"]} h → {v["queue_delay_hours"]["profile"]} h',
         f'<span class="small">{h(_changes(v["changes"]))}</span>']
        for n, v in p["previews"].items()))
    qs = r["quota_simulation"]
    if qs:
        enforced = qs["runs"]["enforced"]
        quota_sim = ui.kv([
            ("Profile / period", f'{h(qs["profile"])} (version {h(qs["version"])}), {qs["days"]} simulated days, '
                                 f'{ui.num(qs["events"])} events ({h(qs["scenario"])})'),
            ("Quotas that would have paused work", h("; ".join(
                f'{k}: first {v["first_at"]}, {v["workflows_paused"]} workflow(s)'
                for k, v in enforced["quotas_exceeded"].items()) or "none")),
            ("Tasks paused / still paused / continued", f'{ui.num(enforced["tasks_paused"])} / '
                                                       f'{ui.num(enforced["tasks_still_paused_at_end"])} / '
                                                       f'{ui.num(enforced["tasks_continued"])}'),
            ("Articles postponed", ui.num(len(enforced["articles_postponed"]))),
            ("Image needs queued", ui.num(enforced["image_needs_queued"])),
            ("Sites affected", h(", ".join(enforced["sites_affected"]) or "none")),
        ])
    else:
        quota_sim = ui.empty("No quota enforcement simulation in var/capacity")
    rec, drill = r["recovery"], r["recovery"]["drill"]
    recovery_card = ui.kv([
        ("Recovery", ui.badge("ON" if rec["enabled"] else "DISABLED — requires explicit activation",
                              "ok" if rec["enabled"] else "warn")),
        ("Last drill (synthetic copy)", ui.badge("passed" if drill and drill.get("passed") else "not run",
                                                 "ok" if drill and drill.get("passed") else "warn")),
        ("Tasks lost in the drill", ui.num(len(drill["steps"]["5_no_task_lost"]["missing"])) if drill else "–"),
        ("Procedure", "docs/RECOVERY_ACTIVATION.md"),
    ])
    b = r["backup"]
    backup_card = ui.kv([
        ("Backups in folder", f'{ui.num(b["count"])} <span class="small muted">{h(b["folder"])}</span>'),
        ("Newest", f'{h(b["latest"]["file"])} {ui.ago(b["latest"]["created_at"], now) if b["latest"]["created_at"] else ""}'
         if b["latest"] else ui.badge("none", "bad")),
        ("Restore tested", ui.badge("yes (drill)" if drill and drill.get("passed") else "no",
                                    "ok" if drill and drill.get("passed") else "warn")),
    ])
    return ('<div class="section-gap">' + ui.card("Production readiness checklist", checklist, flush=True,
                                                  sub="No item is marked ready without documented evidence") + "</div>"
            + '<div class="section-gap">' + ui.card("Functions and their state", features, flush=True,
                                                    sub="ACTIVE · DISABLED (needs explicit activation) · "
                                                        "RECOMMENDED (not active) · SIMULATED") + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Operational review (incremental)", review_card)
            + ui.card("Recovery readiness", recovery_card) + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Backup readiness", backup_card)
            + ui.card("Alert channels", channels) + "</div>"
            + '<div class="section-gap">' + ui.card("Active alerts", active_rows, flush=True) + "</div>"
            + '<div class="section-gap">' + ui.card("Notification history", history, flush=True,
                                                    sub="Local delivery only (log and file outbox)") + "</div>"
            + '<div class="section-gap">' + ui.card("Image request quotas", image_card, flush=True,
                                                    sub="Simulation rows are SYNTHETIC TEST DATA") + "</div>"
            + '<div class="section-gap">' + ui.card(f'Operating profiles — version {h(p["version"])}', compare,
                                                    flush=True, sub="PROPOSALS — not active. Quotas are "
                                                                    "not active in this installation.") + "</div>"
            + '<div class="section-gap">' + ui.card("Profile switch preview", previews, flush=True,
                                                    sub="SIMULATED — modelled from today's backlog; nothing is "
                                                        "applied") + "</div>"
            + '<div class="section-gap">' + ui.card("Quota enforcement — seven-day simulation", quota_sim,
                                                    sub="SIMULATED on a synthetic database; nothing is enforced "
                                                        "here") + "</div>")


def _changes(changes: dict) -> str:
    return ", ".join(f"{key} {c['active']}→{c['profile']}" for key, c in changes.items()) or "none"


def alert_ack(req: Request) -> Response:
    from .. import notifications
    key = req.params["alert_key"]
    s = cc(req)
    return act("/operations", lambda: "Alert acknowledged: " + notifications.acknowledge(
        s.conn, key, actor=actor(req), note=req.field("note", limit=300), now=s.clock())["alert_key"])


def _capacity(cap: dict) -> str:
    """Actual, active, recommended and simulated figures in separate, labelled cards."""
    act_, active, sim = cap["actual"], cap["active"], cap["simulated"]
    actual_card = ui.kv([
        ("Agent cycles (24 h)", f'{ui.num(act_["cycles_24h"])} · at batch limit {ui.num(act_["cycles_at_batch_limit_24h"])}'),
        ("Tasks executed (24 h)", ui.num(act_["tasks_executed_24h"])),
        ("Capacity utilisation (24 h)", f'{act_["utilisation_24h"] * 100:.1f} %'),
        ("Events waiting for intake", ui.num(act_["notifications_waiting"])),
        ("Open tasks", ui.num(act_["open_tasks"])),
        ("Backlog", f'{act_["days_of_backlog"]} days of task capacity' if act_["days_of_backlog"] is not None
         else "–"),
        ("Bottlenecks", h("; ".join(act_["bottlenecks"])) or "none measured"),
    ]) + ui.table(["Agent", ("Runs 7 d", "right"), ("Failed", "right"), ("Retries", "right"),
                   ("Tool calls/run", "right"), ("Avg s", "right")], (
        [h(a["agent_id"]), ui.num(a["runs"]), ui.num(a["failed"] or 0), ui.num(a["retries"] or 0),
         h(a["tool_calls_per_run"]), h(a["avg_seconds"])] for a in act_["per_agent_7d"]),
        empty_text="No agent runs in the last 7 days")
    model = active["model"]
    active_card = ui.kv([
        ("Tasks per cycle", ui.num(active["settings"].get("max_tasks_per_batch", 0))),
        ("New workflows per cycle", ui.num(active["settings"].get("max_new_workflows_per_cycle", 0))),
        ("Agent cycle", f'every {active["agent_cycle_minutes"]} min'),
        ("Stories per week (cap)", ui.num(active["settings"].get("max_selected_opportunities_per_week", 0))),
        ("Task capacity", f'{ui.num(model["task_capacity_per_day"])}/day (modelled)'),
        ("New events absorbed", f'{ui.num(model["new_events_per_day"])}/day (modelled, limited by '
                                f'{h(model["binding_limit"])})'),
    ])
    profiles = ui.table(["Profile", ("Tasks/cycle", "right"), ("New wf/cycle", "right"), ("Cycle min", "right"),
                         ("Events/day", "right"), ("Articles/week", "right"), ("Workflows/day", "right"),
                         "Purpose"], (
        [h(p["label"]), ui.num(p["settings"]["max_tasks_per_batch"]),
         ui.num(p["settings"]["max_new_workflows_per_cycle"]), ui.num(p["agent_cycle_minutes"]),
         ui.num(p["model"]["new_events_per_day"]), ui.num(p["quotas"]["quota_articles_per_week"]),
         ui.num(p["quotas"]["quota_pipeline_runs_per_day"]), f'<span class="small">{h(p["purpose"])}</span>']
        for p in cap["recommended"].values()))
    what_if = ui.table(["Profile", "Quota", "Scope", ("Limit", "right"), ("Used", "right")], (
        [h(cap["recommended"][name]["label"]), h(r["label"]), h(r["scope"]), ui.num(r["limit"]), ui.num(r["used"])]
        for name, rows in cap["quota_what_if"].items() for r in rows),
        empty_text="No proposed quota would be exceeded by the actual usage")
    runs = (sim or {}).get("runs", {})
    sim_rows = ui.table(["Run", ("Events", "right"), "Drained", ("Sim. h", "right"), ("Tasks", "right"),
                         ("Tool calls", "right"), ("Retry %", "right"), ("Fail %", "right"),
                         ("Peak open tasks", "right"), ("Wall s", "right")], (
        [h(k), ui.num(r["events"]), ui.badge("yes" if r["drained"] else "no", "ok" if r["drained"] else "bad"),
         h(r["simulated_hours"]), ui.num(r["tasks_created"]), ui.num(r["tool_calls"]),
         f'{(r["retry_rate"] or 0) * 100:.2f}', f'{(r["failure_rate"] or 0) * 100:.2f}',
         ui.num(r["queue_max_open_tasks"]), h(r["wall_seconds"])]
        for k, r in sorted(runs.items(), key=lambda kv: (kv[1]["events"], kv[0]))),
        empty_text="No capacity report in var/capacity")
    return ('<div class="grid cols-2 section-gap">'
            + ui.card("Capacity — actual (this database)", actual_card, sub="MEASURED in this installation")
            + ui.card("Capacity — active limits", active_card, sub="ACTIVE settings; capacity is modelled from them")
            + "</div>"
            + '<div class="section-gap">' + ui.card("Recommended operating profiles", profiles, flush=True,
                                                    sub="PROPOSALS — not active; an owner decision") + "</div>"
            + '<div class="section-gap">' + ui.card("Simulated quota exceedances", what_if, flush=True,
                                                    sub="WHAT-IF on the actual usage against the proposed quotas; "
                                                        "nothing is enforced") + "</div>"
            + '<div class="section-gap">' + ui.card("Capacity scenarios", sim_rows, flush=True,
                                                    sub="SYNTHETIC TEST DATA — isolated simulations, not production")
            + "</div>")


def recovery_post(req: Request) -> Response:
    task_id = req.params["task_id"]
    s = cc(req)
    return act("/operations", lambda: "Recovery decision recorded: " + recovery.resolve(
        s.conn, task_id, req.field("action", limit=20), actor=actor(req), note=req.field("note", limit=500),
        now=s.clock()))
