"""Control Center → Gå live: one guided page that takes a website from imported content to live on the internet,
and the inbox for the public contact form.

Steps: (1) import the old website (optional), (2) company details and contact form, (3) read and approve the legal
texts and the ad setup, (4) status check (everything green), (5) go live: the site is marked live (indexing and ads
allowed), the automatic runs are ensured and the domain is moved to this PC through Cloudflare (old DNS records are
backed up first). Nothing legal is ever written by the system: imported texts are the owner's own, and the only new
text (the contact form section of the privacy policy) is shown for approval like everything else."""
from __future__ import annotations

import json
import re

from . import ui
from .base import act, actor, can, cc, render
from .http import Request, Response
from .ui import h
from .. import contact, site_config as sc, site_management as sm
from ..importers import eventcph
from ..site_management import advertising, legal, status as st
from ..sites import SiteRegistry

BLOCKING = (st.MISSING, st.ERROR, st.NOT_CONFIGURED, st.BLOCKED)
GUIDE_KINDS = ("legal", "ads", "seo")
_CVR = re.compile(r"^\d{8}$")


def _store(req: Request) -> sc.ConfigStore:
    return sc.ConfigStore(cc(req).conn, cc(req).clock)


def _site(req: Request, site_id: str = ""):
    sites = SiteRegistry(cc(req).conn).list()
    if not sites:
        return None, []
    wanted = site_id or req.arg("site")
    site = next((s for s in sites if s.site_id == wanted), None) or next(
        (s for s in sites if s.domain == "eventcph.dk"), sites[0])
    return site, sites


def _pending(store: sc.ConfigStore, site_id: str) -> list[dict]:
    scope = f"site:{site_id}"
    return [r for r in store.pending() if r["scope"] == scope and r["kind"] in GUIDE_KINDS]


def _effective(store: sc.ConfigStore, site_id: str, kind: str, pending: list[dict]) -> dict:
    replace = {(r["scope"], r["kind"]): json.loads(r["data_json"]) for r in pending}
    return store.effective(site_id, kind, replace=replace)["data"]


def _imported(conn, site_id: str) -> dict[str, int]:
    return {r[0]: r[1] for r in conn.execute("SELECT target_type, COUNT(*) FROM import_links WHERE site_id = ? GROUP BY "
                                             "target_type", (site_id,))}


def _live(store: sc.ConfigStore, site_id: str) -> bool:
    return store.effective(site_id, "settings")["data"].get("public_status") == "live"


def _status_items(req: Request, site) -> list[dict]:
    from .views_website import _render, seo_report
    store, settings = _store(req), cc(req).settings
    live = _live(store, site.site_id)
    # going live activates an inactive site, so that is not something missing here
    reasons = [r for r, on in (("Shadow Mode is on and the site is not live", settings.shadow_mode and not live),
                               ("staging installation", settings.environment == "staging")) if on]
    return st.site_status(store, site, today=cc(req).clock().astimezone().date(),
                          render=lambda path: _render(req, site, path)[:2], seo_check=seo_report,
                          indexable=not reasons, noindex_reason=", ".join(reasons),
                          live=live and settings.environment != "staging")


def _upcoming_in_area(conn, site_id: str, today) -> int:
    """Upcoming events that will be on the site once it is live (the site is not active yet, so nothing is linked)."""
    from ..distribution import NON_DISTRIBUTABLE
    from ..placement import in_area
    marks = ", ".join("?" for _ in NON_DISTRIBUTABLE)
    rows = conn.execute("SELECT event_id FROM events WHERE (start_date >= ? OR substr(COALESCE(end_datetime, ''), 1, "
                        f"10) >= ?) AND event_status NOT IN ({marks}) LIMIT 5000",
                        (today.isoformat(), today.isoformat(), *NON_DISTRIBUTABLE)).fetchall()
    return sum(1 for (event_id,) in rows if in_area(conn, site_id, event_id))


def _blocking(items: list[dict]) -> list[dict]:
    # "inactive" is fixed by going live; the robots item is only blocked until then
    return [i for i in items if i["status"] in BLOCKING and not (i["key"] == "robots")]


def _step(number: int, title: str, state: str, body: str) -> str:
    tone, text = {"done": ("ok", "Færdig"), "todo": ("warn", "Mangler"), "wait": ("plain", "Venter"),
                  "optional": ("plain", "Valgfrit")}[state]
    if state == "wait":
        body = '<p class="small muted">Gør de forrige trin færdige først.</p>' + body
    return '<div class="section-gap">' + ui.card(f"{number}. {title}", body, actions=ui.badge(state, tone, text=text)) \
        + "</div>"


def _form(req: Request, site, action: str, inner: str, confirm: str = "") -> str:
    return ui.post_form(req, f"/golive/{action}", f'<input type="hidden" name="site" value="{h(site.site_id)}">'
                        + inner, confirm=confirm, cls="")


def _doc_html(doc: dict) -> str:
    new = any(s["id"] == contact.SECTION_ID for s in doc["sections"])
    note = (f'<p class="small">{ui.badge("new", "warn", text="Ny tekst")} Afsnittet <strong>Kontaktformular</strong> er '
            "skrevet af systemet til den nye kontaktformular. Læs det, og ret det under Legal &amp; Compliance, hvis "
            "det ikke passer.</p>" if new else "")
    problems = "".join(f'<div class="notice err small">{h(p)}</div>' for p in doc["problems"])
    return (f'<details class="disclosure"><summary><strong>{h(doc["title"])}</strong> <span class="small muted">'
            f'{h(doc["path"])} · version {h(doc["version"] or "–")}</span></summary>{problems}{note}'
            f'<div class="prose small">{legal.document_html(doc, heading_level=4)}</div></details>')


def golive(req: Request) -> Response:
    s = cc(req)
    site, sites = _site(req)
    head = ui.page_head("Gå live", eyebrow="SITE MANAGEMENT", text=(
        "Fra importeret indhold til et website på internettet: hent indholdet, udfyld firmaoplysninger, godkend "
        "teksterne, se at alt er grønt, og gå live. Hvert trin kan tages om."))
    if site is None:
        return render(req, "Gå live", head + ui.card("", "<p>Opret et site under Sites først.</p>"), (("Gå live", ""),))
    picker = ('<form method="get" class="filters" action="/golive">' + ui.select(
        "site", "Website", [(x.site_id, f"{x.name or x.domain} ({x.domain})") for x in sites], site.site_id,
        autosubmit=True, blank=None) + "</form>")
    store = _store(req)
    admin = can(req, "admin")
    imported = _imported(s.conn, site.site_id)
    pending = _pending(store, site.site_id)
    legal_data = _effective(store, site.site_id, "legal", pending)
    ads_data = _effective(store, site.site_id, "ads", pending)
    settings_data = store.effective(site.site_id, "settings")["data"]
    live = _live(store, site.site_id)

    # 1. import
    summary = ui.kv([("Events", h(imported.get("event", 0))), ("Artikler", h(imported.get("article", 0))),
                     ("Billeder", h(imported.get("media", 0)))]) if imported else ""
    step1 = ("<p>Henter alle events, nyheder og artikler, billeder med licens, de offentliggjorte tekster (om, "
             "kontakt, privatliv) og annonceopsætningen fra det gamle website. Teksterne kopieres ord for ord og "
             "venter på din godkendelse i trin 3. Kan køres igen så ofte du vil – intet bliver dubleret.</p>" + summary)
    if admin and not live:
        step1 += _form(req, site, "import", ui.field("base_url", "Det gamle websites adresse",
                                                     f"https://{site.domain}", required=True)
                       + ui.button("Hent indhold" if not imported else "Hent igen", kind="" if imported else "primary",
                                   icon_name="download")
                       + '<p class="small muted">Tager typisk et minut. Siden svarer, når importen er færdig.</p>')
    elif live:
        step1 += '<p class="small muted">Sitet er live; det gamle website findes ikke længere at hente fra.</p>'
    out = _step(1, "Hent indhold fra det gamle website", "done" if imported else "optional", step1)

    # 2. company details and contact form
    variables = legal_data.get("variables") or {}
    privacy_cfg = (legal_data.get("pages") or {}).get("privacy") or {}
    has_form = any(x.get("id") == contact.SECTION_ID for x in privacy_cfg.get("extra_sections") or [])
    details_done = bool(variables.get("company_address") and variables.get("controller_email"))
    step2 = ("<p>Privatlivspolitikken skal nævne den dataansvarlige med navn og adresse. Navn, CVR og e-mail er "
             "hentet fra det gamle website; adressen stod ikke der og skal udfyldes her. "
             + ui.ext_link(f"https://datacvr.virk.dk/enhed/virksomhed/{variables.get('company_cvr', '')}"
                           if variables.get("company_cvr") else "https://datacvr.virk.dk/",
                           "Slå adressen op i CVR") + ".</p>")
    if admin:
        step2 += _form(req, site, "details", '<div class="grid cols-2">'
                       + ui.field("company_name", "Virksomhed", variables.get("company_name", ""), required=True)
                       + ui.field("company_cvr", "CVR-nummer", variables.get("company_cvr", ""),
                                  attrs='pattern="[0-9]{8}" maxlength="8"')
                       + ui.field("company_address", "Adresse (gade, postnr. og by)",
                                  variables.get("company_address", ""), required=True)
                       + ui.field("controller_email", "E-mail om privatliv", variables.get("controller_email", "")
                                  or settings_data.get("contact_email", ""), required=True,
                                  attrs='inputmode="email" autocomplete="email"')
                       + "</div>"
                       + '<div class="field"><label class="check"><input type="checkbox" name="contact_form" value="1"'
                       + (" checked" if has_form or not details_done else "")
                       + "> Vis en kontaktformular på kontaktsiden (beskeder lander i Indbakke her i Control Center "
                         "og slettes automatisk 6 måneder efter, du har markeret dem som besvaret)</label></div>"
                       + ui.button("Gem", kind="primary" if not details_done else "", icon_name="check"))
    out += _step(2, "Firmaoplysninger og kontaktformular", "done" if details_done else "todo", step2)

    # 3. read and approve
    docs = [legal.document(p, legal_data, site=site, settings=settings_data, ads=ads_data) for p in legal.PAGES]
    docs = [d for d in docs if d["enabled"]]
    step3 = ""
    if docs:
        step3 += "<p>Sådan kommer siderne til at se ud. Klik for at læse hver side.</p>" + "".join(
            _doc_html(d) for d in docs)
    partners = advertising.active_partners(ads_data)
    if partners:
        records, _ = advertising.ads_txt_records(ads_data)
        assignment = (ads_data.get("assignments") or {}).get("adsense") or {}
        consent = legal_data.get("consent") or {}
        step3 += ('<details class="disclosure"><summary><strong>Annoncer</strong></summary>' + ui.kv([
            ("Partner", h(", ".join(p["name"] for p in partners))),
            ("Konto", f'<code>{h(assignment.get("publisher_id", ""))}</code>'),
            ("Annoncepladser", h(", ".join(f'{k}: {v}' for k, v in (assignment.get("identifiers") or {}).items()))),
            ("Placering", h(", ".join(f'{advertising.PAGE_TYPES.get(p["page_type"], p["page_type"])} '
                                      f'({p["position"]})' for p in (ads_data.get("placements") or {}).values()
                                      if p.get("active")))),
            ("Samtykke", h(consent.get("solution") or "ikke sat op")),
            ("ads.txt", "<br>".join(f"<code>{h(r)}</code>" for r in records) or "–")])
                  + '<p class="small muted">Annoncerne vises først, når sitet er live, og altid mærket '
                    "‘Annonce’.</p></details>")
    errors = []
    seo_draft = next((json.loads(r["data_json"]) for r in pending if r["kind"] == "seo"), None)
    if seo_draft:
        step3 += ('<details class="disclosure"><summary><strong>Søgemaskiner</strong></summary>' + ui.kv([
            ("Forsidens titel", h(seo_draft.get("home_title") or "–")),
            ("Beskrivelse", h(seo_draft.get("default_description") or "–"))]) + "</details>")
    for r in pending:
        errors += [p["message"] for p in json.loads(r["validation_json"] or "[]") if p["level"] == "error"]
    if pending:
        step3 += "".join(f'<div class="notice err small">{h(e)}</div>' for e in errors[:8])
        if admin and not errors:
            step3 += _form(req, site, "approve",
                           f'<p class="small">{h(sm.APPROVAL_STATEMENT)}</p><div class="field"><label class="check">'
                           '<input type="checkbox" name="confirm" value="yes" required> Jeg har læst teksterne og '
                           "annonceopsætningen ovenfor</label></div>"
                           + ui.button("Godkend og aktivér", kind="primary", icon_name="check"))
        elif errors:
            step3 += '<p class="small">Ret fejlene først (typisk trin 2).</p>'
    elif docs:
        step3 += '<p class="small">' + ui.badge("ok", "ok", text="Godkendt") + " Teksterne er godkendt og aktive.</p>"
    approved = bool(docs) and not pending
    out += _step(3, "Læs og godkend teksterne", "done" if approved else ("todo" if details_done else "wait"), step3)

    # 4. status
    items = _status_items(req, site)
    blocking = _blocking(items)
    from ..public import data as public_data
    today = s.clock().astimezone().date()
    upcoming = public_data.site_stats(s.conn, site.site_id, today, int(settings_data.get("listing_days") or 60))
    articles = len(public_data.articles(s.conn, {"site_id": site.site_id, "domain": site.domain, "active": True,
                                                  "radius_km": site.radius_km}, today, preview=True))
    rows = [[f'<strong>{h(i["label"])}</strong><div class="small muted">{h(i["group"])}</div>',
             ui.badge(i["status_label"], i["tone"]), f'<span class="small">{h(i["detail"])}</span>'] for i in items]
    if site.active:
        upcoming_events = upcoming["events"]
        events_note = ""
    else:
        upcoming_events = _upcoming_in_area(s.conn, site.site_id, today)
        events_note = " (kobles på sitet, når det går live)"
    content_ok = upcoming_events > 0
    missing = [i["label"] for i in blocking] + ([] if content_ok else ["kommende events på sitet"])
    if not missing:
        verdict = '<p class="small">' + ui.badge("ok", "ok", text="Alt grønt") + " Klar til at gå live.</p>"
    else:
        verdict = (f'<div class="notice err small" role="alert">{ui.icon("alert")}<span>Mangler: '
                   f'{h(", ".join(missing))}.'
                   + ("" if content_ok else " Hent indhold i trin 1, og tjek at sitets område (Geography) dækker "
                                            "byen.") + "</span></div>")
    step4 = (ui.kv([("Kommende events i sitets område", h(upcoming_events) + h(events_note)),
                    ("Synlige artikler", h(articles) if site.active else "vises, når sitet er live")])
             + ui.table(["Punkt", "Status", "Detaljer"], rows) + verdict)
    green = not missing
    out += _step(4, "Status – alt skal være grønt", "done" if green else ("todo" if approved else "wait"), step4)

    # 5. go live
    from .. import hosting
    cloudflare = hosting.CloudflareConfig.from_env(s.env, s.settings.backup_dir) is not None
    step5 = ("<p>Når du går live: sitet bliver synligt for søgemaskiner, annoncerne starter, de automatiske kørsler "
             "(hentning af events hvert par timer, agenter hver halve time, redaktionelle planer) sikres, og domænet "
             f"<code>{h(site.domain)}</code> flyttes til denne PC gennem Cloudflare. De gamle DNS-poster gemmes i en "
             "backup-fil først, så du kan flytte tilbage. Mail (MX) røres ikke.</p>")
    if not cloudflare:
        step5 += ('<p class="small">' + ui.badge("missing", "warn", text="Cloudflare mangler")
                  + ' Sæt forbindelsen op under <a href="/settings/hosting">Hosting</a> først (4 trin).</p>')
    if live:
        step5 += ('<p>' + ui.badge("live", "ok", text="Live") + f' <a href="https://{h(site.domain)}/" '
                  f'target="_blank" rel="noopener">https://{h(site.domain)}/</a></p>')
        if admin:
            step5 += ('<div class="grid cols-2">' + _form(req, site, "dns", ui.button("Kør DNS og tunnel igen",
                                                                                     icon_name="refresh"))
                      + _form(req, site, "preview", ui.button("Tilbage til forhåndsvisning", icon_name="eye"),
                              confirm="Sitet holder op med at blive indekseret, og annoncerne stopper. Domænet "
                                      "peger stadig på denne PC.") + "</div>")
    elif admin and green and cloudflare:
        step5 += _form(req, site, "live", ui.button("Gå live nu", kind="primary", icon_name="globe"),
                       confirm=f"Gå live med {site.domain}? Domænet flyttes til denne PC, og det gamle website "
                               "holder op med at blive vist.")
    out += _step(5, "Gå live", "done" if live else ("todo" if green and cloudflare else "wait"), step5)
    return render(req, "Gå live", head + picker + out, (("Gå live", ""),))


def golive_post(req: Request) -> Response:
    s = cc(req)
    action = req.params["action"]
    site, _ = _site(req, req.field("site", limit=60))
    if site is None:
        return Response.redirect("/golive", error="Ukendt site")
    back = f"/golive?site={site.site_id}"
    store, who = _store(req), actor(req)
    scope = f"site:{site.site_id}"

    def run() -> str:
        if action == "import":
            base = req.field("base_url", limit=200).strip().rstrip("/")
            if not base.startswith("https://"):
                raise ValueError("Adressen skal starte med https://")
            report = eventcph.run_for_domain(s.conn, s.settings, site.domain, base_url=base)
            ev, ar = report.events, report.articles
            return (f"Hentet: {sum(ev.values())} events ({', '.join(f'{v} {k}' for k, v in ev.items())}), "
                    f"{sum(v for k, v in ar.items() if k in ('created', 'updated', 'unchanged'))} artikler, "
                    f"{report.images.get('linked', 0)} billeder, {len(report.legal_pages)} tekstsider. "
                    + (f"{len(report.not_shown)} artikler om overståede events ligger som arkivsider på deres gamle "
                       "adresser. " if report.not_shown else "")
                    + "Fortsæt med trin 2.")
        if action == "details":
            values = {k: " ".join(req.field(k, limit=200).split()) for k in
                      ("company_name", "company_cvr", "company_address", "controller_email")}
            if not values["company_name"] or not values["company_address"]:
                raise ValueError("Udfyld virksomhed og adresse.")
            if values["company_cvr"] and not _CVR.match(values["company_cvr"]):
                raise ValueError("CVR-nummeret skal være 8 cifre.")
            values["controller_name"] = values["company_name"]
            variables = {k: v for k, v in values.items() if v}
            form_on = req.field("contact_form") == "1"
            patch = {"variables": variables,
                     "pages": {"privacy": {"enabled": True, "extra_sections": [contact.SECTION] if form_on else []}}}
            rid = eventcph.draft_merged(store, scope, "legal", patch, actor=who,
                                        note="go-live guide: company details" + (" and contact form section"
                                                                                  if form_on else ""))
            return "Gemt. Læs og godkend teksterne i trin 3." if rid else "Ingen ændringer."
        if action == "approve":
            if req.field("confirm") != "yes":
                raise ValueError("Sæt flueben, når du har læst teksterne.")
            done = []
            for r in sorted(_pending(store, site.site_id), key=lambda r: r["revision_id"]):
                store.approve(r["revision_id"], actor=who, statement=sm.APPROVAL_STATEMENT)
                store.activate(r["revision_id"], actor=who)
                done.append(sm.KIND_LABELS.get(r["kind"], r["kind"]))
            _sync_contact_form(store, site.site_id, who)
            return f"Godkendt og aktiveret: {', '.join(done) or 'intet'}. Se status i trin 4."
        if action == "live":
            items = _blocking(_status_items(req, site))
            if items:
                raise ValueError("Ikke klar endnu: " + "; ".join(i["label"] for i in items[:5]))
            return _go_live(req, site, who)
        if action == "preview":
            _set_public_status(store, site.site_id, "preview", who)
            return "Sitet er tilbage i forhåndsvisning: ingen indeksering og ingen annoncer."
        if action == "dns":
            return s.publish_site(site.domain, replace=True)
        raise ValueError("Ukendt handling")

    return act(back, run)


def _set_public_status(store: sc.ConfigStore, site_id: str, value: str, who: str) -> None:
    rid = eventcph.draft_merged(store, f"site:{site_id}", "settings", {"public_status": value}, actor=who,
                                note=f"go-live guide: public status {value}")
    if rid:
        store.activate(rid, actor=who)


def _sync_contact_form(store: sc.ConfigStore, site_id: str, who: str) -> None:
    """The form is shown exactly when the active privacy policy describes it."""
    privacy = ((store.effective(site_id, "legal")["data"].get("pages") or {}).get("privacy") or {})
    wanted = any(x.get("id") == contact.SECTION_ID for x in privacy.get("extra_sections") or [])
    if bool(store.effective(site_id, "features")["data"].get("contact_form")) != wanted:
        rid = eventcph.draft_merged(store, f"site:{site_id}", "features", {"contact_form": wanted}, actor=who,
                                    note="go-live guide: contact form follows the privacy policy")
        if rid:
            store.activate(rid, actor=who)


def _go_live(req: Request, site, who: str) -> str:
    from ..agents.cli import ensure_agent_schedule
    from ..intelligence.pipeline import ensure_editorial_schedules
    from ..runtime import ensure_default_schedules
    from ..scheduler import Scheduler
    s = cc(req)
    store = _store(req)
    if not site.active:
        SiteRegistry(s.conn).set_active(site.site_id, True, actor=who)  # also links events with coordinates
    from ..placement import place_by_town
    placed = place_by_town(s.conn)  # events known only by their town (such as the imported calendar)
    _set_public_status(store, site.site_id, "live", who)
    scheduler = Scheduler(s.conn)
    created = len(ensure_default_schedules(scheduler)) + len(ensure_editorial_schedules(scheduler))
    created += int(bool(ensure_agent_schedule(s.conn)))
    dns = s.publish_site(site.domain, replace=True)
    return (f"{site.domain} er live. Events koblet på efter by: {placed['linked']}. Automatiske kørsler: "
            f"{'oprettet ' + str(created) if created else 'på plads'}. "
            f"{dns}. Det kan tage et par minutter, før domænet viser det nye site.")


# -- inbox -------------------------------------------------------------------------------------------------------------

def inbox(req: Request) -> Response:
    s = cc(req)
    status = req.arg("status") if req.arg("status") in ("new", "handled") else "new"
    tabs = ui.tabs([("Nye", "/inbox?status=new", status == "new"),
                    ("Besvarede", "/inbox?status=handled", status == "handled")])
    rows = contact.messages(s.conn, status=status)
    cards = ""
    for m in rows:
        subject = m["subject"] or "(intet emne)"
        reply = (f'<a class="btn sm" href="mailto:{h(m["email"])}?subject={h("Sv: " + subject)}">'
                 f'{ui.icon("external")}Svar på e-mail</a>')
        buttons = ui.post_form(req, f"/inbox/{m['message_id']}/{'reopen' if status == 'handled' else 'handled'}",
                               ui.button("Genåbn" if status == "handled" else "Markér som besvaret", small=True,
                                         icon_name="check"))
        buttons += ui.post_form(req, f"/inbox/{m['message_id']}/delete", ui.button("Slet", small=True),
                                confirm="Slet beskeden for altid?")
        meta = (f'{h(m["name"])} · <a href="mailto:{h(m["email"])}">{h(m["email"])}</a> · {h(m["domain"])} · '
                f'{ui.fmt_time(m["received_at"])}')
        cards += '<div class="section-gap">' + ui.card(subject, f'<p class="small muted">{meta}</p>'
                                                       f'<p style="white-space:pre-wrap">{h(m["message"])}</p>',
                                                       actions=reply + buttons) + "</div>"
    if not rows:
        cards = ui.card("", '<p class="muted">Ingen beskeder her.</p>')
    head = ui.page_head("Indbakke", eyebrow="SITE MANAGEMENT", text=(
        "Beskeder fra kontaktformularen på dine websites. De gemmes kun her på PC'en. Besvarede beskeder slettes "
        f"automatisk {contact.RETENTION_DAYS} dage efter, du har markeret dem, som privatlivspolitikken lover."))
    return render(req, "Indbakke", head + tabs + cards, (("Indbakke", ""),))


def inbox_post(req: Request) -> Response:
    s = cc(req)
    message_id, action = req.params["message_id"], req.params["action"]

    def run() -> str:
        if action in ("handled", "reopen"):
            contact.mark(s.conn, message_id, handled=action == "handled", actor=actor(req))
            return "Markeret som besvaret." if action == "handled" else "Genåbnet."
        if action == "delete":
            contact.delete(s.conn, message_id, actor=actor(req))
            return "Slettet."
        raise ValueError("Ukendt handling")

    return act("/inbox", run)
