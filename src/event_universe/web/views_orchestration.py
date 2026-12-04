"""Control Center → Orkestrering: the whole automatic chain on one page, from sources to articles on the sites.

Every stage shows what it holds right now, which agent or job does the work, and why things wait. "Kør redaktionen
nu" makes every automatic run due at once (fetching, placement, agents, editorial planning) and starts it in the
background, so the owner does not wait for the next scheduled round."""
from __future__ import annotations

import json
import os
from datetime import timedelta
import subprocess
import sys

from . import ui
from .base import act, actor, can, cc, render
from .http import Request, Response
from .ui import h
from .. import audit, autopilot
from ..agents.orchestrator import NOTIFICATION_JOBS
from ..agents.settings import AgentSettings
from ..db import iso, transaction
from ..distribution import NON_DISTRIBUTABLE
from ..media_rights import USABLE_SQL

_DIST = ", ".join(f"'{s}'" for s in NON_DISTRIBUTABLE)
_UPCOMING = f"(e.start_date >= :today OR substr(COALESCE(e.end_datetime, ''), 1, 10) >= :today) " \
            f"AND e.event_status NOT IN ({_DIST})"


def _one(conn, sql: str, **params) -> int:
    return conn.execute(sql, params).fetchone()[0] or 0


def _stats(conn, today: str) -> dict:
    p = {"today": today}
    stats = {"sources": [dict(r) for r in conn.execute(
        "SELECT s.source_id, s.name, s.kind, s.active, (SELECT COUNT(*) FROM events e WHERE e.primary_source_id = "
        f"s.source_id AND {_UPCOMING}) AS upcoming, (SELECT r.status || '|' || COALESCE(r.finished_at, r.started_at) "
        "FROM source_runs r WHERE r.source_id = s.source_id ORDER BY r.started_at DESC LIMIT 1) AS last_run "
        "FROM event_sources s ORDER BY upcoming DESC, s.source_id", p)]}
    stats["upcoming"] = _one(conn, f"SELECT COUNT(*) FROM events e WHERE {_UPCOMING}", **p)
    stats["placed"] = _one(conn, f"SELECT COUNT(DISTINCT e.event_id) FROM events e JOIN event_site_links l ON "
                                 f"l.event_id = e.event_id AND l.active = 1 WHERE {_UPCOMING}", **p)
    verification: dict[str, int] = {}
    for (findings,) in conn.execute("SELECT r.findings_json FROM research r WHERE r.status = 'current' AND "
                                    "r.subject_key LIKE 'event:%'"):
        try:
            v = json.loads(findings)[0].get("verification", "unverified")
        except (ValueError, IndexError, AttributeError):
            v = "unverified"
        verification[v] = verification.get(v, 0) + 1
    stats["research"] = verification
    stats["intake_queue"] = _one(conn, "SELECT COUNT(*) FROM jobs WHERE job_type IN ({}) AND state IN ('queued', "
                                       "'retry')".format(", ".join(f"'{j}'" for j in NOTIFICATION_JOBS)))
    stats["opportunities"] = {r[0]: r[1] for r in conn.execute(
        "SELECT status, COUNT(*) FROM opportunities GROUP BY status")}
    stats["deferred"] = [r[0] for r in conn.execute(
        "SELECT DISTINCT json_extract(d.value, '$.reason') FROM agent_tasks t, json_each(t.output_json, "
        "'$.decisions') d WHERE t.task_type IN ('select_opportunities', 'assess_event') AND "
        "json_extract(d.value, '$.status') != 'selected' ORDER BY t.completed_at DESC LIMIT 4")]
    stats["workflows"] = {r[0]: r[1] for r in conn.execute(
        "SELECT status, COUNT(*) FROM workflows WHERE workflow_type = 'content_production' GROUP BY status")}
    stats["content"] = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM content_items GROUP BY status")}
    stats["agent_written"] = _one(conn, "SELECT COUNT(*) FROM content_items i WHERE i.status = 'approved' AND "
                                        "i.approved_by LIKE 'agent:%'")
    stats["sites"] = [dict(r) for r in conn.execute(
        "SELECT s.site_id, s.domain, s.name, s.active, (SELECT COUNT(*) FROM event_site_links l JOIN events e ON "
        f"e.event_id = l.event_id WHERE l.site_id = s.site_id AND l.active = 1 AND {_UPCOMING}) AS events "
        "FROM sites s ORDER BY s.domain", p)]
    stats["schedules"] = {r[0]: dict(r) for r in conn.execute("SELECT * FROM schedules")}
    return stats


TASK_LABELS = {
    "verify_event": "Verificerer event", "enrich_event": "Beriger event", "assess_event": "Vurderer event",
    "scan_trends": "Finder trends", "select_opportunities": "Vælger historier", "research_story": "Researcher historie",
    "draft_content": "Skriver udkast", "revise_content": "Reviderer", "research_images": "Finder billeder",
    "seo_review": "SEO-tjek", "geo_review": "GEO-tjek", "editorial_review": "Chefredaktør-tjek",
    "operations_review": "Driftstjek", "distribute_events": "Placerer events", "design_sites": "Tjekker design",
    "scout_sources": "Leder efter kilder", "watch_sources": "Tjekker kilder", "steward_data": "Afgør dubletter m.m.",
    "decide_images": "Afgør billedrettigheder", "plan_posts": "Skriver opslag",
}
AGENT_SHORT = {"event-research": "Research", "event-enrichment": "Berigelse", "editorial-director": "Redaktionschef",
               "trend-intelligence": "Trends", "journalist": "Journalist", "image-research": "Billeder", "seo": "SEO",
               "geo": "GEO", "editor-in-chief": "Chefredaktør", "geo-distribution": "Geografi",
               "site-design": "Design", "platform-director": "Drift", "source-scout": "Kilde-spejder",
               "source-watch": "Kilde-vagt", "data-steward": "Dataforvalter", "image-rights": "Billedret",
               "social-media": "SoMe"}


def _work(conn, agent_ids: tuple[str, ...], since: str) -> dict:
    marks = ", ".join("?" for _ in agent_ids)
    running = [dict(r) for r in conn.execute(
        f"SELECT task_id, agent_id, task_type, description AS title FROM agent_tasks WHERE agent_id IN ({marks}) AND "
        "status IN ('assigned', 'running') ORDER BY updated_at DESC LIMIT 6", agent_ids)]
    waiting = conn.execute(f"SELECT COUNT(*) FROM agent_tasks WHERE agent_id IN ({marks}) AND status IN ('planned', "
                           "'pending')", agent_ids).fetchone()[0]
    done = conn.execute(f"SELECT COUNT(*), SUM(status IN ('failed', 'denied')) FROM agent_runs WHERE agent_id IN "
                        f"({marks}) AND started_at >= ?", (*agent_ids, since)).fetchone()
    return {"running": running, "waiting": waiting, "done": done[0] or 0, "failed": done[1] or 0}


def _chip(text: str, cls: str = "", title: str = "") -> str:
    return f'<span class="sl-chip {cls}"' + (f' title="{h(title)}"' if title else "") + f">{h(text)}</span>"


def _lane(number: int, title: str, who: list[str], state: str, waiting: str, running: str, done: str, result: str,
          note: str = "") -> str:
    labels = {"ok": "Kører", "busy": "Arbejder nu", "warn": "Venter", "bad": "Står stille", "idle": "Hviler"}
    agents = "".join(_chip(a, "sl-agent") for a in who)
    return (f'<div class="sl-lane sl-{state}"><div class="sl-head"><span class="sl-num">{number}</span><div>'
            f'<strong>{h(title)}</strong><div class="sl-agents">{agents}</div></div>'
            f'<span class="sl-state">{labels[state]}</span></div>'
            f'<div class="sl-cell"><div class="sl-label">Venter</div>{waiting}</div>'
            f'<div class="sl-cell sl-now"><div class="sl-label">Arbejder nu</div>{running}</div>'
            f'<div class="sl-cell"><div class="sl-label">Færdig 24 t</div>{done}</div>'
            f'<div class="sl-cell sl-result"><div class="sl-label">Resultat</div>{result}'
            + (f'<div class="sl-note">{note}</div>' if note else "") + "</div></div>")


def _big(value, caption: str = "") -> str:
    return f'<div class="sl-big">{ui.num(value)}</div>' + (f'<div class="sl-cap">{h(caption)}</div>' if caption else "")


def _running(items: list[dict]) -> str:
    if not items:
        return '<span class="sl-empty">–</span>'
    return "".join(_chip(f'{AGENT_SHORT.get(t["agent_id"], t["agent_id"])}: '
                         f'{TASK_LABELS.get(t["task_type"], t["task_type"])}', "sl-live", t.get("title") or "")
                   for t in items)


def _agent_lane(conn, number: int, title: str, agent_ids: tuple[str, ...], since: str, result: str,
                note: str = "", queue: int = 0) -> str:
    w = _work(conn, agent_ids, since)
    waiting = w["waiting"] + queue
    state = "busy" if w["running"] else "warn" if waiting else "ok" if w["done"] else "idle"
    if w["failed"] and not w["done"] - w["failed"]:
        state = "bad"
    done = _big(w["done"], "kørsler") + (f'<div class="sl-cap bad">{w["failed"]} fejlede</div>' if w["failed"] else "")
    return _lane(number, title, [AGENT_SHORT.get(a, a) for a in agent_ids], state, _big(waiting, "opgaver"),
                 _running(w["running"]), done, result, note)


def _timeline(conn, now, hours: int = 6) -> tuple[str, int]:
    """One lane per agent: every run is a block, runs at the same time sit side by side. The time axis zooms to the
    actual activity (at least 30 minutes, at most ``hours``)."""
    from datetime import datetime, timedelta
    window_start = now - timedelta(hours=hours)
    rows = conn.execute("SELECT agent_id, status, started_at, COALESCE(finished_at, ?) AS finished_at FROM agent_runs "
                        "WHERE COALESCE(finished_at, ?) >= ? ORDER BY started_at",
                        (iso(now), iso(now), iso(window_start))).fetchall()
    earliest = min((datetime.fromisoformat(r["started_at"]) for r in rows), default=now - timedelta(minutes=30))
    span_td = min(timedelta(hours=hours), max(timedelta(minutes=30), (now - earliest) * 1.08))
    start = now - span_td
    agents = [a for a in AGENT_SHORT if any(r["agent_id"] == a for r in rows)] or list(AGENT_SHORT)[:6]
    width, label_w, lane_h = 1000, 120, 26
    span = span_td.total_seconds()
    # most runs at the same moment, across all agents
    edges = sorted([(r["started_at"], 1) for r in rows] + [(r["finished_at"], -1) for r in rows],
                   key=lambda e: (e[0], -e[1]))  # a run that starts and ends in the same second still counts
    peak = current = 0
    for _, step in edges:
        current += step
        peak = max(peak, current)

    def x(moment: str) -> float:
        t = datetime.fromisoformat(moment)
        return label_w + max(0.0, min(1.0, (t - start).total_seconds() / span)) * (width - label_w - 10)

    parts, y = [], 8
    for agent in agents:
        runs = [r for r in rows if r["agent_id"] == agent]
        tracks: list[float] = []  # end x of each sub-track: overlapping runs of one agent stack
        blocks = []
        for r in runs:
            x0, x1 = x(r["started_at"]), x(r["finished_at"])
            track = next((i for i, end in enumerate(tracks) if end <= x0), None)
            if track is None:
                tracks.append(x1)
                track = len(tracks) - 1
            else:
                tracks[track] = x1
            blocks.append((x0, max(x1 - x0, 3), track, r["status"]))
        sub = max(1, len(tracks))
        h_lane = lane_h if sub == 1 else 10 * sub + 6
        parts.append(f'<text class="tl-label" x="4" y="{y + h_lane / 2 + 4:.0f}">{h(AGENT_SHORT[agent])}</text>'
                     f'<line class="tl-grid" x1="{label_w}" x2="{width - 10}" y1="{y + h_lane:.0f}" '
                     f'y2="{y + h_lane:.0f}"/>')
        bar_h = (h_lane - 6) / sub
        for x0, w, track, status in blocks:
            cls = "tl-bad" if status in ("failed", "denied") else "tl-run" if status == "running" else "tl-ok"
            parts.append(f'<rect class="{cls}" x="{x0:.1f}" y="{y + 3 + track * bar_h:.1f}" width="{w:.1f}" '
                         f'height="{max(bar_h - 2, 3):.1f}" rx="2"><title>{h(AGENT_SHORT[agent])}: {h(status)}</title>'
                         "</rect>")
        y += h_lane
    ticks = ""
    for i in range(7):
        t = start + span_td * (i / 6)
        tx = label_w + i / 6 * (width - label_w - 10)
        ticks += (f'<line class="tl-grid" x1="{tx:.0f}" x2="{tx:.0f}" y1="4" y2="{y:.0f}"/>'
                  f'<text class="tl-tick" x="{tx:.0f}" y="{y + 14:.0f}">'
                  f'{t.astimezone().strftime("%H:%M")}</text>')
    label = f"{span_td.total_seconds() / 3600:.1f} timer" if span_td >= timedelta(hours=1) else \
        f"{span_td.total_seconds() / 60:.0f} minutter"
    svg = (f'<svg class="tl" viewBox="0 0 {width} {y + 20:.0f}" role="img" aria-label="Agenternes arbejde de '
           f'seneste {label}">{ticks}{"".join(parts)}</svg>')
    legend = ('<div class="legend"><span><i class="c2"></i>færdig</span><span><i class="c3"></i>i gang</span>'
              '<span><i class="c4"></i>fejlede</span></div>')
    return svg + legend, peak


def _merged(conn, since: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'event.duplicate_merged' AND occurred_at >= ?",
                        (since,)).fetchone()[0]


def _usable_images(conn, today: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM image_candidates c JOIN image_rights x ON x.image_id = c.image_id "
                        f"WHERE {USABLE_SQL} = 1", {"today": today}).fetchone()[0]


def _autopilot_card(req: Request, pilot: int, press: int, open_items: dict) -> str:
    waiting = sum(open_items.values())
    rows = [("Autopilot", ui.badge("on" if pilot else "off", "ok" if pilot else "warn",
                                   text="Til – agenterne afgør alt selv" if pilot else "Fra")),
            ("Pressebilleder", ui.badge("on" if press else "off", "ok" if press else "",
                                        text="Arrangørens egne billeder bruges" if press else "Kun åbne licenser")),
            ("Venter på et menneske", ui.num(waiting) if waiting else "Intet")]
    body = ui.kv(rows)
    if can(req, "admin"):
        def toggle(key: str, value: int, label: str, confirm: str = "") -> str:
            return ui.post_form(req, "/orchestration/autopilot",
                                f'<input type="hidden" name="key" value="{key}"><input type="hidden" name="value" '
                                f'value="{value}">' + ui.button(label, small=True), confirm=confirm, cls="inline")
        body += '<div class="section-gap">' + toggle("autopilot", 0 if pilot else 1,
                                                       "Slå autopilot fra" if pilot else "Slå autopilot til")
        body += " " + toggle("auto_press_images", 0 if press else 1,
                             "Brug kun åbne licenser" if press else "Brug arrangørernes pressebilleder",
                             "" if press else "Billedagenten bruger så arrangørens/stedets eget promoveringsbillede "
                             "til netop det event – krediteret, til to måneder efter eventet, og fjernet hvis nogen "
                             "beder om det. Det er din juridiske beslutning. Fortsæt?") + "</div>"
    body += ('<p class="small muted section-gap">Med autopilot lægger dataforvalteren dubletter sammen, godkender '
             "rettelser fra officielle kilder, lukker artikler chefredaktøren ikke kunne godkende, og billedagenten "
             "afgør billedrettigheder. Kilde-spejderen finder nye kilder, kilde-vagten sætter døde kilder på pause, "
             "og SoMe-agenten skriver opslag.</p>")
    return ui.card("Autopilot", body)


def orchestration_autopilot(req: Request) -> Response:
    s = cc(req)
    key = req.field("key", limit=40)
    value = req.field("value", limit=2)

    def run() -> str:
        if key not in ("autopilot", "auto_press_images") or value not in ("0", "1"):
            raise ValueError("Ukendt indstilling")
        AgentSettings(s.conn).set(key, int(value), actor=actor(req), now=s.clock())
        names = {"autopilot": "Autopilot", "auto_press_images": "Pressebilleder"}
        return f"{names[key]} er slået {'til' if value == '1' else 'fra'}."

    return act("/orchestration", run)


def orchestration(req: Request) -> Response:
    s = cc(req)
    now = s.clock()
    today = now.astimezone().date().isoformat()
    since = iso(now - timedelta(days=1))
    st = _stats(s.conn, today)
    conn = s.conn
    research = st["research"]
    verified = research.get("verified", 0) + research.get("partially_verified", 0)
    content = st["content"]
    opp = st["opportunities"]
    in_production = sum(content.get(k, 0) for k in ("drafting", "in_review", "revision_requested"))
    agent_next = (st["schedules"].get("agents:cycle") or {}).get("next_run_at")
    workers = int(AgentSettings(conn).get("max_concurrent_tasks"))
    pilot = int(AgentSettings(conn).get("autopilot"))
    press = int(AgentSettings(conn).get("auto_press_images"))

    # lane 1: sources
    ingest_running = [dict(r) for r in conn.execute(
        "SELECT payload_json FROM jobs WHERE job_type = 'ingest_source' AND state = 'running'")]
    ingest_waiting = conn.execute("SELECT COUNT(*) FROM jobs WHERE job_type = 'ingest_source' AND state IN ('queued', "
                                  "'retry')").fetchone()[0]
    ingest_done = conn.execute("SELECT COUNT(*), SUM(status = 'failed') FROM source_runs WHERE started_at >= ?",
                               (since,)).fetchone()
    source_chips = "".join(_chip(f'{x["name"] or x["source_id"]} · {x["upcoming"]}',
                                 "" if x["active"] else "sl-off") for x in st["sources"][:8])
    scouts = _work(conn, ("source-scout", "source-watch"), since)
    running_sources = "".join(_chip(json.loads(r["payload_json"]).get("source_id", "kilde"), "sl-live")
                              for r in ingest_running) + _running(scouts["running"]) if (
        ingest_running or scouts["running"]) else '<span class="sl-empty">–</span>'
    web = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM web_sources GROUP BY status")}
    lanes = [_lane(1, "Kilder henter events", ["Hentning", "Kilde-spejder", "Kilde-vagt"],
                   "busy" if ingest_running or scouts["running"] else "warn" if ingest_waiting else
                   "ok" if ingest_done[0] else "idle",
                   _big(ingest_waiting, "kilder i kø"), running_sources,
                   _big(ingest_done[0] or 0, "hentninger") + (f'<div class="sl-cap bad">{ingest_done[1]} fejlede</div>'
                                                             if ingest_done[1] else ""),
                   _big(st["upcoming"], "kommende events") + f'<div class="sl-chips">{source_chips}</div>',
                   f"{web.get('active', 0)} webkilder fundet af spejderen"
                   + (f", {web['paused']} på pause" if web.get("paused") else "") + ".")]
    lanes.append(_agent_lane(conn, 2, "Geografi placerer events på sites", ("geo-distribution",), since,
                             _big(st["placed"], "placeret på et site")
                             + (f'<div class="sl-cap warn">{st["upcoming"] - st["placed"]} uden site</div>'
                                if st["upcoming"] > st["placed"] else ""),
                             "Efter hver hentning og hver time; uden koordinater efter by."))
    lanes.append(_agent_lane(conn, 3, "Research verificerer fakta selv", ("event-research", "event-enrichment"),
                             since, _big(verified, "verificeret")
                             + f'<div class="sl-cap">{research.get("unverified", 0)} kunne ikke bekræftes</div>',
                             "Titel og dato skal stå på arrangørens egen side.", queue=st["intake_queue"]))
    open_items = autopilot.open_items(conn)
    lanes.append(_agent_lane(conn, 4, "Dataforvalteren afgør tvivlsspørgsmål", ("data-steward",), since,
                             _big(open_items["duplicates"] + open_items["proposals"], "venter")
                             + f'<div class="sl-cap">{_merged(conn, since)} dubletter lagt sammen i dag</div>',
                             "Dubletter, rettelser fra andre kilder, fastlåste udkast og billetlinks – uden et menneske."
                             if pilot else "Slås til med autopilot nedenfor."))
    deferred = "".join(f"<li>{h(r)}</li>" for r in st["deferred"][:2] if r)
    lanes.append(_agent_lane(conn, 5, "Redaktionschefen vælger historier", ("trend-intelligence", "editorial-director"),
                             since, _big(opp.get("selected", 0) + opp.get("in_production", 0) + opp.get("produced", 0),
                                         "udvalgt")
                             + f'<div class="sl-cap">{opp.get("proposed", 0)} udskudt</div>'
                             + (f'<ul class="sl-why">{deferred}</ul>' if deferred else "")))
    lanes.append(_agent_lane(conn, 6, "Journalist, SEO, GEO og billeder", ("journalist", "seo", "geo",
                                                                          "image-research", "image-rights"), since,
                             _big(in_production, "under arbejde")
                             + (f'<div class="sl-cap warn">{content.get("unresolved", 0)} holdt tilbage</div>'
                                if content.get("unresolved") else "")
                             + f'<div class="sl-cap">{_usable_images(conn, today)} billeder godkendt</div>'))
    lanes.append(_agent_lane(conn, 7, "Chefredaktøren godkender", ("editor-in-chief",), since,
                             _big(st["agent_written"], "godkendt af agenten")
                             + f'<div class="sl-cap">{content.get("approved", 0)} artikler klar i alt</div>',
                             "12 kontroller. Artikler der fejler en kontrol, udgives ikke"
                             + (" og lukkes efter et døgn." if pilot else " og venter på et menneske.")))
    site_chips = "".join(_chip(f'{x["name"] or x["domain"]} · {x["events"]} events',
                               "" if x["active"] else "sl-off") for x in st["sites"])
    lanes.append(_lane(8, "Sitene viser det", ["Websites"], "ok" if any(x["events"] for x in st["sites"]) else "idle",
                       '<span class="sl-empty">–</span>', '<span class="sl-empty">–</span>',
                       '<span class="sl-empty">–</span>',
                       f'<div class="sl-chips">{site_chips or "Ingen sites"}</div>',
                       "Hvert site viser de events og artikler, der ligger i dets område."))
    posts = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM social_posts WHERE created_at >= ? GROUP "
                                              "BY status", (since,))}
    live_channels = conn.execute("SELECT COUNT(*) FROM social_channels WHERE live = 1").fetchone()[0]
    lanes.append(_agent_lane(conn, 9, "Sociale medier", ("social-media",), since,
                             _big(posts.get("posted", 0), "opslag sendt i dag")
                             + f'<div class="sl-cap">{posts.get("queued", 0)} i kø · {live_channels} kanal(er) live</div>'
                             + (f'<div class="sl-cap bad">{posts["failed"]} fejlede</div>' if posts.get("failed") else ""),
                             '<a href="/settings/social">Forbind Facebook og Instagram</a>'))
    board = ('<div class="sl-board" aria-label="Kæden fra kilde til site">' + "".join(lanes) + "</div>")

    timeline, peak = _timeline(conn, now)
    running_now = conn.execute("SELECT COUNT(*) FROM agent_tasks WHERE status IN ('assigned', 'running')").fetchone()[0]
    run_card = (ui.kv([("Agenter der arbejder nu", f"{ui.num(running_now)} af højst {workers}"),
                       ("Mest samtidigt", ui.num(peak)),
                       ("Næste agentrunde", ui.fmt_time(agent_next) if agent_next else "–")])
                + f'<p class="small muted">Antal samtidige agenter ændres under <a href="/settings/agents">Agent '
                  f"settings</a> (max_concurrent_tasks).</p>")
    if can(req, "admin"):
        run_card += ui.post_form(req, "/orchestration/run",
                                 ui.button("Kør redaktionen nu", kind="primary", icon_name="refresh")
                                 + '<p class="small muted">Henter events, placerer dem, lader agenterne arbejde og '
                                   "planlægger artikler – i baggrunden. Opdatér siden om et par minutter.</p>", cls="")
    agents_rows = [[ui.link(f"/agents/{a['agent_id']}", a.get("name") or a["agent_id"]),
                    ui.badge("on" if a["enabled"] else "off", "ok" if a["enabled"] else "",
                             text="aktiv" if a["enabled"] else "slukket"),
                    f'{ui.num(a.get("completed") or 0)} ok' + (f' · <span class="bad">{ui.num(a["failed"])} fejl</span>'
                                                               if a.get("failed") else "")]
                   for a in s.agents()]
    body = (ui.page_head("Orkestrering", eyebrow="AGENT OPERATIONS", text=(
        "Hele kæden fra kilde til site som swimlanes: hvad der venter, hvem der arbejder lige nu, hvad der er nået "
        "det seneste døgn – og nedenunder agenternes arbejde side om side."),
        actions='<a class="btn" href="/orchestration">' + ui.icon("refresh") + "Opdatér</a>")
            + board
            + '<div class="grid cols-3 section-gap">'
            + ui.card("Agenternes arbejde", timeline, cls="span-2",
                      sub="Hver blok er én kørsel; blokke over hinanden kørte samtidig. Tidsaksen zoomer til "
                          "aktiviteten (højst 6 timer).")
            + "<div>" + _autopilot_card(req, pilot, press, open_items)
            + '<div class="section-gap">' + ui.card("Redaktionen", run_card) + "</div>"
            + '<div class="section-gap">' + ui.card("Agenterne", ui.table(["Agent", "Status", "Kørsler"], agents_rows),
                                                    flush=True, sub="Klik for at se og redigere instruktioner")
            + "</div></div></div>")
    return render(req, "Orkestrering", body, (("Orkestrering", ""),))


def orchestration_run(req: Request) -> Response:
    s = cc(req)

    def run() -> str:
        now = iso(s.clock())
        with transaction(s.conn):
            count = s.conn.execute("UPDATE schedules SET next_run_at = ? WHERE enabled = 1 AND (schedule_id = "
                                   "'agents:cycle' OR schedule_id LIKE 'ingest:%' OR schedule_id LIKE 'editorial:%')",
                                   (now,)).rowcount
            audit.record(s.conn, actor(req), "editorial.run_now", "schedule", "all", {"schedules": count}, s.clock())
        env = dict(os.environ, PYTHONPATH=str(s.root / "src"), PYTHONIOENCODING="utf-8",
                   EVENT_UNIVERSE_DB=str(s.settings.database_path))
        subprocess.Popen([sys.executable, str(s.root / "tools" / "scheduled_run.py")], cwd=s.root, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (f"Redaktionen er sat i gang ({count} kørsler). Tallene på siden opdateres, efterhånden som "
                "agenterne arbejder – opdatér om et par minutter.")

    return act("/orchestration", run)
