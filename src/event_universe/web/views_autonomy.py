"""Control Center pages for the autonomous parts: web sources (found by the Source Scout or added by hand) and the
social media connection (Facebook pages and Instagram accounts per site)."""
from __future__ import annotations

from datetime import date

from . import ui
from .base import act, actor, can, cc, render
from .http import Request, Response
from .ui import h
from .. import social, web_sources
from ..sites import SiteRegistry

STATUS = {"active": ("ok", "Aktiv"), "paused": ("warn", "På pause"), "rejected": ("bad", "Fravalgt")}


# -- web sources ---------------------------------------------------------------------------------------------------

def websources(req: Request) -> Response:
    s = cc(req)
    conn = s.conn
    rows = []
    for r in conn.execute("SELECT w.*, e.name FROM web_sources w JOIN event_sources e ON e.source_id = w.source_id "
                          "ORDER BY w.status, w.events_found DESC, w.source_id"):
        tone, label = STATUS[r["status"]]
        control = ""
        if can(req, "admin"):
            target = "pause" if r["status"] == "active" else "resume"
            control = ui.action_button(req, f"/websources/{target}", "Sæt på pause" if target == "pause" else "Genstart",
                                       fields={"source_id": r["source_id"]})
        rows.append([ui.link(f"/sources/{r['source_id']}", r["name"]), ui.ext_link(r["start_url"], r["start_url"]),
                     "iCal" if r["method"] == "ical" else "JSON-LD/side",
                     ui.badge(r["status"], tone, text=label) + (f'<div class="small muted">{h(r["note"])}</div>'
                                                                if r["note"] else ""),
                     ui.num(r["events_found"]) + (f' <span class="bad small">{r["failures"]} dårlige kørsler</span>'
                                                  if r["failures"] else ""),
                     ui.fmt_time(r["last_checked_at"]) if r["last_checked_at"] else "–",
                     h(r["found_by"].replace("agent:", "")) + f'<div class="small muted">{h(r["found_via"][:120])}</div>',
                     control])
    table = ui.table(["Kilde", "Adresse", "Metode", "Status", "Events", "Sidst hentet", "Fundet af", ""], rows,
                     empty_text="Ingen webkilder endnu",
                     empty_hint="Kilde-spejderen leder selv, når autopilot er slået til. Du kan også tilføje en her.")
    probes = ui.table(["Website", "Resultat", "Hvornår"], [
        [h(p["host"]), ("Tilføjet" if p["result"] == "added" else "Ingen brugbare events") +
         f'<div class="small muted">{h(p["detail"][:160])}</div>', ui.fmt_time(p["probed_at"])]
        for p in conn.execute("SELECT * FROM source_probes ORDER BY probed_at DESC LIMIT 25")],
        empty_text="Spejderen har ikke kigget på nogen websites endnu")
    add = ""
    if can(req, "admin"):
        add = ui.card("Tilføj eller test en kilde", ui.post_form(req, "/websources/add",
            ui.field("url", "Adresse på eventsiden", placeholder="https://eksempel.dk/program", required=True,
                     help_text="Siden med arrangørens kommende events, eller et iCal-feed (.ics).")
            + ui.field("name", "Navn", placeholder="fx Spillestedet")
            + ui.field("city", "By", placeholder="fx København",
                       help_text="Bruges når siden ikke selv skriver byen.")
            + ui.button("Test", name="mode", value="test", icon_name="search") + " "
            + ui.button("Tilføj som kilde", name="mode", value="add", kind="primary", icon_name="plus"), cls=""),
            sub="Event Universe læser kun de data, siden selv udgiver i struktureret form (schema.org-events eller "
                "iCal) og respekterer robots.txt.")
    body = (ui.page_head("Webkilder", eyebrow="EVENT INTELLIGENCE", text=(
        "Websites der selv udgiver deres events. Kilde-spejderen finder dem blandt arrangørerne af de events, vi "
        "allerede kender, og på en startliste over danske spillesteder og kulturhuse; kilde-vagten sætter dem på "
        "pause, hvis de holder op med at virke."))
            + ui.card("Webkilder", table, flush=True)
            + '<div class="grid cols-2 section-gap">' + add + ui.card("Spejderens seneste fund", probes, flush=True)
            + "</div>")
    return render(req, "Webkilder", body, (("Webkilder", ""),))


def websources_post(req: Request) -> Response:
    s = cc(req)
    action = req.params["action"]
    who = actor(req)

    def run() -> str:
        if action in ("pause", "resume"):
            web_sources.set_status(s.conn, req.field("source_id", limit=80), "paused" if action == "pause" else "active",
                                   actor=who, note="sat på pause i Control Center" if action == "pause" else "",
                                   now=s.clock())
            return "Kilden er sat på pause." if action == "pause" else "Kilden er aktiv igen."
        if action != "add":
            raise ValueError("Ukendt handling")
        url = req.field("url", limit=500).strip()
        city = req.field("city", limit=100).strip() or None
        result = web_sources.probe(s.conn, url, city=city)
        found = result["events"]
        if not found:
            raise ValueError("Ingen kommende events fundet på siden" + (f": {result['error']}" if result["error"]
                                                                       else " (siden udgiver ikke strukturerede "
                                                                            "eventdata)."))
        examples = ", ".join(f"{e.title} ({e.start_datetime[:10]})" for e in found[:3])
        summary = (f"{len(found)} kommende events fundet, {result['in_area']} i et sites område. Fx {examples}.")
        if req.field("mode", limit=10) != "add":
            return "Test: " + summary
        source_id = web_sources.add(s.conn, result["url"], result["method"], name=req.field("name", limit=200).strip()
                                    or web_sources.host_of(result["url"]), actor=who, city=city,
                                    found_via="tilføjet i Control Center", now=s.clock())
        return f"Kilden {source_id} er tilføjet og hentes automatisk. {summary}"

    return act("/websources", run)


# -- featured / sponsored content -----------------------------------------------------------------------------------

def featured_admin(req: Request) -> Response:
    from .. import featured
    s = cc(req)
    sites = SiteRegistry(s.conn).list()
    today = s.clock().astimezone().date()
    edit_id = req.arg("edit")
    current = featured.get(s.conn, edit_id) if edit_id else None
    rows = []
    for f in featured.listing(s.conn):
        running = f["status"] == "active" and f["starts_on"] <= today.isoformat() <= f["ends_on"]
        state = ("ok", "Vises nu") if running else ("", "Stoppet") if f["status"] == "stopped" else \
            ("warn", "Planlagt") if f["starts_on"] > today.isoformat() else ("", "Udløbet")
        actions = ""
        if can(req, "editor"):
            actions = (f'<a class="btn sm" href="/featured?edit={h(f["feature_id"])}">Ret</a> '
                       + (ui.action_button(req, "/featured/stop", "Stop", fields={"feature_id": f["feature_id"]})
                          if f["status"] == "active" else ""))
        rows.append([h(f["headline"]) + f'<div class="small muted">{h(f["site_name"] or f["domain"])}</div>',
                     ui.badge("sp", "info", text=f"Sponsoreret · {f['sponsor']}") if f["sponsored"] else
                     ui.badge("pick", "", text="Eget valg"),
                     f'{h(f["starts_on"])} – {h(f["ends_on"])}', ui.badge(state[1], state[0], text=state[1]), actions])
    now_showing = []
    for site in sites:
        item = featured.slot(s.conn, {"site_id": site.site_id, "domain": site.domain, "active": site.active,
                                      "radius_km": site.radius_km}, today)
        who = {"sponsored": "Sponsoreret", "pick": "Dit valg", "auto_article": "Agentens valg (artikel)",
               "auto_event": "Agentens valg (event)"}.get(item["kind"], "") if item else "Intet"
        now_showing.append([h(site.name or site.domain), h(who), h(item["headline"]) if item else "–"])
    form = ""
    if can(req, "editor"):
        c = current or {}
        days = ((date.fromisoformat(c["ends_on"]) - date.fromisoformat(c["starts_on"])).days + 1) if c else 7
        form = ui.card("Ret indhold" if current else "Nyt indhold til forsiden", ui.post_form(req, "/featured/save",
            (f'<input type="hidden" name="feature_id" value="{h(c.get("feature_id", ""))}">')
            + ui.select("site_id", "Site", [(x.site_id, x.name or x.domain) for x in sites], c.get("site_id", ""),
                        blank=None)
            + '<div class="field"><label><input type="checkbox" name="sponsored" value="1"'
            + (" checked" if c.get("sponsored", 1) else "") + "> Sponsoreret (vises som “Sponsoreret” og går altid "
              "forrest)</label></div>"
            + ui.field("sponsor", "Sponsor", c.get("sponsor", ""), help_text="Vises ved indholdet, fx firmanavnet.")
            + ui.field("headline", "Overskrift", c.get("headline", ""), required=True)
            + ui.field("introduction", "Kort intro (vises på forsiden)", c.get("introduction", ""), kind="textarea")
            + ui.field("body", "Artikel", c.get("body", ""), kind="textarea",
                       help_text="Tom linje = nyt afsnit. ## i starten af en linje = mellemrubrik.")
            + ui.field("image_url", "Billede (https-adresse)", c.get("image_url", ""))
            + ui.field("link_url", "Link (https-adresse)", c.get("link_url", ""))
            + ui.field("link_text", "Linktekst", c.get("link_text", ""), placeholder="fx Køb billet")
            + ui.field("starts_on", "Start", c.get("starts_on", today.isoformat()), kind="date")
            + ui.field("days", "Varighed (dage)", days, kind="number", attrs='min="1" max="365"')
            + ui.button("Gem", kind="primary", icon_name="publish"), cls=""))
    body = (ui.page_head("Fremhævet og sponsoreret", eyebrow="SITE MANAGEMENT", text=(
        "Pladsen under “Ugens udvalgte” på forsiden. Sponsoreret indhold går altid forrest, derefter dit eget valg; "
        "er der intet, vælger agenten selv den nyeste artikel med billede (ellers ugens mest komplette event)."))
            + '<div class="grid cols-2">' + form + "<div>"
            + ui.card("Vises lige nu", ui.table(["Site", "Hvem valgte", "Indhold"], now_showing), flush=True)
            + '<div class="section-gap">' + ui.card("Alt indhold", ui.table(
                ["Overskrift", "Type", "Periode", "Status", ""], rows, empty_text="Intet endnu"), flush=True)
            + "</div></div></div>")
    return render(req, "Fremhævet og sponsoreret", body, (("Fremhævet og sponsoreret", ""),))


def featured_post(req: Request) -> Response:
    from .. import featured
    s = cc(req)
    action = req.params["action"]

    def run() -> str:
        if action == "stop":
            featured.stop(s.conn, req.field("feature_id", limit=60), actor=actor(req), now=s.clock())
            return "Indholdet er stoppet."
        if action != "save":
            raise ValueError("Ukendt handling")
        data = {k: req.field(k, limit=20000 if k == "body" else 2000) for k in (
            "site_id", "sponsor", "headline", "introduction", "body", "image_url", "link_url", "link_text",
            "starts_on", "days")}
        data["sponsored"] = req.field("sponsored", limit=2) == "1"
        featured.save(s.conn, data, actor=actor(req), feature_id=req.field("feature_id", limit=60) or None,
                      now=s.clock())
        return "Gemt. Det vises på forsiden i den valgte periode (inden for et par minutter)."

    return act("/featured", run)


# -- social media ------------------------------------------------------------------------------------------------

def _step(number: int, title: str, state: str, body: str) -> str:
    from .views_ops import _wizard_step
    return _wizard_step(number, title, state, body)


def social_settings(req: Request) -> Response:
    from .views_ops import _settings_tabs
    s = cc(req)
    backup_dir = s.settings.backup_dir
    saved = social.load(backup_dir)
    connected = bool(saved["user_token"] and saved["pages"])
    admin = can(req, "admin")
    sites = SiteRegistry(s.conn).list()
    channels = {(c["site_id"], c["network"]): c for c in social.channels(s.conn)}

    def form(step: str, inner: str, confirm: str = "") -> str:
        return ui.post_form(req, "/settings/social", f'<input type="hidden" name="step" value="{step}">' + inner,
                            confirm=confirm, cls="")

    guide = ('<ol class="list small">'
             f'<li>Gå til {ui.ext_link("https://developers.facebook.com/apps", "Meta for Developers → My Apps")} og '
             "klik <strong>Create App</strong>. Vælg <em>Other</em> → <em>Business</em> og giv appen et navn "
             "(fx Event Universe).</li>"
             "<li>Åbn appens <strong>App settings → Basic</strong> og kopiér <strong>App ID</strong> og "
             "<strong>App Secret</strong>.</li>"
             f'<li>Åbn {ui.ext_link("https://developers.facebook.com/tools/explorer", "Graph API Explorer")}, vælg '
             "din app, vælg <em>User Token</em> og tilføj tilladelserne "
             + ", ".join(f"<code>{p}</code>" for p in social.PERMISSIONS)
             + ". Klik <strong>Generate Access Token</strong>, vælg dine Facebook-sider (og Instagram-konti) og "
               "kopiér nøglen.</li>"
             "<li>Indsæt de tre værdier herunder. Nøglen byttes til en langtidsnøgle; sidernes nøgler udløber "
             "ikke.</li></ol>"
             '<p class="small muted">Instagram skal være en professionel konto (Business eller Creator), der er '
             "koblet til Facebook-siden. Appen kan blive i udviklertilstand, når den kun poster på dine egne "
             "sider.</p>")
    step1 = guide
    if connected:
        step1 = (ui.kv([("Forbundet som", h(saved["user_name"] or "–")), ("Sider", ui.num(len(saved["pages"]))),
                        ("Instagram-konti", ui.num(sum(1 for p in saved["pages"].values() if p.get("instagram")))),
                        ("Forbundet", ui.fmt_time(saved["connected_at"]) if saved["connected_at"] else "–"),
                        ("Gemt i", f"<code>{h(social.settings_file(backup_dir))}</code>")])
                 + '<details class="section-gap"><summary>Forbind igen</summary>' + guide)
    if admin:
        step1 += form("connect", ui.field("app_id", "App ID", saved["app_id"], required=True)
                      + ui.field("app_secret", "App Secret", kind="password", required=True)
                      + ui.field("token", "Adgangsnøgle (User Token)", kind="password", required=True)
                      + ui.button("Forbind", kind="primary", icon_name="refresh"))
    if connected:
        step1 += "</details>"
    out = _step(1, "Forbind Meta (Facebook og Instagram)", "done" if connected else "todo", step1)

    accounts = social.accounts(backup_dir)
    rows = []
    for site in sites:
        cells = [h(site.name or site.domain)]
        for network in social.NETWORKS:
            options = [(a["account_id"], a["name"]) for a in accounts if a["network"] == network]
            current = channels.get((site.site_id, network))
            if admin and options:
                cells.append(form("channel", f'<input type="hidden" name="site_id" value="{h(site.site_id)}">'
                                  f'<input type="hidden" name="network" value="{network}">'
                                  + ui.select("account_id", "Facebook-side" if network == "facebook" else "Instagram",
                                              options, current["account_id"] if current else "", blank="– ingen –")
                                  + ui.button("Gem", small=True)))
            else:
                cells.append(h(current["account_name"]) if current else '<span class="muted">–</span>')
        rows.append(cells)
    step2 = ("<p>Vælg hvilken Facebook-side og Instagram-konto hvert site skal bruge.</p>"
             + ui.table(["Site", "Facebook", "Instagram"], rows, empty_text="Ingen sites endnu"))
    out += _step(2, "Vælg sider pr. site", "done" if channels else ("todo" if connected else "wait"), step2)

    live_rows = []
    for c in social.channels(s.conn):
        control = ""
        if admin:
            control = form("live", f'<input type="hidden" name="site_id" value="{h(c["site_id"])}">'
                           f'<input type="hidden" name="network" value="{h(c["network"])}">'
                           f'<input type="hidden" name="live" value="{0 if c["live"] else 1}">'
                           f'<input type="number" name="max_per_day" min="0" max="20" value="{c["max_posts_per_day"]}" '
                           'aria-label="Opslag pr. dag"> '
                           + ui.button("Stop opslag" if c["live"] else "Start opslag", small=True,
                                       kind="" if c["live"] else "primary"),
                           confirm="" if c["live"] else "SoMe-agenten poster så selv på denne kanal. Fortsæt?")
        live_rows.append([h(c["site_name"] or c["domain"]), h(c["network"].title()), h(c["account_name"]),
                          ui.badge("on" if c["live"] else "off", "ok" if c["live"] else "warn",
                                   text="Poster automatisk" if c["live"] else "Kun forslag"),
                          f'{c["max_posts_per_day"]} pr. dag', control])
    step3 = ("<p>Når en kanal er sat til at poste, sender systemet SoMe-agentens opslag af sig selv (højst det "
             "valgte antal om dagen). Indtil da kan du se, hvad den ville poste, herunder.</p>"
             + ui.table(["Site", "Netværk", "Konto", "Status", "Grænse", ""], live_rows,
                        empty_text="Ingen kanaler valgt endnu"))
    out += _step(3, "Slå automatiske opslag til", "done" if any(c["live"] for c in channels.values()) else
                 ("todo" if channels else "wait"), step3)

    labels = {"queued": ("warn", "I kø"), "posted": ("ok", "Sendt"), "failed": ("bad", "Fejlede"),
              "skipped": ("", "Ikke sendt")}
    posts = ui.table(["Oprettet", "Site", "Netværk", "Opslag", "Status"], [
        [ui.fmt_time(p["created_at"]), h(p["domain"]), h(p["network"].title()),
         f'<div class="small">{h(p["message"][:220])}</div>' + (ui.ext_link(p["link"], "link") if p["link"] else ""),
         ui.badge(p["status"], labels[p["status"]][0], text=labels[p["status"]][1])
         + (f'<div class="small bad">{h(p["error"][:160])}</div>' if p["error"] else "")]
        for p in social.recent_posts(s.conn, 40)], empty_text="Ingen opslag endnu",
        empty_hint="SoMe-agenten skriver opslag, når autopilot er slået til og en kanal er valgt.")
    out += '<div class="section-gap">' + ui.card("Seneste opslag", posts, flush=True) + "</div>"
    if admin and (connected or saved["app_id"]):
        out += '<div class="section-gap">' + form("forget", ui.button("Glem Meta-forbindelsen", icon_name="refresh"),
                                                  confirm="Glem nøglerne på denne PC? Kanalerne stopper med at "
                                                          "poste.") + "</div>"
    body = (ui.page_head("Sociale medier", eyebrow="PLATFORM", text="Facebook-sider og Instagram-konti til sitene. "
                         "SoMe-agenten skriver opslagene om nye artikler og de kommende dages events.")
            + _settings_tabs("social") + out)
    return render(req, "Sociale medier", body, (("Sociale medier", ""),))


def social_post(req: Request) -> Response:
    s = cc(req)
    backup_dir = s.settings.backup_dir
    step = req.field("step", limit=40)
    who = actor(req)

    def run() -> str:
        if step == "forget":
            social.forget(backup_dir)
            s.conn.execute("UPDATE social_channels SET live = 0")
            s.conn.commit()
            return "Meta-forbindelsen er glemt; ingen kanaler poster."
        if step == "connect":
            data = social.Meta().connect(req.field("app_id", limit=40), req.field("app_secret", limit=200),
                                         req.field("token", limit=2000))
            social.save(backup_dir, data)
            return f"Forbundet. {len(data['pages'])} Facebook-side(r) fundet. Vælg nu sider pr. site i trin 2."
        site_id, network = req.field("site_id", limit=80), req.field("network", limit=20)
        if step == "channel":
            account_id = req.field("account_id", limit=80)
            name = next((a["name"] for a in social.accounts(backup_dir) if a["network"] == network
                         and a["account_id"] == account_id), "")
            if account_id and not name:
                raise ValueError("Ukendt konto")
            social.set_channel(s.conn, site_id, network, account_id, name, actor=who, now=s.clock())
            return "Kanalen er gemt." if account_id else "Kanalen er fjernet."
        if step == "live":
            live = req.field("live", limit=2) == "1"
            try:
                per_day = max(0, min(20, int(req.field("max_per_day", limit=3) or 3)))
            except ValueError:
                per_day = 3
            social.set_live(s.conn, site_id, network, live, actor=who, max_per_day=per_day, now=s.clock())
            return "Kanalen poster nu automatisk." if live else "Automatiske opslag er stoppet."
        raise ValueError("Ukendt trin")

    return act("/settings/social", run)
