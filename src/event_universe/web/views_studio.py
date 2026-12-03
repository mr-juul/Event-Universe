"""Control Center → Editorial Studio: the whole production line in one place.

Dashboard, per-article workflow trace, research dossiers, discovery, trends, planning (briefs), image research,
distribution and the list of concrete human exceptions. Ordinary articles are approved automatically by the
Editor-in-Chief; nothing here adds a manual approval step. Viewers can look; editors run deterministic steps,
decide image rights and briefs, and add comments or local variants. Nothing is published."""
from __future__ import annotations

import json
from datetime import timedelta

from . import ui
from .base import act, actor, can, cc, render
from .http import HTTPError, Request, Response
from .ui import h
from ..agents.editorial import ContentStore
from ..intelligence import discovery, distribution as content_distribution, pipeline, production
from ..intelligence.dossiers import STATUSES as FACT_STATUSES, Dossiers, compute as compute_dossier
from ..intelligence.image_research import ImageResearch
from ..intelligence.planning import Planner
from ..intelligence.trends import Trends

TONE = {"done": "ok", "running": "info", "waiting": "", "attention": "warn", "held": "warn", "stopped": "bad",
        "not_applicable": "", "confirmed": "ok", "partial": "warn", "unknown": "", "conflicting": "bad",
        "stale": "warn", "approved": "ok", "proposed": "", "in_production": "info", "produced": "ok",
        "merged": "", "rejected": "bad", "eligible": "ok", "active": "ok", "expired": "", "used": "info",
        "open": "warn", "candidates": "warn", "in_review": "warn", "resolved": "ok", "rights_review": "warn",
        "attached": "ok", "unresolved": "warn", "revision_requested": "info"}


def _badge(value: str, text: str | None = None) -> str:
    return ui.badge(value, TONE.get(value, "bad" if str(value).startswith("blocked") else ""),
                    text=text or str(value).replace("_", " "))


def _tabs(active: str) -> str:
    return ui.tabs([(label, href, key == active) for key, label, href in (
        ("dash", "Production line", "/studio"), ("dossiers", "Dossiers", "/studio/dossiers"),
        ("discovery", "Discovery", "/studio/discovery"), ("trends", "Trends", "/studio/trends"),
        ("plan", "Planning", "/studio/plan"), ("images", "Image research", "/studio/images"),
        ("distribution", "Distribution", "/studio/distribution"), ("exceptions", "Exceptions", "/studio/exceptions"),
        ("ai", "AI readiness", "/studio/ai"))])


def _page(req: Request, title: str, tab: str, body: str, crumbs: tuple = ()) -> Response:
    return render(req, title, ui.page_head(title, eyebrow="Editorial Studio") + _tabs(tab) + ui.notices(req) + body,
                  crumbs=(("Editorial Studio", "/studio"),) + crumbs)


def _today(req: Request):
    return cc(req).clock().astimezone().date()


# -- dashboard and article trace --------------------------------------------------------------------------------------

def dashboard(req: Request) -> Response:
    conn = cc(req).conn
    d = pipeline.dashboard(conn, now=cc(req).clock())
    metrics = "".join(ui.metric(t, d[k], icon, href=href) for t, k, icon, href in (
        ("New events (7 days)", "new_events", "events", "/studio/discovery"),
        ("Events under research", "under_research", "research", "/tasks?type=verify_event"),
        ("Research dossiers", "dossiers", "source", "/studio/dossiers"),
        ("Dossiers needing attention", "dossiers_attention", "alert", "/studio/dossiers?attention=1"),
        ("Trends", "trends", "activity", "/studio/trends"), ("Article ideas", "ideas", "spark", "/studio/plan"),
        ("Articles in production", "in_production", "draft", "/drafts?status=in_review"),
        ("Approved automatically", "auto_approved", "check", "/published"),
        ("On hold", "on_hold", "alert", "/studio/exceptions"), ("Revisions", "revisions", "editorial", ""),
        ("Image candidates", "image_candidates", "image", "/studio/images"),
        ("Rights review", "rights_review", "rights", "/studio/images?status=in_review"),
        ("Eligible site pairs", "eligible_pairs", "sites", "/studio/distribution")))
    rows = pipeline.pipeline_rows(conn, today=_today(req), limit=60)
    table = ui.table(["Article", "Status", "Current stage", "Responsible", "Next step"], [
        (ui.title_cell(f"/studio/article/{r['content_id']}", r["headline"] or "(no draft yet)"), _badge(r["status"]),
         _badge(r["stage_status"], r["stage"]), h(r["agent"]), h(r["next_step"])) for r in rows],
        empty_text="No articles yet")
    schedules = ui.table(["Step", "Schedule", "Next run", "Last job"], [
        (h(s["label"]), _badge("active" if s["enabled"] and not s["scheduler_paused"] else "paused",
                               "on" if s["enabled"] and not s["scheduler_paused"] else "paused"),
         ui.fmt_time(s["next_run_at"]),
         h(f"{s['last_job']['state']}" + (f": {s['last_job']['error'][:80]}" if s["last_job"] and
                                           s["last_job"]["error"] else "")) if s["last_job"] else "—")
        for s in pipeline.schedule_overview(conn)], empty_text="No editorial schedules",
        empty_hint="Run `python -m event_universe pipeline schedules` to create them.")
    stages = "".join(f'<li><strong>{h(label)}</strong><span class="muted small"> · {h(agent)}</span></li>'
                     for _, label, agent in pipeline.STAGES)
    body = (f'<div class="grid metrics">{metrics}</div>'
            + ui.card("Production line", table, flush=True, sub="Every stage is derived from the records the "
                      "mandatory steps write; no stage can be skipped.")
            + f'<div class="grid cols-2">{ui.card("Stages", f"<ol class=stage-list>{stages}</ol>")}'
            + ui.card("Schedules", schedules, flush=True, sub="Pause all scheduling under Operations → Scheduler; "
                      "pause agents under Agents.") + "</div>")
    return _page(req, "Production line", "dash", body)


def article(req: Request) -> Response:
    content_id = req.params["content_id"]
    conn = cc(req).conn
    try:
        trace = pipeline.article_trace(conn, content_id, today=_today(req))
    except ValueError:
        raise HTTPError(404) from None
    steps = []
    for s in trace["stages"]:
        tasks = "".join(
            f'<div class="small">{h(t["type"])} · {h(t["agent"])} · {_badge(t["status"])} · attempt '
            f'{t["attempts"]}/{t["max_attempts"]}' + (f' · <span class="bad">{h(t["error"][:160])}</span>' if t["error"]
                                                       else "") + (f' · waiting: {h(t["wait_reason"])}' if t["wait_reason"]
                                                                   else "")
            + (f' · depends on {len(t["depends_on"])}' if t["depends_on"] else "") + "</div>" for t in s.get("tasks", []))
        holds = "".join(f'<div class="small warn">{h(r["code"])}: {h(r.get("detail", ""))}</div>'
                        for r in s.get("hold_reasons", []))
        steps.append((f"<strong>{h(s['label'])}</strong>", _badge(s["status"]), h(s["agent"]),
                      h(s["detail"]) + tasks + holds))
    history = production.revision_history(conn, content_id)
    hist = ui.table(["Rev.", "Headline", "Reason", "Sources", "Decisions / comments"], [
        (str(r["revision"]), h(r["headline"]), h(r["change_note"]) + f'<div class="small muted">{h(r["generation"])} · '
         f'{h(r["author_agent"])} · {ui.fmt_time(r["created_at"])}</div>',
         h(f"+{len(r['sources_added'])} / -{len(r['sources_removed'])}"),
         "".join(f'<div class="small">{_badge(d["status"])} {h(d["mode"])} '
                 + h("; ".join(x["code"] for x in d["reasons"])) + "</div>" for d in r["decisions"])
         + "".join(f'<div class="small">{h(c["kind"])} · {h(c["author"])}: {h(c["body"][:200])}</div>'
                   for c in r["comments"])) for r in history], empty_text="No revisions")
    variants = content_distribution.variants(conn, content_id)
    variant_html = ui.table(["Site", "Angle", "Headline", "Status"], [
        (h(v["domain"]), h(v["angle"]), h(v["headline"]), _badge(v["status"])) for v in variants],
        empty_text="No local variants", empty_hint="One central article serves every eligible site.")
    forms = ""
    if can(req, "editor"):
        sites = [(r["site_id"], r["domain"]) for r in conn.execute("SELECT site_id, domain FROM sites ORDER BY domain")]
        forms = (ui.card("Editorial comment", ui.post_form(req, f"/studio/article/{content_id}/comment", (
            ui.field("body", "Comment", kind="textarea", required=True) + ui.button("Add comment", icon_name="check")),
            cls="stack"), sub="Comments are append-only and never change the article.")
                 + ui.card("Local variant", ui.post_form(req, f"/studio/article/{content_id}/variant", (
                     ui.select("site_id", "Site", sites, blank=None) + ui.field("angle", "Local angle", required=True)
                     + ui.field("headline", "Local headline", required=True)
                     + ui.field("introduction", "Local introduction", kind="textarea", required=True)
                     + ui.field("reason", "Why this site needs its own angle", required=True)
                     + ui.button("Save variant", icon_name="sites")), cls="stack"),
                     sub="Shared facts: the variant may not add dates, times or numbers the central article lacks."))
    body = (ui.card("Workflow", ui.kv([
        ("Status", _badge(trace["status"])), ("Current stage", h(trace["current"])),
        ("Next step", h(trace["next_step"])),
        ("Workflow", ui.link(f"/workflows/{trace['workflow']['workflow_id']}", trace["workflow"]["status"])
         if trace["workflow"] else "—"), ("Draft", ui.link(f"/drafts/{content_id}", "open draft"))]))
        + ui.card("Stages", ui.table(["Stage", "Status", "Responsible", "Detail, tasks, errors, retries"], steps),
                  flush=True)
        + ui.card("Revisions", hist, flush=True, sub="Every revision is kept with its reason and source changes.")
        + ui.card("Local variants", variant_html, flush=True) + forms)
    return _page(req, trace["headline"] or "Article", "dash", body, ((trace["headline"][:40] or content_id, ""),))


def comment_post(req: Request) -> Response:
    content_id = req.params["content_id"]
    return act(f"/studio/article/{content_id}", lambda: (production.add_comment(
        cc(req).conn, content_id, author=actor(req), body=req.field("body", limit=4000), now=cc(req).clock(),
        revision=ContentStore(cc(req).conn).get(content_id)["current_revision"]), "Comment added.")[1])


def variant_post(req: Request) -> Response:
    content_id = req.params["content_id"]

    def run() -> str:
        content_distribution.add_variant(
            cc(req).conn, content_id, req.field("site_id", limit=80), angle=req.field("angle", limit=300),
            headline=req.field("headline", limit=150), introduction=req.field("introduction", limit=600),
            reason=req.field("reason", limit=500), actor=actor(req), clock=cc(req).clock)
        content_distribution.compute(cc(req).conn, content_id, today=_today(req), clock=cc(req).clock)
        return "Local variant saved; the central article and its facts are unchanged."
    return act(f"/studio/article/{content_id}", run)


# -- dossiers and discovery -------------------------------------------------------------------------------------------

def dossiers(req: Request) -> Response:
    conn = cc(req).conn
    attention = req.arg("attention") == "1"
    rows = [dict(r) for r in conn.execute(
        "SELECT d.event_id, d.version, d.confidence, d.confidence_reason, d.facts_json, d.created_at, e.start_date, "
        "COALESCE(e.display_title, e.canonical_title) AS title FROM research_dossiers d JOIN events e ON e.event_id = "
        "d.event_id WHERE d.status = 'current' AND e.start_date >= ? ORDER BY e.start_date LIMIT 300",
        (_today(req).isoformat(),))]
    out = []
    for r in rows:
        facts = json.loads(r["facts_json"])
        flags = [f for f, v in facts.items() if v["status"] in ("conflicting", "stale")]
        if attention and not flags:
            continue
        counts = {}
        for v in facts.values():
            counts[v["status"]] = counts.get(v["status"], 0) + 1
        out.append((ui.title_cell(f"/studio/dossier/{r['event_id']}", r["title"], ui.fmt_date(r["start_date"])),
                    f"v{r['version']}", f"{r['confidence']:.2f}",
                    " ".join(_badge(k, f"{FACT_STATUSES[k]} {n}") for k, n in sorted(counts.items())),
                    h(r["confidence_reason"][:160])))
    actions = ui.action_button(req, "/studio/dossiers/refresh", "Refresh upcoming dossiers", icon_name="research",
                               allowed=can(req, "editor"))
    body = ui.card("Research dossiers", ui.table(["Event", "Version", "Confidence", "Facts", "Reasoning"], out,
                                                 empty_text="No dossiers yet",
                                                 empty_hint="Dossiers are built after research and by the schedule."),
                   flush=True, actions=actions)
    return _page(req, "Research dossiers", "dossiers", body)


def dossier(req: Request) -> Response:
    event_id = req.params["event_id"]
    conn = cc(req).conn
    store = Dossiers(conn, clock=cc(req).clock)
    current = store.current(event_id)
    try:
        live = compute_dossier(conn, event_id)
    except ValueError:
        raise HTTPError(404) from None
    shown = current or {**live, "version": 0, "changes": {"since_previous": [], "since_research":
                                                           live["changes_since_research"]}}
    facts = ui.table(["Fact", "Status", "Value", "Sources", "Basis"], [
        (h(v["label"]), _badge(v["status"], v["status_label"]),
         h(", ".join(v["value"]) if isinstance(v["value"], list) else v["value"] if v["value"] is not None else "—"),
         "".join(f'<div class="small">{_source(s)}</div>' for s in v["sources"]) or "—", h(v["basis"]))
        for v in shown["facts"].values()])
    sources = ui.table(["Ref", "Kind", "Publisher", "Observed", "Excerpt"], [
        (h(s["ref"]), h(s["kind"]), ui.ext_link(s["url"], s.get("publisher") or s["url"]) if s.get("url")
         else h(s.get("publisher")), ui.fmt_time(s.get("observed_at")), h((s.get("excerpt") or "")[:160]))
        for s in shown["sources"]], empty_text="No sources")
    changes = shown["changes"]
    change_rows = [(h(c["field"]), h(str(c.get("from"))), h(str(c.get("to"))), h(c.get("status_to", "") or c.get("at", "")))
                   for c in changes.get("since_previous", []) + changes.get("since_research", [])]
    versions = ui.table(["Version", "Confidence", "Created"], [
        (f"v{v['version']}" + (" (current)" if v["status"] == "current" else ""), f"{v['confidence']:.2f}",
         ui.fmt_time(v["created_at"])) for v in store.history(event_id)], empty_text="Not stored yet")
    compare = ui.table(["Source", "Kind", "Trust", "Start", "Venue", "Ticket", "Price"], [
        (h(r["source"]), h(r["kind"]), str(r["trust_rank"]), h(r["start"]), h(r["venue"]), h(r["ticket_url"] or ""),
         h(r["price"] or "")) for r in discovery.compare_sources(conn, event_id)], empty_text="No source records")
    actions = ui.action_button(req, f"/studio/dossier/{event_id}/refresh", "Refresh dossier", icon_name="research",
                               allowed=can(req, "editor"))
    body = (ui.card(shown["identity"]["title"], ui.kv([
        ("Confidence", f"{shown['confidence']:.2f} – {h(shown['confidence_reason'])}"),
        ("Official source", ui.ext_link(live["official_source"]["url"]) if live["official_source"] else "none"),
        ("Researched", ui.fmt_time(shown.get("researched_at"))), ("Version", str(shown["version"])),
        ("Event", ui.link(f"/events/{event_id}", "open event record"))]), actions=actions,
        sub="A fact is only confirmed with official documentation; missing values stay unknown.")
        + ui.card("Facts", facts, flush=True) + ui.card("Sources", sources, flush=True)
        + ui.card("Sources side by side", compare, flush=True)
        + ui.card("Changes", ui.table(["Field", "From", "To", "Status / when"], change_rows,
                                      empty_text="No changes recorded"), flush=True)
        + ui.card("Versions", versions, flush=True))
    return _page(req, "Research dossier", "dossiers", body, ((shown["identity"]["title"][:40], ""),))


def _source(s) -> str:
    if isinstance(s, dict):
        return ui.ext_link(s["url"], s.get("publisher") or s["url"]) if s.get("url") else h(s.get("ref") or "")
    return h(s)


def dossier_refresh(req: Request) -> Response:
    event_id = req.params["event_id"]
    return act(f"/studio/dossier/{event_id}", lambda: "New dossier version stored." if Dossiers(
        cc(req).conn, clock=cc(req).clock).refresh(event_id, actor=actor(req))[1] else "No change since the last version.")


def dossiers_refresh(req: Request) -> Response:
    return act("/studio/dossiers", lambda: "Refreshed: {events} events, {new_versions} new versions.".format(
        **Dossiers(cc(req).conn, clock=cc(req).clock).refresh_upcoming(today=_today(req).isoformat(), actor=actor(req))))


def discovery_page(req: Request) -> Response:
    conn = cc(req).conn
    days = req.int_arg("days", 7, 1, 90)
    data = discovery.report(conn, since=(cc(req).clock() - timedelta(days=days)).isoformat(timespec="seconds"))
    new = ui.table(["Event", "Date", "Venue", "Source", "Sources"], [
        (ui.title_cell(f"/studio/dossier/{e['event_id']}", e["title"]), ui.fmt_date(e["start_date"]), h(e["venue_name"]),
         h(e["primary_source_id"]), str(e["sources"])) for e in data["new_events"]], empty_text="No new events")
    changes = ui.table(["Event", "What changed", "Source", "When"], [
        (ui.title_cell(f"/studio/dossier/{c['event_id']}", c["title"]), " ".join(_badge("attention", k) for k in c["kinds"]),
         h(c["source"] or "person"), ui.fmt_time(c["at"])) for c in data["changes"]], empty_text="No material changes")
    dups = ui.table(["Event", "Possible duplicate of", "Score", "Reason"], [
        (ui.link(f"/events/{d['event_id']}", d["event_id"][:8]), ui.link(f"/events/{d['possible_duplicate_of']}",
                                                                       d["possible_duplicate_of"][:8]),
         f"{d['score']:.2f}", h(d["reason"])) for d in data["duplicates"]], empty_text="No open duplicate candidates")
    sources = ui.table(["Source", "Kind", "Trust rank", "Events", "Last run"], [
        (h(s["name"]), h(s["kind"]), str(s["trust_rank"]), str(s["events"]),
         h(f"{s['last_run']['status']} {s['last_run']['started_at'][:16]}") if s["last_run"] else "—")
        for s in data["sources"]])
    body = (f'<p class="muted">Last {days} days. Discovery runs only on approved sources under their existing access '
            "policies (scheduled ingestion); nothing is scraped from here.</p>"
            + ui.card(f"New events ({data['counts']['new']})", new, flush=True)
            + ui.card(f"Changes ({data['counts']['changed']}), cancellations ({data['counts']['cancelled']})", changes,
                      flush=True) + ui.card("Duplicates", dups, flush=True)
            + ui.card("Sources and credibility", sources, flush=True))
    return _page(req, "Event discovery", "discovery", body)


# -- trends and planning ----------------------------------------------------------------------------------------------

def trends(req: Request) -> Response:
    status = req.arg("status") or "active"
    items = Trends(cc(req).conn, clock=cc(req).clock).list(status=status)
    rows = [(f"<strong>{h(f['title'])}</strong><div class='small muted'>{h(f['description'])}</div>",
             h(f["scope"]) + (f" · {h(f['region'])}" if f["region"] else ""),
             h(f"{f['period_start']} – {f['period_end']}"), str(f["observations"]), f"{f['priority']:.2f}",
             h(f["angle"]), f"{len(f['source_refs'])} sources") for f in items]
    actions = (ui.action_button(req, "/studio/trends/scan", "Scan now", icon_name="activity", allowed=can(req, "editor"))
               + ui.action_button(req, "/studio/plan/run", "Plan briefs", icon_name="spark", allowed=can(req, "editor")))
    body = ui.card("Trend findings", ui.table(["Finding", "Scope", "Period", "Events", "Priority", "Angle", "Evidence"],
                                              rows, empty_text="No findings",
                                              empty_hint="A finding needs at least two counted observations."),
                   flush=True, actions=actions, sub="Counted patterns with their events and sources; no popularity is "
                                                     "assumed and a single observation is never a trend.")
    return _page(req, "Trend intelligence", "trends", body)


def trends_scan(req: Request) -> Response:
    return act("/studio/trends", lambda: "Scan: {created} new, {updated} updated, {expired} expired.".format(
        **Trends(cc(req).conn, clock=cc(req).clock).scan(today=_today(req), actor=actor(req))))


def plan(req: Request) -> Response:
    status = req.arg("status")
    briefs = Planner(cc(req).conn, clock=cc(req).clock).list(status=status)
    rows = [(ui.title_cell(f"/studio/brief/{b['brief_id']}", b["title_idea"], h(b["angle"][:120])), h(b["format_label"]),
             _badge(b["status"]), f"{b['editorial_value']:.2f}", f"{b['priority']:.2f}",
             h(", ".join(s["domain"] for s in b["suggested_sites"]) or "—"), h(b["similarity"]["verdict"]))
            for b in briefs]
    filters = ui.filter_bar(req, ui.select("status", "Status", [(s, s) for s in ("proposed", "approved", "in_production",
                                                                               "produced", "merged", "rejected")],
                                           status))
    actions = ui.action_button(req, "/studio/plan/run", "Plan from trends", icon_name="spark", allowed=can(req, "editor"))
    body = filters + ui.card("Article ideas (briefs)", ui.table(
        ["Idea", "Format", "Status", "Value", "Priority", "Suggested sites", "Similarity"], rows,
        empty_text="No briefs"), flush=True, actions=actions,
        sub="Duplicates are merged into the existing central article; near duplicates and low-value ideas are rejected.")
    return _page(req, "Editorial planning", "plan", body)


def plan_run(req: Request) -> Response:
    return act("/studio/plan", lambda: "Planning: " + ", ".join(
        f"{k} {v}" for k, v in Planner(cc(req).conn, clock=cc(req).clock).from_findings(actor=actor(req)).items()))


def brief(req: Request) -> Response:
    planner = Planner(cc(req).conn, clock=cc(req).clock)
    try:
        b = planner.get(req.params["brief_id"])
    except ValueError:
        raise HTTPError(404) from None
    sim = b["similarity"]
    matches = ui.table(["Kind", "Title", "Status", "Shared events", "Title overlap", "Same sites", "Verdict"], [
        (h(m["kind"]), h(m["title"]), h(m["status"]), f"{m['events']:.0%}", f"{m['title_overlap']:.0%}",
         "yes" if m["site_overlap"] else "no", _badge(m["verdict"])) for m in sim.get("matches", [])],
        empty_text="No similar content or briefs")
    events = ui.table(["Event"], [(ui.link(f"/studio/dossier/{e}", e),) for e in b["event_ids"]])
    actions = ""
    if can(req, "editor") and b["status"] == "approved":
        actions = ui.action_button(req, f"/studio/brief/{b['brief_id']}/commission", "Commission", kind="primary",
                                   icon_name="draft")
    if can(req, "editor") and b["status"] in ("proposed", "approved"):
        actions += ui.post_form(req, f"/studio/brief/{b['brief_id']}/reject",
                                '<input type="text" name="reason" required placeholder="Reason" aria-label="Reason"> '
                                + ui.button("Reject", kind="danger", small=True), cls="inline media-reject")
    body = (ui.card(b["title_idea"], ui.kv([
        ("Status", _badge(b["status"]) + f" {h(b['decision_reason'])}"), ("Format", h(b["format_label"])),
        ("Angle", h(b["angle"])), ("Audience", h(b["audience"])),
        ("Geography", h(", ".join(b["geography"]["sites"]) or "—")), ("Timeliness", h(b["timeliness"])),
        ("Editorial value", f"{b['editorial_value']:.2f}: " + h("; ".join(b["value_reasons"]))),
        ("Priority", f"{b['priority']:.2f}"),
        ("Suggested sites", h(", ".join(f"{s['domain']} ({s['share']:.0%})" for s in b["suggested_sites"]) or "—")),
        ("Sources", "".join(f"<div class='small'>{ui.ext_link(s) if s.startswith('http') else h(s)}</div>"
                            for s in b["source_refs"])),
        ("Content", ui.link(f"/studio/article/{b['content_id']}", "open article") if b["content_id"] else "—")]),
        actions=actions) + ui.card("Similarity check", matches, flush=True, sub=f"verdict: {sim['verdict']}")
        + ui.card("Events", events, flush=True))
    return _page(req, "Brief", "plan", body, ((b["title_idea"][:40], ""),))


def brief_commission(req: Request) -> Response:
    brief_id = req.params["brief_id"]
    def run() -> str:
        result = Planner(cc(req).conn, clock=cc(req).clock).commission(brief_id, actor=actor(req),
                                                                      orchestrator=cc(req)._orchestrator())
        return ("Commissioned: the production workflow runs in the next agent cycle." if result["status"] ==
                "in_production" else f"Not commissioned: {result['decision_reason']}")
    return act(f"/studio/brief/{brief_id}", run)


def brief_reject(req: Request) -> Response:
    brief_id = req.params["brief_id"]
    return act(f"/studio/brief/{brief_id}", lambda: (Planner(cc(req).conn, clock=cc(req).clock).reject(
        brief_id, actor=actor(req), reason=req.field("reason", limit=500)), "Brief rejected.")[1])


# -- image research ----------------------------------------------------------------------------------------------------

def images(req: Request) -> Response:
    research = ImageResearch(cc(req).conn, clock=cc(req).clock)
    status = req.arg("status")
    rows = [(ui.title_cell(f"/studio/images/{r['request_id']}", f"{r['target_type']}: {r['target_id'][:12]}",
                           h(r["reason"])), _badge(r["status"]), str(len(r["candidates"])),
             h(r["requested_by"]), ui.fmt_time(r["updated_at"])) for r in research.list(status=status)]
    stats = research.stats()
    actions = ui.action_button(req, "/studio/images/needs", "Find image needs", icon_name="image",
                               allowed=can(req, "editor"))
    body = (ui.kv([("Requests", h(json.dumps(stats["requests"]))), ("Candidates", h(json.dumps(stats["candidates"])))])
            + ui.card("Image research requests", ui.table(["Target", "Status", "Candidates", "By", "Updated"], rows,
                                                          empty_text="No requests"), flush=True, actions=actions,
                      sub="Candidates are URL references (nothing downloaded). Rights are always decided by a person; "
                          "a missing image never blocks an article."))
    return _page(req, "Image research", "images", body)


def image_request(req: Request) -> Response:
    research = ImageResearch(cc(req).conn, clock=cc(req).clock)
    try:
        r = research.get(req.params["request_id"])
    except ValueError:
        raise HTTPError(404) from None
    editor = can(req, "editor")
    rows = []
    for c in r["candidates"]:
        decide = ""
        if editor and c["status"] in ("proposed", "rights_review"):
            decide = ui.post_form(req, f"/studio/images/{r['request_id']}/decide", (
                f'<input type="hidden" name="media_id" value="{h(c["media_id"])}">'
                + ui.select("decision", "Decision", [("approve", "Approve rights"), ("reject", "Reject")], blank=None)
                + ui.select("license_type", "Licence type", [("licensed", "Licensed"), ("own_work", "Own work"),
                                                             ("public_domain", "Public domain"),
                                                             ("creative_commons", "Creative Commons")], blank=None)
                + ui.field("license_name", "Licence", c["license_name"]) + ui.field("evidence", "Evidence")
                + ui.field("attribution", "Attribution") + ui.field("note", "Reason / note")
                + ui.button("Decide", small=True)), cls="stack")
        rows.append((ui.ext_link(c["original_url"]) + f'<div class="small">{h(c["rationale"])}</div>',
                     f"{c['relevance']:.2f}", h(c["proposed_alt"]), _badge(c["source_check"]["verdict"]) + "".join(
                         f'<div class="small">{h(p)}</div>' for p in c["source_check"]["problems"] +
                         c["source_check"]["notes"]),
                     _badge(c["status"]) + f'<div class="small">media: {_badge(c["rights_status"])}</div>', decide))
    add = ""
    if editor and r["status"] in ("open", "candidates", "in_review"):
        add = ui.card("Register candidate", ui.post_form(req, f"/studio/images/{r['request_id']}/candidate", (
            ui.field("original_url", "Image URL (https)", required=True) + ui.field("source_url", "Source page")
            + ui.field("creator", "Creator") + ui.field("license_name", "Licence") + ui.field("license_url", "Licence URL")
            + ui.field("evidence", "Licence documentation") + ui.field("proposed_alt", "Proposed alt text")
            + ui.field("rationale", "Relevance / rationale") + ui.button("Register", icon_name="image")), cls="stack"),
            sub="Nothing is downloaded; the candidate is a reference until rights are approved.",
            actions=ui.action_button(req, f"/studio/images/{r['request_id']}/review", "Send to rights review",
                                     icon_name="rights"))
    body = (ui.card(f"{r['target_type']}: {r['target_id']}", ui.kv([
        ("Status", _badge(r["status"])), ("Reason", h(r["reason"])), ("Requested by", h(r["requested_by"])),
        ("Resolved media", ui.link(f"/media-studio/media/{r['resolved_media_id']}", "open")
         if r["resolved_media_id"] else "—")]))
        + ui.card("Candidates", ui.table(["Image", "Relevance", "Alt text", "Source check", "Status", "Decision"], rows,
                                         empty_text="No candidates"), flush=True) + add)
    return _page(req, "Image research request", "images", body, ((r["target_id"][:20], ""),))


def images_needs(req: Request) -> Response:
    return act("/studio/images", lambda: "Requests created: {requests_created}.".format(
        **ImageResearch(cc(req).conn, clock=cc(req).clock).identify_needs(today=_today(req), actor=actor(req))))


def image_candidate(req: Request) -> Response:
    request_id = req.params["request_id"]
    return act(f"/studio/images/{request_id}", lambda: (ImageResearch(cc(req).conn, clock=cc(req).clock).add_candidate(
        request_id, original_url=req.field("original_url", limit=2000).strip(), actor=actor(req),
        source_url=req.field("source_url", limit=2000).strip() or None, creator=req.field("creator", limit=200),
        license_name=req.field("license_name", limit=200), license_url=req.field("license_url", limit=2000),
        evidence=req.field("evidence", limit=2000), proposed_alt=req.field("proposed_alt", limit=300),
        rationale=req.field("rationale", limit=500) or "registered by an editor"), "Candidate registered.")[1])


def image_review(req: Request) -> Response:
    request_id = req.params["request_id"]
    return act(f"/studio/images/{request_id}", lambda: "{} candidate(s) sent to rights review.".format(
        ImageResearch(cc(req).conn, clock=cc(req).clock).send_to_review(request_id, actor=actor(req))))


def image_decide(req: Request) -> Response:
    request_id = req.params["request_id"]
    return act(f"/studio/images/{request_id}", lambda: "Decision: {}.".format(
        ImageResearch(cc(req).conn, clock=cc(req).clock).decide(
            request_id, req.field("media_id", limit=60), approve=req.field("decision") == "approve", actor=actor(req),
            note=req.field("note", limit=500), license_type=req.field("license_type", limit=40),
            license_name=req.field("license_name", limit=200), evidence=req.field("evidence", limit=2000),
            attribution=req.field("attribution", limit=300))))


# -- distribution, exceptions, AI -------------------------------------------------------------------------------------

def distribution_page(req: Request) -> Response:
    data = content_distribution.matrix(cc(req).conn)
    headers = ["Article", "Status"] + [s["domain"] for s in data["sites"]]
    rows = []
    for r in data["rows"]:
        cells = []
        for s in data["sites"]:
            cell = r["sites"].get(s["site_id"])
            cells.append(_badge(cell["result"]) + (' <span class="small">variant</span>' if cell["variant_id"] else "")
                         + f'<div class="small muted">{h(cell["explanation"][:90])}</div>' if cell else "—")
        rows.append((ui.title_cell(f"/studio/article/{r['content_id']}", r["headline"] or r["content_id"]),
                     _badge(r["status"]), *cells))
    actions = ui.action_button(req, "/studio/distribution/run", "Recalculate", icon_name="sites",
                               allowed=can(req, "editor"))
    body = ui.card("Distribution eligibility", ui.table(headers, rows, empty_text="Not calculated yet"), flush=True,
                   actions=actions, sub="Calculated per article and site; one central article serves every eligible "
                                        "site. Nothing is copied or published.")
    return _page(req, "Distribution", "distribution", body)


def distribution_run(req: Request) -> Response:
    return act("/studio/distribution", lambda: "Recalculated {articles} articles.".format(
        **content_distribution.compute_all(cc(req).conn, today=_today(req), clock=cc(req).clock)))


def exceptions(req: Request) -> Response:
    items = pipeline.human_exceptions(cc(req).conn, today=_today(req))
    rows = [(_badge("attention", e["kind"].replace("_", " ")), ui.title_cell(e["link"], e["subject"] or "—"),
             h(e["reason"]), h(e["documentation"][:240]), h(e["sites"]), h(e["owner"]), ui.fmt_time(e["since"]),
             h(e["actions"])) for e in items]
    body = ui.card("Human exceptions", ui.table(["Kind", "Subject", "Reason", "Documentation", "Sites", "Owner", "Since",
                                                 "Possible actions"], rows, empty_text="No exceptions",
                                                empty_hint="Articles that pass every check are approved automatically "
                                                           "and never appear here."), flush=True,
                   sub="Only concrete, documented reasons. A site exception blocks only its own site.")
    return _page(req, "Exceptions", "exceptions", body)


def ai_readiness(req: Request) -> Response:
    conn = cc(req).conn
    granted = conn.execute("SELECT COUNT(*) FROM ai_authorizations WHERE granted = 1").fetchone()[0]
    requests = conn.execute("SELECT COUNT(*) FROM ai_requests").fetchone()[0]
    routes = conn.execute("SELECT role, profile_id FROM provider_routes ORDER BY role").fetchall()
    body = (ui.card("AI status", ui.kv([
        ("AI authorization", _badge("approved" if granted else "rejected", "granted" if granted else "locked")),
        ("AI requests recorded", str(requests)),
        ("Role routing", h(", ".join(f"{r['role']} → {r['profile_id']}" for r in routes))),
        ("Providers", ui.link("/settings/providers", "provider profiles, budget and usage"))]),
        sub="No agent can make an AI call in this phase; there is no hidden fallback to a model.")
        + ui.card("Agents and AI", ui.table(["Agent / service", "Now", "Must stay deterministic"],
                                            [(h(a), h(n), h(d)) for a, n, d in pipeline.AI_READINESS]), flush=True))
    return _page(req, "AI readiness", "ai", body)
