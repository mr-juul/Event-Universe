"""Dashboard operational-readiness section (Phase 5.7). Every figure is a count of real records."""
from __future__ import annotations

from . import ui
from .ui import h

NEGATIVE = ("generic_shop", "login_wall", "broken", "wrong_event", "expired", "rejected")
BAND_TONE = {"high": "bad", "medium": "warn", "low": ""}


def _row(label: str, done: int, total: int, href: str, detail: str) -> str:
    return (f'<div class="hbar"><span class="name"><a href="{h(href)}">{h(label)}</a></span>{ui.progress(done, total)}'
            f'<span class="num right">{done}/{total}</span></div><div class="small muted readiness-detail">{detail}</div>')


def readiness_section(r: dict, now) -> str:
    e, v, t, i, q, d = r["events"], r["venues"], r["tickets"], r["images"], r["queue"], r["drafts"]
    scan = (f'last quality scan {ui.ago(r["last_scan"]["finished_at"], now)}' if r["last_scan"] else
            "<strong>no quality scan yet</strong>: run one on the Data quality page")
    rows = "".join([
        _row("Upcoming events without critical or warning findings", e["clean"], e["upcoming"], "/quality",
             f'{e["critical"]} with critical findings · {e["warning"]} with warnings · {scan}'),
        _row("Venues manually verified", v["verified"], r["venues_total"], "/coverage",
             f'{v["official"]} official DAR (not manually verified) · {v["approximate"]} approximate · '
             f'{v["unknown"]} unknown · {v["disputed"]} disputed'),
        _row("Ticket links verified", t["verified"], r["tickets_total"], "/tickets",
             f'{t["awaiting_verification"]} awaiting verification · {t["unknown"]} not yet assessed · '
             f'{sum(t[k] for k in NEGATIVE)} invalid or rejected'),
        _row("Images with usable rights", i["usable"], i["total"], "/media/rights",
             f'{i["pending"]} awaiting permission · {i["expired"]} expired · {i["unusable"]} unknown or rejected'),
        _row("Approved drafts without a failed assessment dimension", r["approved_ready"], d.get("approved", 0),
             "/drafts?status=approved", f'{d.get("unresolved", 0)} held · {d.get("in_review", 0)} in review · '
                                        f'{r["drafts_total"]} drafts in total · approval is never publication'),
    ])
    queue = ui.kv([("Open items", f'<a href="/review">{q["open"]}</a>'),
                   ("High priority", f'<a href="/review?band=high">{q["high"]}</a>'),
                   ("Oldest / average age", f'{q["oldest_days"]} d / {q["average_days"]} d'),
                   ("Event within 7 days", str(q["approaching"])), ("Blocked drafts", str(q["blocked_drafts"])),
                   ("Deferred (not resolved)", f'<a href="/review?deferred=1">{q["deferred"]}</a>')])
    nxt = "".join(f'<li><a href="/review/item?key={h(x["key"])}">{h(x["title"][:70])}</a> '
                  f'{ui.badge(x["band"], BAND_TONE[x["band"]])}<div class="small muted">'
                  + (f'event {ui.fmt_date(x["event_date"], weekday=False)} · ' if x["event_date"] else "")
                  + f'{h("; ".join(text for _, text in x["reasons"]) or "no priority factors")}</div></li>' for x in r["next"])
    critical = ui.table(["Upcoming event", "Date", "Critical findings"], (
        [ui.link(f'/events/{c["event_id"]}', c["title"]), ui.fmt_date(c["start_date"], weekday=False),
         " ".join(ui.tag(x.replace("_", " ")) for x in c["types"])] for c in r["critical_events"]),
        empty_text="No upcoming event has a critical finding")
    missing = "".join(f'<li><a href="/quality?type={k}">{h(k.replace("_", " "))}</a> <strong>{n}</strong></li>'
                      for k, n in r["missing"].items() if n) or '<li class="muted">none open</li>'
    sources = "".join(f'<li><a href="/sources/{h(s["source_id"])}">{h(s["name"])}</a> {ui.badge(s["health"])} '
                      f'<span class="small muted">{s["errors"]} error(s) in the last run</span></li>'
                      for s in r["problem_sources"]) or '<li class="muted">no ingestion problems</li>'
    return ('<div class="grid cols-3 section-gap">'
            + ui.card("Operational readiness", f'<div class="hbars readiness">{rows}</div>', cls="span-2",
                      sub="counts of real records; definitions in EVENT_UNIVERSE_DATA_QUALITY.md")
            + ui.card("What to work on next", f'<ul class="list">{nxt}</ul>' if nxt else ui.empty("Queue is empty"),
                      sub="highest-priority review items", actions='<a class="btn sm ghost" href="/review">Queue</a>')
            + "</div>"
            + '<div class="grid cols-3 section-gap">'
            + ui.card("Upcoming events with critical issues", critical, flush=True, cls="span-2")
            + '<div class="stack">'
            + ui.card("Review queue health", queue, actions='<a class="btn sm ghost" href="/review/health">Details</a>')
            + ui.card("Missing or conflicting information", f'<ul class="list">{missing}</ul>', sub="open findings")
            + ui.card("Sources with ingestion problems", f'<ul class="list">{sources}</ul>')
            + "</div></div>")
