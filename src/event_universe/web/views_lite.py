"""Lite Dashboard: the default page after sign-in. Every figure is read from the database when the page loads;
integrations that are not connected are shown as such, never as numbers."""
from __future__ import annotations

from datetime import timedelta

from . import ui
from .base import cc, can, render
from .http import Request, Response
from .ui import h
from ..db import iso

NOT_CONNECTED = "Ikke tilsluttet"
AGENT_WINDOW_HOURS = 24


def _site_status(active: bool) -> tuple[str, str]:
    return ("Aktiv", "ok") if active else ("Pause", "warn")


def _sites_card(req: Request, s, today: str) -> str:
    sites = s.sites()
    active = [x for x in sites if x["active"]]
    rows = []
    for site in sites:
        label, tone = _site_status(site["active"])
        future = s.scalar("SELECT COUNT(*) FROM event_site_links l JOIN events e ON e.event_id = l.event_id "
                          "WHERE l.site_id = ? AND l.active = 1 AND e.start_datetime >= ?", site["site_id"], today)
        href = f'/sites/{site["site_id"]}'
        rows.append([
            ui.title_cell(href, site["name"] or site["domain"], site["domain"]),
            ui.badge(label, tone),
            h(site["city"] or "by ikke angivet"),
            f'{ui.num(site["radius_km"])} km',
            ui.num(future),
            f'<a class="btn sm ghost" href="{h(href)}">Detaljer</a>',
        ])
    summary = f'<p class="small muted">Aktive sites: {ui.num(len(active))} af {ui.num(len(sites))} i alt</p>'
    body = summary + ui.table(["Site", "Status", "By", ("Radius", "num"), ("Kommende events", "num"), ""], rows,
                              empty_text="Ingen sites endnu")
    actions = ('<a class="btn sm primary" href="/sites/new">Opret nyt site</a>' if can(req, "admin") else "") + (
        '<a class="btn sm ghost" href="/sites">Alle sites</a>')
    return ui.card("Sites", body, flush=True, actions=actions)


def _agent_card(req: Request, s, now) -> str:
    latest = s.one("SELECT r.run_id, r.agent_id, r.status, r.error, r.started_at, r.finished_at "
                   "FROM agent_runs r ORDER BY r.started_at DESC LIMIT 1")
    since = iso(now - timedelta(hours=AGENT_WINDOW_HOURS))
    completed = s.scalar("SELECT COUNT(*) FROM agent_runs WHERE status = 'completed' AND started_at >= ?", since)
    failed = s.scalar("SELECT COUNT(*) FROM agent_runs WHERE status IN ('failed', 'denied') AND started_at >= ?", since)
    reasons = s.q("SELECT error, COUNT(*) AS n FROM agent_runs WHERE status IN ('failed', 'denied') AND started_at >= ? "
                  "GROUP BY error ORDER BY n DESC LIMIT 3", since)
    if latest:
        kv = ui.kv([
            ("Seneste kørsel", ui.badge(latest["status"], "bad" if latest["status"] in ("failed", "denied") else "ok")),
            ("Start", ui.fmt_time(latest["started_at"])),
            ("Slut", ui.fmt_time(latest["finished_at"]) if latest["finished_at"] else "kører stadig"),
            (f"Gennemført (seneste {AGENT_WINDOW_HOURS} t)", ui.num(completed)),
            (f"Fejl (seneste {AGENT_WINDOW_HOURS} t)", ui.num(failed)),
        ])
    else:
        kv = ui.empty("Ingen agentkørsler endnu")
    reason_html = ""
    if reasons:
        reason_html = '<ul class="feed">' + "".join(
            f'<li><div class="detail">{h(r["error"] or "ukendt årsag")}</div>{ui.num(r["n"])}×</li>' for r in reasons) + "</ul>"
    actions = f'<a class="btn sm ghost" href="/agents">Se detaljer</a>'
    if latest:
        actions = f'<a class="btn sm ghost" href="/agents/{h(latest["agent_id"])}">Seneste run og fejl</a>' + actions
    if can(req, "admin") and s.task_run is not None and not s.scheduler_view()["watchdog"]["paused"]:
        actions += ui.action_button(req, "/scheduler/trigger", "Start tilladt kørsel", kind="primary",
                                    icon_name="refresh", small=True,
                                    confirm="Start den planlagte Windows-opgave nu?")
    return ui.card("Agentdrift", kv + reason_html, actions=actions)


def _editorial_card(s) -> str:
    ef = s.editorial_figures()
    published = ef["auto_approved"] + ef["human_approved"]
    kv = ui.kv([
        ("Aktive/publicerede nyheder", ui.num(published)),
        ("Artikler i produktion", ui.num(ef["processing"])),
        ("Artikler på hold", ui.num(ef["held"])),
    ])
    return ui.card("Redaktionelt", kv, actions='<a class="btn sm primary" href="/studio">Editorial Studio</a>')


def _facebook_card() -> str:
    kv = ui.kv([("Klar til publicering", NOT_CONNECTED), ("Planlagte opslag", NOT_CONNECTED),
                ("Fejlede opslag", NOT_CONNECTED)])
    return ui.card("Facebook", kv + f'<p class="small muted">Ingen Facebook-integration er konfigureret. '
                                    f'Der vises ingen tal, før den er tilsluttet.</p>',
                   actions=f'<span class="small muted">{NOT_CONNECTED}</span>')


def _performance_card() -> str:
    kv = ui.kv([("Websiteklik og besøgende", NOT_CONNECTED), ("Udvikling over tid", "Ingen data"),
                ("Facebook-følgere og engagement", NOT_CONNECTED), ("Affiliateklik", NOT_CONNECTED)])
    return ui.card("Performance", kv)


def lite_dashboard(req: Request) -> Response:
    s = cc(req)
    now = s.clock()
    today = now.date().isoformat()
    head = ui.page_head("Lite Dashboard", eyebrow="STANDARDVISNING",
                        text="Drift af sites, agenter, redaktion og kanaler på én side. "
                             "Advanced Control Center har de tekniske værktøjer.",
                        actions='<a class="btn" href="/advanced">Advanced Control Center</a>')
    body = (head
            + '<div class="section-gap">' + _sites_card(req, s, today) + "</div>"
            + '<div class="grid cols-2 section-gap">' + _agent_card(req, s, now) + _editorial_card(s) + "</div>"
            + '<div class="grid cols-2 section-gap">' + _facebook_card() + _performance_card() + "</div>")
    return render(req, "Lite Dashboard", body)
