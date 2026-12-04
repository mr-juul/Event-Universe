"""Editorial Studio, unified review queue and media rights."""
from __future__ import annotations

import json
from datetime import date

from . import ui
from .base import act, actor, can, cc, filters, found, render
from .http import Request, Response
from .services import RIGHTS_STATUSES, USABLE_RIGHTS
from .ui import h
from .views_governance import (GOVERNANCE_STATUSES, central_decision as _central_decision,
                               decision_log as _decision_log, eligibility_table as _eligibility_table,
                               exceptions_card as _exceptions_card, facts_table, governance_label,
                               mandatory_checks_card)

CONTENT_STATUSES = ("drafting", "in_review", "revision_requested", "approved", "unresolved", "rejected")
REVIEW_KINDS = (("ticket", "Ticket URLs"), ("title", "Titles"), ("event_status", "Event status"),
                ("correction", "Corrections"), ("duplicate", "Duplicates"), ("venue", "Venue coordinates"),
                ("draft", "Drafts"), ("image", "Image rights"), ("low_confidence", "Low confidence"))
RIGHTS_HELP = {
    "unknown": "No rights information. Never usable.",
    "awaiting_permission": "Permission requested from the rights holder; not usable until granted.",
    "licensed": "Written permission or a commercial licence is documented.",
    "public_domain": "Documented as public domain.",
    "creative_commons": "A Creative Commons licence that allows commercial use (no NC/ND).",
    "rejected": "Not usable (restricted, wrong subject, or refused).",
    "expired": "Permission has run out.",
}


def _article(draft: dict, content_type: str) -> str:
    body = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            body.append(f"<p>{h(' '.join(paragraph))}</p>")
            paragraph.clear()

    for line in (draft.get("body") or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            flush()
            body.append(f"<h2>{h(stripped.lstrip('#').strip())}</h2>")
        elif not stripped:
            flush()
        else:
            paragraph.append(stripped)
    flush()
    return (f'<article class="article"><div class="kicker">{h(ui.label(content_type))}</div>'
            f'<h1>{h(draft.get("headline"))}</h1><p class="lede">{h(draft.get("introduction"))}</p>{"".join(body)}'
            f'<div class="meta"><span>Revision {h(draft.get("revision"))}</span><span>{h(draft.get("generation"))} '
            f'generation</span><span>by {h(draft.get("author_agent"))}</span>'
            f'<span>{ui.fmt_time(draft.get("created_at"))}</span></div></article>')


# -- editorial overview ------------------------------------------------------------------------------------------

def editorial(req: Request) -> Response:
    s = cc(req)
    d = s.editorial_overview()
    f = s.editorial_figures()
    metrics = "".join([
        ui.metric("Automatically approved", f["auto_approved"], "draft-ok", href="/drafts?status=approved",
                  cls="accent", hint="the normal path: every mandatory check passed"),
        ui.metric("Approved by a person", f["human_approved"], "check", href="/drafts?status=approved"),
        ui.metric("Held for human review", f["held"], "alert", href="/drafts?status=unresolved",
                  cls="alert" if f["held"] else "",
                  hint=f'{f["held_failed_checks"]} failed checks · {f["held_other"]} other reasons'),
        ui.metric("Processing", f["processing"], "review", href="/drafts?status=processing",
                  hint=f'{f["revision"]} awaiting revision'),
        ui.metric("Rejected", f["rejected"], "x", href="/drafts?status=rejected"),
        ui.metric("Eligible for distribution", f["eligible"], "globe", hint="at least one site; nothing is published"),
        ui.metric("Blocked by a site exception", f["exception_blocked"], "pause", href="/exceptions",
                  hint="for one or more sites only"),
    ])
    potential = ui.table(["Event", "Date", "Venue", ("Score", "right")], (
        [ui.link(f"/events/{p['event_id']}", p["title"]), ui.fmt_date(p["start_date"]), h(p["venue_name"]),
         f'{p["score"]:.2f}'] for p in d["potential"]), empty_text="No upcoming proposals",
        empty_hint="The editorial planner proposes articles on its daily run.")
    recent = ui.table(["Draft", "Status", "Updated"], (
        [ui.title_cell(f"/drafts/{c['content_id']}", c["headline"] or "(no revision yet)",
                       f'{h(ui.label(c["content_type"]))} · rev {c["current_revision"]}'),
         ui.badge(c["status"]), ui.fmt_time(c["updated_at"])] for c in d["recent"]), empty_text="No drafts yet")
    opps = "".join(
        f'<li><div>{ui.badge(o["status"])} <strong>{h(o["title"])}</strong><div class="small muted">'
        f'{h(ui.label(o["recommendation"]))} · score {o["score"]:.2f} · {len(o["event_ids"])} event(s)</div>'
        f'<div class="small">{h(o["reasoning"][:220])}</div></div></li>' for o in d["opportunities"])
    pipeline = '<div class="pipeline">' + '<span class="arrow">›</span>'.join(
        f'<span class="step">{h(x)}</span>' for x in ("Opportunity", "Research", "Journalist draft", "SEO", "GEO",
                                                     "Image desk", "Editor-in-Chief checks", "Automatic approval",
                                                     "Per-site eligibility")) + "</div>"
    schedule = d["schedules"][0] if d["schedules"] else None
    daily = "".join(f'<li>{ui.badge(w["status"])} {h(w["workflow_type"])} <span class="muted small">'
                    f'{ui.fmt_time(w["created_at"])}</span></li>' for w in d["daily"])
    body = (ui.page_head("Editorial overview", eyebrow="EDITORIAL STUDIO",
                         text="Agents propose, research, write and review. A draft that passes every mandatory "
                              "Editor-in-Chief check is approved automatically; people review only the exceptions. "
                              "An approved draft is <strong>not</strong> published: publishing does not exist yet.",
                         actions='<a class="btn primary" href="/drafts?status=unresolved">' + ui.icon("review")
                                 + "Drafts needing a decision</a>")
            + ui.card("How a draft is made", pipeline)
            + '<div class="section-gap">' + mandatory_checks_card() + "</div>"
            + f'<div class="grid metrics section-gap">{metrics}</div>'
            + '<div class="grid cols-2 section-gap">'
            + ui.card("Potential articles", potential, flush=True, sub="upcoming events proposed for an individual article")
            + ui.card("Recent drafts", recent, flush=True, actions='<a class="btn sm ghost" href="/drafts">All drafts</a>')
            + "</div>"
            + '<div class="grid cols-2 section-gap">'
            + ui.card("Open opportunities", f'<ul class="list">{opps}</ul>' if opps else ui.empty("No open opportunities"))
            + ui.card("Planning", ui.kv([("Next agent cycle", ui.ago(schedule["next_run_at"], s.clock()) if schedule
                                          and schedule["enabled"] else '<span class="muted">paused</span>'),
                                         ("Weekly selection cap", h(s.settings_view()["values"]
                                                                    ["max_selected_opportunities_per_week"]))])
                      + (f'<h3 class="section-title">Daily planning runs</h3><ul class="list">{daily}</ul>' if daily else ""))
            + "</div>")
    return render(req, "Editorial overview", body, (("Editorial", ""),))


def calendar(req: Request) -> Response:
    s = cc(req)
    days = s.calendar(28)
    first = date.fromisoformat(days[0]["date"])
    cells = "".join(f'<div class="dow">{x}</div>' for x in ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"))
    cells += '<div class="day blank"></div>' * first.weekday()
    today = s.today().isoformat()
    for day in days:
        d = date.fromisoformat(day["date"])
        items = ""
        editorial_ids = {e["event_id"] for e in day["editorial"]}
        for e in day["editorial"]:
            cls = "draft" if e["draft"] else "opp"
            tip = f'draft: {e["draft"]}' if e["draft"] else f'opportunity: {e["opportunity"]}'
            items += (f'<a class="ev {cls}" href="/events/{h(e["event_id"])}" title="{h(e["title"])} ({h(tip)})">'
                      f'{h(e["title"])}</a>')
        rest = [e for e in day["events"] if e["event_id"] not in editorial_ids]
        for e in rest[:3]:
            items += f'<a class="ev" href="/events/{h(e["event_id"])}" title="{h(e["title"])}">{h(e["title"])}</a>'
        if len(rest) > 3:
            items += (f'<a class="small muted" href="/events?from={day["date"]}&amp;to={day["date"]}">'
                      f'+{len(rest) - 3} more</a>')
        cells += (f'<div class="day{" today" if day["date"] == today else ""}"><div class="d">{d.day} {d.strftime("%b")}'
                  f'<span class="n">{len(day["events"])}</span></div>{items}</div>')
    legend = ('<div class="legend"><span><i class="c1"></i>article opportunity</span><span><i class="c2"></i>'
              "draft exists</span><span>grey: other events</span></div>")
    body = (ui.page_head("Editorial calendar", eyebrow="EDITORIAL STUDIO",
                         text="The next four weeks of events with editorial opportunities and drafts highlighted.")
            + ui.card("", f'<div class="calendar">{cells}</div>{legend}'))
    return render(req, "Editorial calendar", body, (("Editorial", "/editorial"), ("Calendar", "")))


# -- drafts ------------------------------------------------------------------------------------------------------

def drafts(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "status", "type", "q")
    page = req.int_arg("page", 1)
    rows, total = s.drafts(f, page)
    bar = ui.filter_bar(req, ui.field("q", "Headline", f.get("q", ""), kind="search").replace(
        'class="field"', 'class="field grow"', 1)
        + ui.select("status", "Status", GOVERNANCE_STATUSES, f.get("status", ""))
        + ui.select("type", "Type", [(x, ui.label(x)) for x in ("event_article", "weekend_guide", "weekly_roundup",
                                                                 "venue_feature", "thematic_guide")], f.get("type", "")))
    table = ui.table(["Draft", "Status", "Distribution", ("Revision", "right"), "Author", ("Events", "right"),
                      ("Score", "right"), "Updated"], (
        [ui.title_cell(f"/drafts/{c['content_id']}", c["headline"] or "(no revision yet)", h(ui.label(c["content_type"]))),
         governance_label(c["status"], c["decision_mode"]),
         (ui.badge("eligible", "ok", text=f'Ready for distribution: {len(c["eligible_sites"])} site(s)')
          if c["eligible_sites"] else '<span class="muted small">—</span>')
         + (f'<div class="small muted">exception: {h(", ".join(c["exception_sites"]))}</div>'
            if c["exception_sites"] else ""),
         f'{c["current_revision"]} <span class="muted small">({c["revision_cycles"]} cycles)</span>',
         f'{h(c["author_agent"])} <span class="muted small">{h(c["generation"])}</span>', ui.num(c["events"]),
         f'{c["score"]:.2f}' if c["score"] is not None else "—", ui.fmt_time(c["updated_at"])] for c in rows),
        empty_text="No drafts match")
    body = (ui.page_head("Article drafts", eyebrow="EDITORIAL STUDIO",
                         text="Every draft keeps all revisions, reviews and decisions.")
            + f'<section class="card">{bar}{table}{ui.pager(req, total, page, 25)}</section>')
    return render(req, "Article drafts", body, (("Drafts", ""),))


def draft_detail(req: Request) -> Response:
    s = cc(req)
    cid = req.params["content_id"]
    revision = req.int_arg("revision", 0, 0, 1000) or None
    d = found(s.draft_detail, cid, revision)
    item, draft = d["item"], d["draft"]
    if not draft:
        body = ui.page_head("Draft in progress", eyebrow="DRAFT") + ui.empty("The journalist has not written a revision yet")
        return render(req, "Draft", body, (("Drafts", "/drafts"), ("Draft", "")))
    current = draft["revision"] == item["current_revision"]
    editor = can(req, "editor")
    checks = "".join(
        f'<li><span class="mark {h(c["status"])}">{ui.icon("check" if c["status"] == "pass" else "alert" if c["status"] == "warn" else "x", "sm")}</span>'
        f'<div><div class="name">{h(ui.label(c["check"]))}</div><div class="d">{h(c["detail"])}</div>'
        + (f'<div class="fix">{h(c["fix"])}</div>' if c.get("fix") else "") + "</div></li>" for c in d["checks"])
    review = d["editorial_review"]
    checks_card = ui.card("Editor-in-Chief checks", f'<ul class="checks">{checks}</ul>' if checks else
                          ui.empty("No editorial review for this revision yet", icon_name="review"),
                          sub=(f'verdict {ui.badge(review["verdict"])} by {h(review["reviewer_agent"])}' if review else ""))
    decision = ""
    gov = d["governance"]
    if current:
        decision = _central_decision(req, cid, item, gov["summary"], [c["check"] for c in d["checks"]
                                                                       if c["status"] == "fail"], review, editor)
    elif not current:
        decision = ui.card("Older revision", f'<p>You are viewing revision {draft["revision"]}. Decisions apply to the '
                                             f'current revision.</p><a class="btn" href="/drafts/{h(cid)}">Open current '
                                             "revision</a>")
    revisions = ui.tabs([(f'Rev {r["revision"]}', f'/drafts/{cid}?revision={r["revision"]}',
                          r["revision"] == draft["revision"]) for r in reversed(d["revisions"])]) if len(d["revisions"]) > 1 else ""

    def review_block(rv: dict | None, title: str) -> str:
        if not rv:
            return ""
        rows = "".join(f'<li><span class="mark {"pass" if f.get("ok") else "warn"}">'
                       f'{ui.icon("check" if f.get("ok") else "alert", "sm")}</span><div><div class="name">'
                       f'{h(ui.label(f.get("check")))}</div><div class="d">{h(f.get("detail"))}</div></div></li>'
                       for f in rv["findings"])
        return ui.card(title, f'<ul class="checks">{rows}</ul>', sub=f'{ui.badge(rv["verdict"])} · {h(rv["reviewer_agent"])}')

    seo_meta = draft.get("seo") or {}
    seo_extra = ui.kv([(ui.label(k).capitalize(),
                        h(json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v))
                       for k, v in seo_meta.items()]) if seo_meta else ""
    events_l = "".join(f'<li><div>{ui.link(f"/events/" + e["event_id"], e["title"])}<div class="small muted">'
                       f'{ui.event_when(e["start_datetime"], None)} · {h(e["venue_name"])}</div></div></li>'
                       for e in d["events"])
    venues_l = "".join(f'<li>{ui.link("/venues/" + v["venue_id"], v["name"])} <span class="small muted">'
                       f'{h(v["address"] or "")}</span></li>' for v in d["venues"])
    research_l = "".join(f'<li>{ui.badge((r["findings"] or [{}])[0].get("verification"))} '
                         f'{ui.link("/research/" + r["research_id"], r["subject"])} <span class="small muted">'
                         f'confidence {r["confidence"]:.2f} · {len(r["verified_facts"])} verified facts · '
                         f'{len(r["unverified_claims"])} unverified claims</span>'
                         + "".join(f'<div class="small">✓ {h(k)}: {h(v.get("value"))}</div>'
                                   for k, v in r["verified_facts"].items())
                         + "".join(f'<div class="small muted">? {h(c.get("field"))}: {h(c.get("value"))} — '
                                   f'{h(c.get("reason", ""))}</div>' for c in r["unverified_claims"])
                         + "</li>" for r in d["research"])
    assessment = ""
    if d["assessment"] and d["assessment"]["dimensions"]:
        a = d["assessment"]
        marks = {"pass": ("pass", "check"), "attention": ("warn", "alert"), "fail": ("fail", "x"),
                 "not_applicable": ("warn", "spark")}
        rows = "".join(
            f'<li><span class="mark {marks[x["status"]][0]}">{ui.icon(marks[x["status"]][1], "sm")}</span><div>'
            f'<div class="name">{h(x["label"])} <span class="small muted">{h(ui.label(x["status"]))}</span></div>'
            f'<div class="d">{h(x["reasoning"])}</div>'
            + "".join(f'<div class="d">· {h(ev)}</div>' for ev in x["evidence"][:6]) + "</div></li>"
            for x in a["dimensions"])
        assessment = ui.card("Quality assessment", f'<ul class="checks">{rows}</ul>',
                             sub=f'{h(a["summary"])} · deterministic, no score; it never changes the draft')
    audience = ui.kv([("Language", h(item["language"])),
                      ("Sites", "".join(f'<div>{h(x["domain"])} · {x["events"]} event(s), up to {x["max_km"]:.1f} km '
                                        f'from the centre (radius {x["radius_km"]:g} km)</div>' for x in d["audience"])
                       or '<span class="muted">no active site link</span>')])
    images = "".join(f'<li>{ui.badge(i["rights"])} {ui.link("/media/" + i["image_id"], i["suitability"][:40])}</li>'
                     for i in d["images"])
    sources = "".join(f"<li><code>{h(x)}</code></li>" for x in draft.get("source_refs", [])[:20])
    claims = ui.table(["Claim", "Facts", "Sources"], (
        [h(c.get("text")), " ".join(ui.tag(f.split(":")[-1]) for f in c.get("facts", [])),
         str(len(c.get("sources", [])))] for c in draft.get("claims", [])), empty_text="No claims recorded")
    history = ui.table(["When", "Decision", "By", "Note"], (
        [ui.fmt_time(a["occurred_at"]), h(a["action"].replace("content.", "").replace("human_", "")), h(a["actor"]),
         f'<span class="small">{h(json.loads(a["detail_json"]).get("note", ""))}</span>'] for a in d["decisions"]),
        empty_text="No decisions yet")
    revisions_t = ui.table(["Rev", "Headline", "Author", "Change note", "Created"], (
        [ui.link(f"/drafts/{cid}?revision={r['revision']}", r["revision"]), h(r["headline"]), h(r["author_agent"]),
         f'<span class="small">{h(r["change_note"][:200])}</span>', ui.fmt_time(r["created_at"])] for r in d["revisions"]))
    body = (ui.page_head(draft["headline"], eyebrow=f'DRAFT · {ui.label(item["content_type"]).upper()}',
                         text=f'{ui.badge(item["status"])} · revision {draft["revision"]} of {item["current_revision"]} · '
                              f'{item["revision_cycles"]} revision cycle(s)')
            + revisions
            + '<div class="split"><div class="stack">' + _article(draft, item["content_type"])
            + ui.card("Claims and evidence", claims, flush=True)
            + review_block(d["seo"], "SEO review") + (ui.card("Proposed SEO metadata", seo_extra) if seo_extra else "")
            + review_block(d["geo"], "GEO review")
            + ui.card("Revision history", revisions_t, flush=True)
            + ui.card("Decision log", history, flush=True)
            + ui.card("Central editorial decisions", _decision_log(gov["decisions"]), flush=True,
                      sub="automatic decisions by the Editor-in-Chief and any human decisions")
            + ui.card("Fact verification", facts_table(gov["facts"]), flush=True,
                      sub="essential facts gate automatic approval; optional facts only when the article states them")
            + '</div><div class="stack">' + decision + assessment + checks_card
            + ui.card("Distribution eligibility per site", _eligibility_table(gov["eligibility"]), flush=True,
                      sub="calculated only; nothing is distributed or published")
            + _exceptions_card(req, cid, item, gov["exceptions"])
            + ui.card("Audience and geography", audience)
            + ui.card("Events", f'<ul class="list">{events_l}</ul>' if events_l else ui.empty("None"))
            + (ui.card("Venues", f'<ul class="list">{venues_l}</ul>') if venues_l else "")
            + ui.card("Research", f'<ul class="list">{research_l}</ul>' if research_l else ui.empty("None"))
            + ui.card("Image candidates", f'<ul class="list">{images}</ul>' if images else ui.empty("No images"),
                      sub="no image is used without documented rights")
            + (ui.card("Source references", f'<ul class="list small">{sources}</ul>') if sources else "")
            + "</div></div>")
    return render(req, draft["headline"], body, (("Drafts", "/drafts"), (draft["headline"][:60], "")))


def draft_post(req: Request) -> Response:
    s, cid = cc(req), req.params["content_id"]
    return act(f"/drafts/{cid}", lambda: s.draft_decide(cid, req.field("decision"), req.field("note", limit=2000),
                                                       actor=actor(req)))


def published(req: Request) -> Response:
    body = ('<div class="planned-page">' + ui.icon("publish") + "<h1>Published content</h1>"
            "<p class=\"muted\">Publishing is not part of this phase. No draft has been or can be published from the "
            "Control Center, and Shadow Mode blocks every external action. This page will list published articles once "
            "a publishing integration is designed, reviewed and approved.</p>"
            '<a class="btn" href="/drafts?status=approved">View approved drafts</a></div>')
    return render(req, "Published content", body, (("Published content", ""),))


# -- review queue ------------------------------------------------------------------------------------------------

BAND_TONE = {"high": "bad", "medium": "warn", "low": ""}


def _safe_back(back: str) -> str:
    if not back.startswith(("/review", "/venues/", "/tickets/", "/drafts/", "/media/")) or "//" in back:
        return "/review"
    return back


def _priority_cell(i: dict) -> str:
    reasons = "".join(f'<div class="small muted">+{p} {h(text)}</div>' for p, text in i["reasons"]) or \
        '<div class="small muted">no priority factors</div>'
    label = f'{i["band"]} · {i["priority"]}'
    return (f'{ui.badge(i["band"], BAND_TONE[i["band"]], text=label)}'
            f'<details class="disclosure"><summary class="small">why</summary>{reasons}</details>')


def review(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "kind", "band", "age", "site", "event", "venue", "assigned", "q", "sort", "deferred")
    page = req.int_arg("page", 1)
    shown, total, everything = s.review_page(f, page)
    counts: dict[str, int] = {}
    for i in everything:
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    tab_items = [(f"All · {len(everything)}", req.url_with(kind=None, page=None), not f.get("kind"))] + [
        (f"{lbl} · {counts[k]}", req.url_with(kind=k, page=None), f.get("kind") == k)
        for k, lbl in REVIEW_KINDS if counts.get(k)]
    editor = can(req, "editor")
    users = s.q("SELECT username FROM web_users WHERE disabled = 0 ORDER BY username")
    sites = s.q("SELECT site_id, domain FROM sites ORDER BY domain")
    bar = ui.filter_bar(req, (
        ui.field("q", "Search", f.get("q", ""), kind="search", placeholder="Title, reason, source").replace(
            'class="field"', 'class="field grow"', 1)
        + (f'<input type="hidden" name="kind" value="{h(f["kind"])}">' if f.get("kind") else "")
        + ui.select("band", "Priority", [("high", "High"), ("medium", "Medium"), ("low", "Low")], f.get("band", ""))
        + ui.select("age", "Waiting", [("7", "More than 7 days"), ("30", "More than 30 days")], f.get("age", ""),
                    blank="Any age")
        + ui.select("site", "Site", [(x["site_id"], x["domain"]) for x in sites], f.get("site", ""))
        + ui.select("assigned", "Assigned", [("unassigned", "Unassigned")] + [(u["username"], u["username"])
                                                                              for u in users], f.get("assigned", ""))
        + ui.select("sort", "Sort", [("priority", "Priority"), ("oldest", "Oldest first"), ("newest", "Newest first"),
                                     ("event", "Event date")], f.get("sort", "priority"), blank=None)
        + ui.select("deferred", "Deferred", [("1", "Include deferred")], f.get("deferred", ""), blank="Hide deferred")
        + (f'<input type="hidden" name="event" value="{h(f["event"])}">' if f.get("event") else "")
        + (f'<input type="hidden" name="venue" value="{h(f["venue"])}">' if f.get("venue") else "")))
    rows = []
    for i in shown:
        controls = ""
        if editor:
            buttons = ""
            if "open" in i["actions"]:
                buttons += f'<a class="btn sm" href="{h(i["href"])}">Open</a>'
            if "accept" in i["actions"]:
                buttons += ui.button("Accept", kind="good", icon_name="check", name="action", value="accept", small=True)
            if "reject" in i["actions"]:
                buttons += ui.button("Reject", kind="danger", icon_name="x", name="action", value="reject", small=True)
            buttons += ui.button("Defer 7 days", kind="ghost", name="action", value="defer", small=True)
            controls = ui.post_form(req, "/review/decide",
                                    f'<input type="hidden" name="key" value="{h(i["key"])}">'
                                    f'<input type="hidden" name="back" value="{h(req.url_with())}">'
                                    f'<input type="text" name="note" placeholder="Note (required for venues)" '
                                    f'aria-label="Note" maxlength="1000">'
                                    f'<div class="decision"><div class="row">{buttons}</div></div>', cls="decision")
        meta = (f' · assigned to <strong>{h(i["assignee"])}</strong>' if i["assignee"] else "") + (
            f' · {i["notes"]} note(s)' if i["notes"] else "")
        rows.append([
            f'<div class="title-cell"><a href="{h(i["href"])}">{h(i["title"])}</a><div class="sub">{h(i["reason"])}</div>'
            f'<div class="sub">{h(i["source"])} · waiting {ui.ago(i["created_at"], s.clock())}{meta} · '
            f'<a href="/review/item?key={h(i["key"])}">history and notes</a></div></div>',
            ui.tag(dict(REVIEW_KINDS).get(i["kind"], i["kind"]))
            + (f'<div class="small muted">event {ui.fmt_date(i["event_date"], weekday=False)}</div>' if i["event_date"] else ""),
            _priority_cell(i),
            f'<div class="small"><span class="muted">now</span> {h(str(i["current"] or "—")[:140])}</div>'
            f'<div class="small"><span class="muted">→</span> <strong>{h(str(i["proposed"] or "—")[:160])}</strong></div>',
            controls])
    table = ui.table([("Item", "wrap-wide"), "Type", "Priority", ("Change", "wrap"), ("Decision", "decide-col")], rows,
                     empty_text="Nothing matches", empty_hint="Clear a filter; low-priority items are never hidden.")
    note = ('<div class="notice small">' + ui.icon("alert") + "<span>Intet her holder events væk fra dine sites. "
            "<strong>Venue</strong> (koordinater), <strong>Low confidence</strong> (fakta en agent ikke kunne "
            "bekræfte) og <strong>Ticket</strong> (billetlinks fundet af agenter) er valgfri forbedringer og tælles "
            "ikke i menuen. <strong>Image</strong> (billedrettigheder) skal et menneske afgøre – uden afgørelse vises "
            "artiklen bare uden billedet.</span></div>")
    body = (ui.page_head("Review queue", eyebrow="EDITORIAL STUDIO",
                         text="Everything that needs a person, ordered by explainable priority. Priority only orders the "
                              "queue: nothing is accepted, rejected or hidden because of it. Every decision is audited.",
                         actions='<a class="btn" href="/review/health">' + ui.icon("health") + "Queue health</a>")
            + note + ui.tabs(tab_items) + f'<section class="card">{bar}{table}{ui.pager(req, total, page, 30)}</section>')
    return render(req, "Review queue", body, (("Review queue", ""),))


def review_item(req: Request) -> Response:
    s = cc(req)
    d = found(s.review_item, req.arg("key"))
    i, key = d["item"], d["key"]
    editor = can(req, "editor")
    summary = (ui.kv([("Item", ui.link(i["href"], i["title"])), ("Type", ui.tag(dict(REVIEW_KINDS).get(i["kind"], i["kind"]))),
                      ("Reason", h(i["reason"])), ("Source", h(i["source"])),
                      ("Current", h(str(i["current"] or "—"))), ("Proposed", h(str(i["proposed"] or "—"))),
                      ("Waiting since", ui.fmt_time(i["created_at"])), ("Priority", _priority_cell(i)),
                      ("Assigned to", h(i["assignee"] or "nobody"))]) if i else
               ui.empty("Not in the open queue", "It was decided, deferred or dismissed."))
    decision = d["decision"]
    state = (f'{ui.badge(decision["decision"])} by {h(decision["decided_by"])} {ui.fmt_time(decision["decided_at"])}'
             + (f' until {ui.fmt_time(decision["deferred_until"])}' if decision["deferred_until"] else "")
             + f'<div class="small">{h(decision["note"])}</div>') if decision else '<span class="muted">open</span>'
    history = ui.table(["When", "What", "Who", "Note"], (
        [ui.fmt_time(x["at"]), ui.badge(x["what"], "plain") if x["type"] != "note" else ui.tag("note"), h(x["actor"]),
         f'<span class="small">{h(x["note"])}</span>'] for x in d["history"]), empty_text="No history yet")
    tools = ""
    if editor:
        tools = ui.card("Work on this item", (
            ui.post_form(req, "/review/note", f'<input type="hidden" name="key" value="{h(key)}">'
                         + ui.field("note", "Add a note", kind="textarea", required=True)
                         + ui.button("Add note", icon_name="edit"), cls="")
            + '<div class="section-gap"></div>'
            + ui.post_form(req, "/review/assign", f'<input type="hidden" name="key" value="{h(key)}">'
                           + ui.select("assignee", "Assign to", [(u["username"], u["display_name"]) for u in d["users"]],
                                       i["assignee"] if i else "", blank="Nobody")
                           + ui.button("Save assignment", icon_name="user"), cls="")
            + ('<div class="section-gap"></div>' + ui.post_form(
                req, "/review/reopen", f'<input type="hidden" name="key" value="{h(key)}">'
                + ui.field("note", "Why reopen?", required=True)
                + ui.button("Reopen", icon_name="refresh"), cls="") if d["reopenable"] else "")))
    body = (ui.page_head(i["title"] if i else key, eyebrow="REVIEW ITEM", text=state)
            + '<div class="split"><div class="stack">' + ui.card("Item", summary)
            + ui.card("Decision history and notes", history, flush=True)
            + '</div><div class="stack">' + tools + "</div></div>")
    return render(req, "Review item", body, (("Review queue", "/review"), ("Item", "")))


def review_health(req: Request) -> Response:
    s = cc(req)
    d = s.queue_health()
    oldest = d["oldest"]
    metrics = "".join([
        ui.metric("Open items", d["open"], "review", href="/review"),
        ui.metric("High priority", d["by_band"]["high"], "alert", href="/review?band=high",
                  cls="alert" if d["by_band"]["high"] else ""),
        ui.metric("Average age", f'{d["average_age_days"]} d', "clock"),
        ui.metric("Oldest open item", f'{oldest["age_days"]} d' if oldest else "—", "clock",
                  href=f'/review/item?key={oldest["key"]}' if oldest else "", hint=h(oldest["title"][:60]) if oldest else ""),
        ui.metric("Event within 7 days", len(d["approaching"]), "calendar"),
        ui.metric("Blocked drafts", len(d["blocked_drafts"]), "draft"),
        ui.metric("Deferred (not resolved)", d["deferred"], "pause", href="/review?deferred=1"),
    ])
    by_kind = ui.bar_list(sorted(d["by_kind"].items(), key=lambda x: -x[1]), href="/review?kind={name}")
    chart_rows = "".join(f'<tr><td>{ui.fmt_date(day, weekday=False)}</td><td class="right num">{c}</td>'
                         f'<td class="right num">{r}</td></tr>' for day, c, r in d["throughput"] if c or r)
    throughput = (f'<div class="table-wrap"><table class="table"><thead><tr><th>Day</th><th class="right">Created</th>'
                  f'<th class="right">Resolved</th></tr></thead><tbody>{chart_rows}</tbody></table></div>'
                  if chart_rows else ui.empty("No items created or resolved in the last 14 days"))
    approaching = ui.table(["Item", "Event date", "Priority"], (
        [ui.link(f'/review/item?key={i["key"]}', i["title"]), ui.fmt_date(i["event_date"]), _priority_cell(i)]
        for i in d["approaching"]), empty_text="No open item concerns an event in the next 7 days")
    blocked = ui.table(["Draft", "Status"], ([ui.link(f'/drafts/{b["content_id"]}', b["headline"]), ui.badge(b["status"])]
                                             for b in d["blocked_drafts"]), empty_text="No draft is blocked")
    reopen = ui.table(["Item", "Decision", "By", "When"], (
        [ui.link(f'/review/item?key={r["key"]}', r["key"]), ui.badge(r["decision"]), h(r["decided_by"] or "—"),
         ui.fmt_time(r["decided_at"])] for r in d["reopenable"]), empty_text="Nothing deferred, dismissed or rejected")
    body = (ui.page_head("Queue health", eyebrow="EDITORIAL STUDIO",
                         text="Deferred items are counted separately and never as resolved. Created and resolved counts "
                              "are documented in EVENT_UNIVERSE_REVIEW_WORKFLOW.md.")
            + f'<div class="grid metrics">{metrics}</div>'
            + '<div class="grid cols-2 section-gap">' + ui.card("Open items by type", by_kind)
            + ui.card("Created vs resolved, last 14 days", throughput, flush=True) + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Items approaching their event date", approaching, flush=True)
            + ui.card("Blocked editorial drafts", blocked, flush=True, sub="drafts with open review items") + "</div>"
            + '<div class="section-gap">' + ui.card("Decided items that can be reopened", reopen, flush=True) + "</div>")
    return render(req, "Queue health", body, (("Review queue", "/review"), ("Health", "")))


def review_post(req: Request) -> Response:
    return act(_safe_back(req.field("back") or "/review"),
               lambda: cc(req).review_decide(req.field("key"), req.field("action"), req.field("note"), actor=actor(req)))


def review_action(req: Request) -> Response:
    s, key, action = cc(req), req.field("key"), req.params["action"]
    back = f"/review/item?key={key}"
    if action == "note":
        return act(back, lambda: s.review_note(key, req.field("note", limit=2000), actor=actor(req)))
    if action == "assign":
        return act(back, lambda: s.review_assign(key, req.field("assignee"), actor=actor(req)))
    if action == "reopen":
        return act(back, lambda: s.review_reopen(key, req.field("note"), actor=actor(req)))
    return Response.redirect("/review", error="unknown action")


# -- media -------------------------------------------------------------------------------------------------------

def _thumb(image: dict) -> str:
    return (f'<div class="thumb"><button type="button" class="btn sm ghost load" data-preview="{h(image["url"])}" '
            f'data-alt="{h(image["event_title"] or image["headline"] or "image candidate")}">'
            f'{ui.icon("image")} Preview</button></div>')


def media(req: Request) -> Response:
    s = cc(req)
    f = filters(req, "status", "usable", "content")
    page = req.int_arg("page", 1)
    rows, total = s.media(f, page)
    library = f.get("usable") == "1"
    usable_total = s.rights_readiness()["usable"]
    bar = ui.filter_bar(req, ui.select("status", "Rights status", [(k, ui.label(k)) for k in RIGHTS_STATUSES],
                                       f.get("status", ""))
                        + ui.select("usable", "Usable", [("1", "Usable only"), ("0", "Not usable")], f.get("usable", ""),
                                    blank="All"))
    cards = "".join(
        f'<article class="card media-card">{_thumb(m)}<div class="body"><a class="t" href="/media/{h(m["image_id"])}">'
        f'{h(m["event_title"] or m["headline"] or "Image candidate")}</a><div>{ui.badge(m["rights"])} '
        + (ui.badge("usable", "ok") if m["usable"] else ui.badge("not usable", "bad")) + "</div>"
        f'<div class="muted">{h(m["origin"].replace("_", " "))} · {h(m["suitability"][:50])}</div>'
        f'<div class="muted">{h(m["resolution"])}</div></div></article>' for m in rows)
    grid = f'<div class="media-grid">{cards}</div>' if cards else ui.empty(
        "No usable images" if library else "No image candidates",
        "An image becomes usable only after its rights are documented on the image page." if library else "")
    note = ('<div class="callout">' + ui.icon("lock", "sm") + " Images are never downloaded or stored. Previews load "
            "from the original site only when you click, without a referrer. Unknown rights are never usable.</div>")
    body = (ui.page_head("Image library" if library else "Image research", eyebrow="MEDIA",
                         text=f"{total} candidate(s) match · {usable_total} usable in total.")
            + note + f'<section class="card section-gap">{bar}<div class="card-body">{grid}</div>'
            + f'{ui.pager(req, total, page, 24)}</section>')
    return render(req, "Image library" if library else "Image research", body,
                  (("Image library" if library else "Image research", ""),))


def media_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.media_detail, req.params["image_id"])
    m = d["image"]
    editor = can(req, "editor")
    info = ui.kv([
        ("Effective rights", ui.badge(m["rights"]) + " " + (ui.badge("usable", "ok") if m["usable"] else
                                                           ui.badge("not usable", "bad"))),
        ("Image URL", ui.ext_link(m["url"], m["url"][:80])), ("Found on", ui.ext_link(m["source_page"])),
        ("Origin", h(m["origin"].replace("_", " "))), ("Suitability", h(m["suitability"])),
        ("Resolution", h(m["resolution"])), ("Agent notes", h(m["notes"] or "—")),
        ("Licence hints found by the agent", h(m["license"] or m["license_evidence"] or "none")),
        ("Event", ui.link("/events/" + m["event_id"], m["event_title"]) if m["event_id"] else "—"),
        ("Draft", ui.link("/drafts/" + m["content_id"], m["headline"] or m["content_id"]) if m["content_id"] else "—"),
        ("Found by", ui.link("/tasks/" + m["task_id"], m["agent_id"] or m["task_id"][:8]) if m["task_id"] else "—"),
        ("Found", ui.fmt_time(m["created_at"])),
    ])
    recorded = ui.kv([("Recorded status", ui.badge(m["recorded_status"]) if m["recorded_status"] else
                       '<span class="muted">no human decision yet</span>'),
                      ("Rights holder / photographer", h(m["rights_holder"] or "—")),
                      ("Licence", h(m["human_license"] or "—")), ("Licence URL", ui.ext_link(m["license_url"])),
                      ("Attribution", h(m["human_attribution"] or "—")),
                      ("Evidence", h(m["evidence"] or "—")),
                      ("Permission reference", h(m["permission_reference"] or "—")),
                      ("Permission contact", h(m["permission_contact"] or "—")),
                      ("Date checked", h(m["checked_at"] or "—")), ("Valid until", h(m["valid_until"] or "—")),
                      ("Decided by", f'{h(m["decided_by"] or "—")} {ui.fmt_time(m["decided_at"]) if m["decided_at"] else ""}'),
                      ("Note", h(m["rights_note"] or "—"))])
    form = ""
    if editor:
        form = ui.card("Record rights", ui.post_form(
            req, f"/media/{m['image_id']}/rights",
            ui.select("status", "Rights status", [(k, ui.label(k)) for k in RIGHTS_STATUSES],
                      m["recorded_status"] or "unknown", blank=None)
            + ui.field("rights_holder", "Photographer or rights holder", m["rights_holder"] or "")
            + ui.field("license", "Licence", m["human_license"] or "", placeholder="e.g. CC BY 4.0, written permission")
            + ui.field("license_url", "Licence URL", m["license_url"] or "",
                       placeholder="https://creativecommons.org/licenses/by/4.0/")
            + ui.field("attribution", "Required attribution", m["human_attribution"] or "")
            + ui.field("evidence", "Evidence", m["evidence"] or "", kind="textarea",
                       help_text="Licence URL, permission e-mail reference or archive location. Required for usable "
                                 "statuses.")
            + '<div class="form-grid">' + ui.field("permission_reference", "Permission reference",
                                                   m["permission_reference"] or "")
            + ui.field("contact", "Permission contact", m["permission_contact"] or "")
            + ui.field("checked_at", "Date checked", m["checked_at"] or "", kind="date")
            + ui.field("valid_until", "Valid until", m["valid_until"] or "", kind="date") + "</div>"
            + ui.field("note", "Note", m["rights_note"] or "")
            + ui.button("Save rights", kind="primary", icon_name="rights"), cls="")
            + '<p class="small muted">Unknown, awaiting permission, rejected and expired rights are never usable. '
              "Creative Commons needs the licence URL; NC and ND licences are refused (commercial site, images may be "
              "cropped). Recording rights never downloads, attaches or publishes the image.</p>")
    rights_history = ui.table(["When", "Status", "By", "Details"], (
        [ui.fmt_time(r["decided_at"]), ui.badge(r["status"]), h(r["decided_by"]),
         f'<span class="small">{h(", ".join(f"{k}: {v}" for k, v in r["snapshot"].items() if v and k != "status")[:300])}'
         "</span>"] for r in d["rights_history"]), empty_text="No rights decisions yet")
    history = "".join(f'<li><div>{h(a["action"])} <span class="muted small">by {h(a["actor"])} · '
                      f'{ui.fmt_time(a["occurred_at"])}</span><div class="small muted">{h(a["detail_json"][:200])}</div>'
                      "</div></li>" for a in d["history"])
    body = (ui.page_head(m["event_title"] or m["headline"] or "Image candidate", eyebrow="IMAGE CANDIDATE",
                         text=ui.badge(m["rights"]))
            + '<div class="split"><div class="stack">'
            + f'<section class="card media-card">{_thumb(m)}</section>'
            + ui.card("Candidate", info) + ui.card("Recorded rights", recorded)
            + ui.card("Rights decision history", rights_history, flush=True)
            + '</div><div class="stack">' + form
            + ui.card("History", f'<ul class="list">{history}</ul>' if history else ui.empty("No decisions yet"))
            + "</div></div>")
    return render(req, "Image candidate", body, (("Image research", "/media"), ("Image", "")))


def media_post(req: Request) -> Response:
    image_id = req.params["image_id"]
    data = {k: req.field(k, limit=1200) for k in ("status", "license", "license_url", "attribution", "rights_holder",
                                                  "evidence", "permission_reference", "contact", "valid_until",
                                                  "checked_at", "note")}

    def run() -> str:
        cc(req).image_rights(image_id, data, actor=actor(req))
        return "Rights recorded"
    return act(f"/media/{image_id}", run)


def rights(req: Request) -> Response:
    s = cc(req)
    summary = s.rights_summary()
    rows = [[ui.badge(k), f'<span class="num"><strong>{summary.get(k, 0)}</strong></span>',
             ui.badge("usable", "ok") if k in USABLE_RIGHTS else ui.badge("not usable", "bad"),
             f'<span class="small">{h(RIGHTS_HELP[k])}</span>',
             f'<a class="btn sm" href="/media?status={k}">View</a>'] for k in RIGHTS_STATUSES]
    other = {k: v for k, v in summary.items() if k not in RIGHTS_STATUSES}
    ready = s.rights_readiness()
    readiness = '<div class="kpi-inline">' + "".join(
        f'<div><b>{ready[k]}</b><a class="small" href="{href}">{h(text)}</a></div>' for k, text, href in (
            ("usable", "usable", "/media?usable=1"), ("pending", "awaiting permission", "/media?status=awaiting_permission"),
            ("expired", "expired", "/media?status=expired"), ("unusable", "unknown or rejected", "/media?usable=0"),
            ("total", "candidates", "/media"))) + "</div>"
    body = (ui.page_head("Rights and attribution", eyebrow="MEDIA",
                         text="An image is usable only with a usable status, documented evidence and a valid date. "
                              "Licensed and Creative Commons images also need the attribution recorded.")
            + ui.card("Rights readiness", readiness, sub="a publicly reachable image is not free to reuse")
            + '<div class="section-gap">'
            + ui.card("Rights statuses", ui.table(["Status", ("Images", "right"), "Usable", "Meaning", ""], rows),
                      flush=True) + "</div>"
            + (ui.card("Other", ui.kv([(k, str(v)) for k, v in other.items()])) if other else ""))
    return render(req, "Rights and attribution", body, (("Rights and attribution", ""),))
