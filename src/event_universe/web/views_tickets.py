"""Ticket-link verification workspace (Phase 5.2)."""
from __future__ import annotations

from . import ui
from .base import act, actor, can, cc, filters, found, render
from .http import Request, Response
from .ui import h
from ..ticket_links import LABELS, STATUSES

TONE = {"verified": "ok", "awaiting_verification": "warn", "unknown": "", "generic_shop": "bad", "login_wall": "bad",
        "broken": "bad", "wrong_event": "bad", "expired": "bad", "rejected": "bad"}


def status_badge(status: str) -> str:
    return ui.badge(status, TONE.get(status, ""), text=LABELS.get(status, status))


def tickets(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "status", "when", "origin", "q")
    page = req.int_arg("page", 1)
    rows, total, stats = s.tickets(f, page)
    summary = '<div class="kpi-inline">' + "".join(
        f'<div><b>{stats[k]}</b><a class="small" href="/tickets?status={k}">{h(LABELS[k])}</a></div>'
        for k in STATUSES if stats[k] or k in ("verified", "awaiting_verification")) + "</div>"
    bar = ui.filter_bar(req, ui.field("q", "Search", f.get("q", ""), kind="search", placeholder="Event or URL").replace(
        'class="field"', 'class="field grow"', 1)
        + ui.select("status", "Status", [(k, LABELS[k]) for k in STATUSES], f.get("status", ""))
        + ui.select("when", "Period", [("upcoming", "Upcoming events")], f.get("when", ""), blank="All dates")
        + ui.select("origin", "Origin", [("proposal", "Proposed (in review)"), ("current", "Current event URL")],
                    f.get("origin", "")))
    table = ui.table(["Event", "Candidate URL", "Origin", "Status", "Last checked", ""], (
        [ui.title_cell(f'/events/{i["event_id"]}', i["event"]["title"],
                       f'{ui.fmt_date(i["event"]["start_date"])} · {h(i["event"]["venue_name"] or "venue unknown")}'),
         f'<span class="small mono">{h(i["url"][:80])}</span>',
         f'<span class="small">{"proposal" if i["review_id"] else "current URL"} · {h(i["source"])}</span>',
         status_badge(i["status"]), ui.fmt_time(i["last_checked_at"]),
         f'<a class="btn sm" href="/tickets/{h(i["event_id"])}/{h(i["key"])}">Open</a>'] for i in rows),
        empty_text="No ticket links match")
    body = (ui.page_head("Ticket links", eyebrow="EVENT INTELLIGENCE",
                         text="Every candidate ticket URL with its origin and verification status. A check reads the "
                              "page once and suggests a status with evidence; a successful response alone never proves "
                              "a link is right. You decide.")
            + ui.card("Verification status", summary)
            + f'<section class="card section-gap">{bar}{table}{ui.pager(req, total, page, 25)}</section>')
    return render(req, "Ticket links", body, (("Ticket links", ""),))


def ticket_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.ticket_detail, req.params["event_id"], req.params["key"])
    item, event = d["item"], d["item"]["event"]
    base = f'/tickets/{item["event_id"]}/{item["key"]}'
    editor = can(req, "editor")
    link = item["link"]
    info = ui.kv([
        ("Event", ui.link(f'/events/{item["event_id"]}', event["title"])),
        ("Event date", ui.event_when(event["start_datetime"], None)),
        ("Venue", h(event["venue_name"] or "—")),
        ("Candidate URL", ui.ext_link(item["url"])),
        ("Origin", h("proposal in the review queue" if item["review_id"] else "current ticket URL on the event")),
        ("Original source", h(item["source"] or "—")),
        ("How it was discovered", f'<span class="small">{h(item["discovered_via"])}</span>'),
        ("Status", status_badge(item["status"])),
        ("Last checked", ui.fmt_time(item["last_checked_at"])),
        ("Decided", (f'{h(link["decided_by"])} · {ui.fmt_time(link["decided_at"])}<div class="small muted">'
                     f'{h(link["decision_note"])}</div>') if link and link["decided_by"] else '<span class="muted">not yet</span>'),
        ("Current event ticket URL", ui.ext_link(event["ticket_url"]) if event["ticket_url"] else "—"),
    ])
    checks = ""
    for c in d["checks"]:
        ev = c["evidence"]
        rows = [("Outcome", ui.badge(c["outcome"], {"fetched": "ok", "blocked": "warn", "failed": "bad"}[c["outcome"]])),
                ("Suggested", status_badge(c["suggested_status"]) if c["suggested_status"] else "none"),
                ("Reason", h(ev.get("reason", c["error"])))]
        if c["outcome"] == "fetched":
            rows += [("Final URL", f'<span class="small mono">{h(c["final_url"])}</span>'
                                   + (" " + ui.badge("redirected", "warn") if ev.get("redirected") else "")
                                   + (" " + ui.badge("other host", "warn") if ev.get("host_changed") else "")),
                     ("Page title", h(c["page_title"])),
                     ("Event title on page", f'{ev.get("title_coverage", 0):.0%} of title words'),
                     ("Event date on page", "yes" if ev.get("event_date_found") else "no"),
                     ("Venue on page", f'{ev.get("venue_coverage", 0):.0%}'),
                     ("Login indicators", h(", ".join(ev.get("login_indicators") or []) or "none")),
                     ("Unavailable indicators", h(", ".join(ev.get("unavailable_indicators") or []) or "none"))]
        checks += ui.card(f'Check by {c["requested_by"]}', ui.kv(rows), sub=ui.fmt_time(c["checked_at"], seconds=True))
    others = "".join(f'<li>{status_badge(o["status"])} <a href="/tickets/{h(o["event_id"])}/{h(o["key"])}">'
                     f'{h(o["url"][:90])}</a></li>' for o in d["others"])
    history = "".join(f'<li><div>{h(a["action"])} <span class="muted small">by {h(a["actor"])} · '
                      f'{ui.fmt_time(a["occurred_at"])}</span><div class="small muted">{h(a["detail_json"][:300])}</div>'
                      "</div></li>" for a in d["history"])
    panel = ""
    if editor:
        panel = ui.card("Verify", (
            '<p class="small muted">The check reads only this public HTTPS page: robots.txt respected, rate-limited, '
            "12 s timeout, 1.5 MB cap, at most 3 validated redirects, no forms, cookies, logins or media.</p>"
            + ui.action_button(req, f"{base}/check", "Run safe check", icon_name="refresh", small=False)
            + '<div class="section-gap"></div>'
            + ui.post_form(req, f"{base}/decide",
                           ui.select("status", "Decision", [(k, LABELS[k]) for k in STATUSES if k != "unknown"],
                                     item["status"] if item["status"] != "unknown" else "awaiting_verification",
                                     blank=None)
                           + ui.field("note", "Note", kind="textarea",
                                      help_text="Required unless a check was run. Verifying a proposed link updates the "
                                                "event's ticket URL through the review queue; any negative decision "
                                                "rejects the proposal.")
                           + ui.button("Record decision", kind="primary", icon_name="check"), cls="")))
    body = (ui.page_head(event["title"], eyebrow="TICKET LINK", text=status_badge(item["status"]))
            + '<div class="split"><div class="stack">' + ui.card("Candidate", info)
            + (checks or ui.card("Checks", ui.empty("Not checked yet", "Run a safe check to collect evidence.")))
            + '</div><div class="stack">' + panel
            + ui.card("Other ticket links for this event", f'<ul class="list">{others}</ul>' if others else
                      ui.empty("None"))
            + ui.card("Decision history", f'<ul class="list">{history}</ul>' if history else ui.empty("No decisions yet"))
            + "</div></div>")
    return render(req, "Ticket link", body, (("Ticket links", "/tickets"), (event["title"][:50], "")))


def ticket_post(req: Request) -> Response:
    s = cc(req)
    event_id, key, action = req.params["event_id"], req.params["key"], req.params["action"]
    back = f"/tickets/{event_id}/{key}"
    if action == "check":
        return act(back, lambda: s.ticket_check(event_id, key, actor=actor(req)))
    if action == "decide":
        return act(back, lambda: s.ticket_decide(event_id, key, req.field("status"), req.field("note"),
                                                 actor=actor(req)))
    return Response.redirect(back, error="unknown action")
