"""Control Center → Site Management (M1): one place for everything the websites share — status per website, Legal &
Compliance, Advertising & Affiliates, Public Files, SEO & Metadata, Brand & Identity and Changes & Publishing.

Every change is a draft revision of the existing versioned configuration (global → groups → site). The draft page
(/platform/config/revisions/{id}) shows validation, the affected sites, the impact and a per-site preview; Site
Management kinds then need an explicit approval before an administrator activates them. Nothing here deploys,
publishes or loads an ad. Reading needs the viewer role; drafting, approving and activating need admin."""
from __future__ import annotations

import copy
import json
from datetime import date

from . import ui
from .base import actor, can, cc, render
from .http import HTTPError, Request, Response
from .services import ServiceError
from .ui import h
from .views_platform import _scope_label, _scopes
from .views_website import _public_url, _render, seo_report
from .. import site_config as sc, site_management as sm
from ..site_management import advertising, identity, legal, public_files, seo as seo_config, status as st
from ..sites import SiteRegistry

TABS = [("Status by site", "/management"), ("Legal & Compliance", "/management/legal"),
        ("Advertising & Affiliates", "/management/advertising"), ("Public files", "/management/files"),
        ("SEO & metadata", "/management/seo"), ("Brand & identity", "/management/identity"),
        ("Changes & publishing", "/management/changes")]
TRI = [("inherit", "Inherit"), ("on", "On"), ("off", "Off")]


def _store(req: Request) -> sc.ConfigStore:
    return sc.ConfigStore(cc(req).conn, cc(req).clock)


def _sites(req: Request):
    return SiteRegistry(cc(req).conn).list()


def _today(req: Request) -> date:
    return cc(req).clock().astimezone().date()


def _page(req: Request, title: str, active: str, body: str, text: str = "") -> Response:
    tabs = ui.tabs([(label, href, href == active) for label, href in TABS])
    head = ui.page_head(title, eyebrow="SITE MANAGEMENT", text=text or (
        "Everything the websites share, administered centrally: global defaults, group and site overrides. Every "
        "change is a validated draft with an impact preview; Site Management changes need an explicit approval "
        "before activation. Nothing is deployed or published from here."))
    crumbs = (("Site management", ""),) if active == "/management" and title == "Site management" else (
        ("Site management", "/management"), (title, ""))
    return render(req, title, head + tabs + body, crumbs)


def _scope(req: Request) -> str:
    scope = req.arg("scope", "global")
    return scope if _store(req).scope_exists(scope) else "global"


def _scope_picker(req: Request, path: str, scope: str, keep: dict[str, str] | None = None) -> str:
    hidden = "".join(f'<input type="hidden" name="{h(k)}" value="{h(v)}">' for k, v in (keep or {}).items() if v)
    return (f'<form method="get" class="filters" action="{h(path)}">{hidden}'
            + ui.select("scope", "Change scope", _scopes(cc(req).conn), scope, autosubmit=True, blank=None)
            + "</form>")


def _tri(name: str, title: str, current) -> str:
    value = {True: "on", False: "off"}.get(current, "inherit")
    return ui.select(name, title, TRI, value, blank=None)


def _tri_value(raw: str):
    return {"on": True, "off": False}.get(raw)


def _base(store: sc.ConfigStore, scope: str, kind: str) -> tuple[dict, int | None]:
    """The data a new draft starts from: the newest open draft of this scope and kind (so edits accumulate in one
    draft), otherwise the active revision, otherwise nothing (the scope inherits everything)."""
    row = store.conn.execute("SELECT revision_id, data_json FROM config_revisions WHERE scope = ? AND kind = ? AND "
                             "status = 'draft' ORDER BY revision_id DESC LIMIT 1", (scope, kind)).fetchone()
    if row:
        return json.loads(row["data_json"]), row["revision_id"]
    active = store.active(scope, kind)
    return (json.loads(active["data_json"]) if active else {}), None


def _save(req: Request, kind: str, mutate, back: str) -> Response:
    scope = req.field("scope", "global")
    store = _store(req)
    if not store.scope_exists(scope):
        return Response.redirect(back, error="unknown scope")
    data, previous = _base(store, scope, kind)
    try:
        updated = mutate(copy.deepcopy(data))
        note = req.field("note", limit=500).strip()
        if not note:
            raise ServiceError("a note (why this change) is required")
        if updated == data and previous:
            return Response.redirect(f"/platform/config/revisions/{previous}", notice="No change; the open draft is "
                                                                                      "unchanged")
        rid = store.draft(scope, kind, updated, actor=actor(req), note=note)
        if previous:
            store.discard(previous, actor=actor(req))
    except ValueError as exc:
        return Response.redirect(back, error=str(exc))
    replaced = f"; it replaces open draft #{previous}" if previous else ""
    return Response.redirect(f"/platform/config/revisions/{rid}",
                             notice=f"Draft #{rid} saved{replaced}. Review validation, affected sites and the preview"
                                    + (", then approve and activate" if kind in sm.APPROVAL_KINDS else
                                       ", then activate"))


def _sections_field(name: str, title: str, value: str, help_text: str) -> str:
    return ui.field(name, title, value, kind="textarea", help_text=help_text, attrs='rows="12"')


def _sources_note(sources: dict, key: str) -> str:
    scope = sources.get(key, "default")
    return f'<div class="small muted">{h("default" if scope == "default" else scope.split(":")[0])}</div>'


def _badge(item: dict) -> str:
    return ui.badge(item["status_label"], item["tone"])


# -- status ----------------------------------------------------------------------------------------------------------

def _statuses(req: Request) -> dict[str, list[dict]]:
    settings, store, today = cc(req).settings, _store(req), _today(req)
    out = {}
    for site in _sites(req):
        seo_eff = store.effective(site.site_id, "seo")["data"]
        live = store.effective(site.site_id, "settings")["data"].get("public_status") == "live"
        reasons = [r for r, on in (("Shadow Mode is on and the site is not live", settings.shadow_mode and not live),
                                   ("staging installation", settings.environment == "staging"),
                                   ("site inactive (preview only)", not site.active),
                                   ("set to noindex in SEO", not seo_config.indexable(seo_eff))) if on]
        out[site.site_id] = st.site_status(
            store, site, today=today, render=lambda path, s=site: _render(req, s, path)[:2], seo_check=seo_report,
            indexable=not reasons, noindex_reason=", ".join(reasons), live=live and settings.environment != "staging")
    return out


def overview(req: Request) -> Response:
    sites = _sites(req)
    statuses = _statuses(req)
    keys = [(i["key"], i["label"], i["group"]) for i in statuses[sites[0].site_id]] if sites else []
    rows, group = [], ""
    for key, label, grp in keys:
        cells = []
        for s in sites:
            item = next(i for i in statuses[s.site_id] if i["key"] == key)
            evidence = ("<details><summary class=\"small\">evidence</summary>" + "".join(
                f'<div class="small mono">{h(x)}</div>' for x in item["evidence"]) + "</details>"
                        if item["evidence"] else "")
            cells.append(f'{_badge(item)}<div class="small muted">{h(item["detail"])}</div>{evidence}')
        title = (f'<div class="small muted">{h(grp)}</div>' if grp != group else "") + f"<strong>{h(label)}</strong>"
        group = grp
        rows.append([title, *cells])
    matrix = ui.table(["Item", *[f"{s.name or s.domain}" for s in sites]], rows, empty_text="No sites")
    pending = st.pending_summary(_store(req))
    open_card = ui.card("Open changes", ui.table(["Draft", "Area", "Scope", "Approval", "Validation"], (
        [ui.link(f"/platform/config/revisions/{r['revision_id']}", f"#{r['revision_id']} v{r['version']}"),
         h(r["label"]), h(_scope_label(cc(req).conn, r["scope"])),
         (ui.badge("approved", "ok") if r["approved"] else ui.badge("needs approval", "warn"))
         if r["needs_approval"] else ui.badge("not required"),
         ui.badge(f"{len(r['errors'])} error(s)", "bad") if r["errors"] else ui.badge("valid", "ok")]
        for r in pending), empty_text="No open drafts"), flush=True,
        actions=ui.link("/management/changes", "Changes & publishing"))
    legend = ('<p class="small muted">Ready = active, approved and complete with recorded evidence (approval, data, '
              'render check). It never means that a page is legally compliant; that is a human assessment. Ad loading '
              "is locked in this phase.</p>")
    body = (legend + ui.card("Status by website", matrix, flush=True, sub="per item: state · detail · evidence")
            + '<div class="section-gap">' + open_card + "</div>")
    return _page(req, "Site management", "/management", body)


# -- legal -----------------------------------------------------------------------------------------------------------

def legal_page(req: Request) -> Response:
    store, sites, conn = _store(req), _sites(req), cc(req).conn
    scope = _scope(req)
    page = req.arg("page", "privacy") if req.arg("page", "privacy") in legal.PAGES else "privacy"
    eff = {s.site_id: store.effective(s.site_id, "legal") for s in sites}
    usage = legal.usage((s.domain, eff[s.site_id]["data"], eff[s.site_id]["sources"]) for s in sites)
    usage_table = ui.table(["Page", "Template version", "Set in", "Sites"], (
        [h(legal.PAGE_LABELS[pg]), f"<code>v{h(version)}</code>",
         h(", ".join(sorted({u["scope"].split(":")[0] for u in users}))),
         ", ".join(f'{h(u["domain"])}' + ("" if u["enabled"] else ' <span class="muted small">(not enabled)</span>')
                   for u in users)] for (pg, version), users in sorted(usage.items())),
        empty_text="No templates yet", empty_hint="Write a template below; nothing is invented by the system.")
    statuses = {s.site_id: {i["key"]: i for i in st.site_status(store, s, today=_today(req))} for s in sites}
    matrix = ui.table(["Page", *[s.name or s.domain for s in sites]], (
        [f'<strong>{h(legal.PAGE_LABELS[pg])}</strong><div class="small mono">{h(path)}</div>']
        + [_badge(statuses[s.site_id][f"legal.{pg}"])
           + f'<div class="small muted">{h(statuses[s.site_id][f"legal.{pg}"]["detail"])}</div>'
           + ui.link(f"/management/legal/preview?site={s.site_id}&page={pg}", "preview", "small")
           for s in sites] for pg, (path, _, _) in legal.PAGES.items()), empty_text="No sites")
    values = {s.site_id: legal.values(eff[s.site_id]["data"], site=s,
                                      settings=store.effective(s.site_id, "settings")["data"],
                                      ads=store.effective(s.site_id, "ads")["data"]) for s in sites}
    variables = ui.table(["Variable", "Source", *[s.name or s.domain for s in sites]], (
        [f"<code>{{{{{h(name)}}}}}</code>", f'<span class="small">{h(label)} · {h(source)}</span>']
        + [f'<span class="small">{h(values[s.site_id].get(name) or "—")}</span>' for s in sites]
        for name, (label, source) in legal.VARIABLES.items()))
    editor = ""
    if can(req, "admin"):
        own, _ = _base(store, scope, "legal")
        v, consent = own.get("variables") or {}, own.get("consent") or {}
        first = store.sites_for_scope(scope)
        effective_t = (store.effective(first[0], "legal")["data"].get("templates") or {}).get(page) if first else None
        template = (own.get("templates") or {}).get(page) or effective_t or {}
        sections = legal.format_sections(template.get("sections") or [{"heading": x, "text": ""}
                                                                      for x in legal.OUTLINES[page]])
        version = str(template.get("version") or "")
        next_version = str(int(version) + 1) if version.isdigit() else (version or "1")
        page_cfg = (own.get("pages") or {}).get(page) or {}
        hidden = f'<input type="hidden" name="scope" value="{h(scope)}">'
        note = ui.field("note", "Why this change", required=True)
        variables_form = ui.post_form(req, "/management/legal/draft", hidden + '<input type="hidden" name="part" '
                                      'value="variables">' + '<div class="form-grid">' + "".join(
                                          ui.field(f"v_{k}", legal.VARIABLES[k][0], v.get(k, ""),
                                                   help_text="empty = inherit") for k in legal.EDITABLE)
                                      + ui.field("c_solution", "Consent solution (CMP name)", consent.get("solution", ""),
                                                 help_text="empty = inherit")
                                      + ui.field("c_documentation", "Consent documentation (https://)",
                                                 consent.get("documentation", ""))
                                      + _tri("c_tcf", "TCF v2.2", consent.get("tcf_v2_2"))
                                      + _tri("c_certified", "Google-certified CMP", consent.get("google_certified"))
                                      + "</div>" + note + ui.button("Save variables as draft", kind="primary"), cls="")
        page_picker = ('<form method="get" class="filters" action="/management/legal">'
                       f'<input type="hidden" name="scope" value="{h(scope)}">'
                       + ui.select("page", "Page", [(k, legal.PAGE_LABELS[k]) for k in legal.PAGES], page,
                                   autosubmit=True, blank=None) + "</form>")
        template_form = ui.post_form(req, "/management/legal/draft", hidden + '<input type="hidden" name="part" '
                                     f'value="template"><input type="hidden" name="page" value="{h(page)}">'
                                     + '<div class="form-grid">' + ui.field("version", "Template version",
                                                                            next_version, required=True,
                                                                            help_text=f"current: {version or 'none'}; "
                                                                                      "changed text needs a new version")
                                     + ui.field("title", "Page title", template.get("title", ""),
                                                help_text=f"empty = {legal.PAGES[page][1]}") + "</div>"
                                     + _sections_field("sections", "Sections", sections,
                                                       "## Heading starts a section; blank lines separate paragraphs; "
                                                       "lines starting with - form a list. Variables: "
                                                       + ", ".join("{{" + n + "}}" for n in legal.VARIABLES))
                                     + note + ui.button("Save template as draft", kind="primary")
                                     + ui.button("Remove this scope's template", name="remove", value="1"), cls="")
        page_form = ui.post_form(req, "/management/legal/draft", hidden + '<input type="hidden" name="part" '
                                 f'value="page"><input type="hidden" name="page" value="{h(page)}">'
                                 + _tri("enabled", f"{legal.PAGE_LABELS[page]} on this scope's sites",
                                        page_cfg.get("enabled"))
                                 + _sections_field("extra", "Site-specific extra sections",
                                                   legal.format_sections(page_cfg.get("extra_sections") or []),
                                                   "added after the template's sections; empty = none")
                                 + _sections_field("overrides", "Approved local overrides of template sections",
                                                   legal.format_sections(
                                                       [{"heading": o.get("heading") or sid, "text": o.get("text", "")}
                                                        for sid, o in (page_cfg.get("overrides") or {}).items()]),
                                                   "## the heading of the template section to replace, then the "
                                                   "replacement text")
                                 + note + ui.button("Save page settings as draft", kind="primary"), cls="")
        editor = ('<div class="section-gap">' + ui.card(
            f"Edit · {_scope_label(conn, scope)}", _scope_picker(req, "/management/legal", scope, {"page": page})
            + '<div class="grid cols-2">' + ui.card("Variables and consent", variables_form)
            + ui.card(f"Template · {legal.PAGE_LABELS[page]}", page_picker + template_form) + "</div>"
            + '<div class="section-gap">' + ui.card(f"Page settings · {legal.PAGE_LABELS[page]}", page_form)
            + "</div>", sub="drafts need validation, approval and activation") + "</div>")
    body = (ui.card("Pages per website", matrix, flush=True, sub="ready only when approved, active and complete")
            + '<div class="grid cols-2 section-gap">' + ui.card("Template versions in use", usage_table, flush=True)
            + ui.card("Variables per website", variables, flush=True, sub="missing required values block a page")
            + "</div>" + editor)
    return _page(req, "Legal & Compliance", "/management/legal", body, text=(
        "Central templates for privacy, cookies, terms, affiliate and advertising disclosure, editorial policy, about "
        "and contact, filled with each site's variables. No legal text is generated: templates are written and "
        "approved by people, and a page with missing information is never shown. The system never declares a page "
        "legally compliant."))


def legal_draft(req: Request) -> Response:
    part, page = req.field("part"), req.field("page")
    back = f"/management/legal?scope={req.field('scope')}&page={page}"

    def mutate(data: dict) -> dict:
        if part == "variables":
            variables = data.setdefault("variables", {})
            for key in legal.EDITABLE:
                value = req.field(f"v_{key}", limit=300).strip()
                if value:
                    variables[key] = value
                else:
                    variables.pop(key, None)
            consent = data.setdefault("consent", {})
            for key, field_name in (("solution", "c_solution"), ("documentation", "c_documentation")):
                value = req.field(field_name, limit=300).strip()
                if value:
                    consent[key] = value
                else:
                    consent.pop(key, None)
            for key, field_name in (("tcf_v2_2", "c_tcf"), ("google_certified", "c_certified")):
                value = _tri_value(req.field(field_name))
                if value is None:
                    consent.pop(key, None)
                else:
                    consent[key] = value
        elif part in ("template", "page"):
            if page not in legal.PAGES:
                raise ServiceError("unknown page")
            if part == "template":
                templates = data.setdefault("templates", {})
                if req.field("remove") == "1":
                    templates.pop(page, None)
                else:
                    template = {"version": req.field("version", limit=40).strip(),
                                "sections": legal.parse_sections(req.field("sections", limit=200000))}
                    if req.field("title", limit=120).strip():
                        template["title"] = req.field("title", limit=120).strip()
                    templates[page] = template
            else:
                cfg = data.setdefault("pages", {}).setdefault(page, {})
                enabled = _tri_value(req.field("enabled"))
                if enabled is None:
                    cfg.pop("enabled", None)
                else:
                    cfg["enabled"] = enabled
                extra = legal.parse_sections(req.field("extra", limit=200000))
                if extra:
                    cfg["extra_sections"] = extra
                else:
                    cfg.pop("extra_sections", None)
                overrides = {s["id"]: {"heading": s["heading"], "text": s["text"]}
                             for s in legal.parse_sections(req.field("overrides", limit=200000))}
                if overrides:
                    cfg["overrides"] = overrides
                else:
                    cfg.pop("overrides", None)
                if not cfg:
                    data["pages"].pop(page)
        else:
            raise ServiceError("unknown form")
        return {k: v for k, v in data.items() if v}
    return _save(req, "legal", mutate, back)


def legal_preview(req: Request) -> Response:
    """The final content of one page for one site, with the active configuration or with a draft applied."""
    store, conn = _store(req), cc(req).conn
    page = req.arg("page", "privacy")
    if page not in legal.PAGES:
        raise HTTPError(404)
    try:
        site = SiteRegistry(conn).get(req.arg("site"))
    except ValueError:
        raise HTTPError(404) from None
    replace, label = None, "active configuration"
    if req.arg("revision"):
        try:
            row = store.revision(int(req.arg("revision")))
        except (ValueError, sc.ConfigError):
            raise HTTPError(404) from None
        if row["scope"] not in store.scopes_for_site(site.site_id):
            raise HTTPError(404)
        replace = {(row["scope"], row["kind"]): json.loads(row["data_json"])}
        label = f"with draft #{row['revision_id']} ({row['kind']}) applied"
    eff = {k: store.effective(site.site_id, k, replace=replace)["data"] for k in ("legal", "settings", "ads")}
    doc = legal.document(page, eff["legal"], site=site, settings=eff["settings"], ads=eff["ads"])
    problems = "".join(f'<div class="small">{ui.badge("blocks publication", "bad")} {h(p)}</div>'
                       for p in doc["problems"]) or (f'{ui.badge("complete", "ok")} <span class="small">all required '
                                                     "variables are present</span>")
    content = (f'<h2>{h(doc["title"])}</h2>' + legal.document_html(doc, heading_level=3) if doc["sections"] else
               ui.empty("Nothing to show", "The page is not enabled or has no template for this site."))
    url = _public_url(req, site.domain) + doc["path"]
    others = " · ".join(ui.link(f"/management/legal/preview?site={s.site_id}&page={page}"
                                + (f"&revision={req.arg('revision')}" if req.arg("revision") else ""), s.name or s.domain)
                        for s in SiteRegistry(conn).list() if s.site_id != site.site_id)
    body = ('<div class="grid cols-2">' + ui.card("Checks", ui.kv([
        ("Website", h(site.name or site.domain)), ("Page", f'{h(legal.PAGE_LABELS[page])} · <code>{h(doc["path"])}</code>'),
        ("Template version", h(doc["version"] or "—")), ("Shown", h(label)), ("Result", problems),
        ("Variables used", " ".join(f"<code>{h(v)}</code>" for v in doc["variables"]) or "—"),
        ("Public page", ui.ext_link(url, url) if not replace else '<span class="muted small">after activation</span>'),
        ("Other websites", others or "—")]))
            + ui.card("Final content", f'<div class="prose">{content}</div>', sub="exactly as the website renders it")
            + "</div>")
    return _page(req, f"Preview · {legal.PAGE_LABELS[page]}", "/management/legal", body)


# -- advertising -----------------------------------------------------------------------------------------------------

def _sizes(fmt: str) -> str:
    return " / ".join(f"{w}×{hh}" if w else f"100 %×{hh}" for w, hh in advertising.formats().get(fmt, ()))


def _assignment_cell(eff: dict, pid: str) -> str:
    a = eff["data"].get("assignments", {}).get(pid, {})
    return ((ui.badge("enabled", "ok") if a.get("enabled") else ui.badge("off"))
            + (' <span class="small">ads.txt</span>' if a.get("ads_txt") else "")
            + (f'<div class="small mono">{h(a["publisher_id"])}</div>' if a.get("publisher_id") else "")
            + _sources_note(eff["sources"], f"assignments.{pid}.enabled"))


def advertising_page(req: Request) -> Response:
    store, sites, conn = _store(req), _sites(req), cc(req).conn
    scope = _scope(req)
    eff = {s.site_id: store.effective(s.site_id, "ads") for s in sites}
    global_row = store.active("global", "ads")
    partners = {**(json.loads(global_row["data_json"]).get("partners", {}) if global_row else {})}
    for s in sites:
        for pid, p in eff[s.site_id]["data"].get("partners", {}).items():
            partners.setdefault(pid, p)
    partner_table = ui.table(["Partner", "Category", "Status", "Seller (ads.txt)", "Requirements", "Documentation"], (
        [f'<strong>{h(p.get("name", pid))}</strong><div class="small mono">{h(pid)}</div>',
         h(advertising.CATEGORIES.get(p.get("category"), p.get("category"))),
         ui.badge(p.get("status", "?"), "ok" if p.get("status") == "approved" else "warn"),
         f'<span class="small mono">{h(", ".join(x for x in (p.get("seller_domain", ""), p.get("publisher_id", ""), p.get("relationship", ""), p.get("certification_id", "")) if x) or "—")}</span>',
         f'<span class="small">{h(p.get("domain_requirements") or "—")}</span>',
         ui.ext_link(p["documentation"], "docs") if p.get("documentation") else "—"]
        for pid, p in sorted(partners.items())), empty_text="No partners yet",
        empty_hint="Add Google AdSense, Tradedoubler, Stay22 or another partner below.")
    assignments = ui.table(["Partner", *[s.name or s.domain for s in sites]], (
        [h(partners[pid].get("name", pid))] + [_assignment_cell(eff[s.site_id], pid) for s in sites]
        for pid in sorted(partners)), empty_text="No partners yet")
    placement_rows = []
    for s in sites:
        for page_type in advertising.PAGE_TYPES:
            for pl in advertising.plan(eff[s.site_id]["data"], page_type):
                placement_rows.append([
                    h(s.name or s.domain), h(advertising.PAGE_TYPES[page_type]), f'<code>{h(pl["position"])}</code>',
                    f'{h(pl["format"])} <span class="small muted">{h(_sizes(pl["format"]))}</span>',
                    h(pl.get("partner") or "any"), h(pl.get("priority", 100)),
                    h(", ".join(pl.get("devices") or advertising.DEVICES)), h(pl.get("label", advertising.LABEL)),
                    f'<code>{h(pl["id"])}</code>'])
    placements = ui.table(["Site", "Page type", "Position", "Format (mobile / 900 / 1200 px)", "Partner", "Priority",
                           "Devices", "Label", "Id"], placement_rows, empty_text="No active placements")
    def _gate(s) -> dict:
        live = store.effective(s.site_id, "settings")["data"].get("public_status") == "live"
        return advertising.runtime(eff[s.site_id]["data"],
                                   store.effective(s.site_id, "legal")["data"].get("consent") or {}, live=live)
    gate_rows = []
    for s in sites:
        g = _gate(s)
        gate_rows.append([h(s.name or s.domain), ui.badge("loading" if g["allowed"] else "off",
                                                          "ok" if g["allowed"] else ""),
                          "<br>".join(f'<span class="small">{h(r)}</span>' for r in g["reasons"]) or
                          '<span class="small">Ads load on the live site</span>'])
    gates = ui.table(["Site", "Ad loading", "What is missing"], gate_rows)
    editor = ""
    if can(req, "admin"):
        own, _ = _base(store, scope, "ads")
        hidden = f'<input type="hidden" name="scope" value="{h(scope)}">'
        note = ui.field("note", "Why this change", required=True)
        pid = req.arg("partner")
        current = (own.get("partners") or {}).get(pid) or partners.get(pid) or {}
        partner_form = ui.post_form(req, "/management/advertising/draft", hidden
                                    + '<input type="hidden" name="part" value="partner"><div class="form-grid">'
                                    + ui.field("pid", "Partner id", pid, required=True, placeholder="adsense",
                                               help_text="lowercase letters, digits, dashes")
                                    + ui.select("preset", "Fill in from preset", [(k, v["name"]) for k, v in
                                                                                  advertising.PRESETS.items()],
                                                blank="—")
                                    + ui.field("name", "Name", current.get("name", ""))
                                    + ui.select("category", "Category", list(advertising.CATEGORIES.items()),
                                                current.get("category", ""), blank="—")
                                    + ui.select("pstatus", "Status", list(advertising.STATUSES.items()),
                                                current.get("status", "proposed"), blank=None)
                                    + ui.field("seller_domain", "Seller domain (ads.txt)", current.get("seller_domain", ""))
                                    + ui.field("seller_name", "Seller name", current.get("seller_name", ""))
                                    + ui.field("publisher_id", "Publisher / account id", current.get("publisher_id", ""),
                                               help_text="public id, e.g. pub-… for AdSense; never a key or password")
                                    + ui.select("relationship", "Relationship", [(r, r) for r in
                                                                                 advertising.RELATIONSHIPS],
                                                current.get("relationship", "DIRECT"), blank=None)
                                    + ui.field("certification_id", "Certification authority id",
                                               current.get("certification_id", ""))
                                    + ui.field("documentation", "Documentation (https://)", current.get("documentation", ""))
                                    + "</div>" + ui.field("domain_requirements", "Domain requirements",
                                                          current.get("domain_requirements", ""), kind="textarea")
                                    + ui.field("notes", "Notes", current.get("notes", ""), kind="textarea")
                                    + note + ui.button("Save partner as draft", kind="primary"), cls="")
        partner_picker = ('<form method="get" class="filters" action="/management/advertising">'
                          f'<input type="hidden" name="scope" value="{h(scope)}">'
                          + ui.select("partner", "Edit partner", [(k, partners[k].get("name", k)) for k in sorted(partners)],
                                      pid, autosubmit=True, blank="New partner") + "</form>")
        assignment_form = ui.post_form(req, "/management/advertising/draft", hidden
                                       + '<input type="hidden" name="part" value="assignment"><div class="form-grid">'
                                       + ui.select("pid", "Partner", [(k, partners[k].get("name", k))
                                                                      for k in sorted(partners)], blank=None)
                                       + ui.select("enabled", "Enabled on this scope's sites", TRI, "inherit", blank=None)
                                       + ui.select("ads_txt", "List in ads.txt", TRI, "inherit", blank=None)
                                       + ui.field("publisher_id", "Site-specific publisher id",
                                                  help_text="empty = the partner's id") + "</div>"
                                       + note + ui.button("Save assignment as draft", kind="primary"), cls="")
        fmts = advertising.formats()
        placement_form = ui.post_form(req, "/management/advertising/draft", hidden
                                      + '<input type="hidden" name="part" value="placement"><div class="form-grid">'
                                      + ui.field("plid", "Placement id", required=True, placeholder="event-aside")
                                      + ui.select("position", "Page type and position", [
                                          (f"{pt}:{pos}", f"{advertising.PAGE_TYPES[pt]} · {pos} ({', '.join(fs)})")
                                          for (pt, pos), fs in advertising.POSITIONS.items()], blank=None)
                                      + ui.select("format", "Format", [(k, k) for k in fmts], blank=None)
                                      + ui.select("pid", "Partner (optional)", [(k, partners[k].get("name", k))
                                                                                for k in sorted(partners)], blank="any")
                                      + ui.select("active", "Active", [("on", "Active"), ("off", "Inactive")], "off",
                                                  blank=None)
                                      + ui.field("priority", "Priority", "100", kind="number",
                                                 help_text="0-1000, lower first")
                                      + ui.field("devices", "Devices", "mobile, tablet, desktop",
                                                 help_text="mobile, tablet, desktop")
                                      + ui.field("label", "Label", advertising.LABEL,
                                                 help_text="must start with Annonce") + "</div>"
                                      + note + ui.button("Save placement as draft", kind="primary")
                                      + ui.button("Remove this placement from the scope", name="remove", value="1"),
                                      cls="")
        editor = ('<div class="section-gap">' + ui.card(
            f"Edit · {_scope_label(conn, scope)}", _scope_picker(req, "/management/advertising", scope)
            + '<div class="grid cols-2">' + ui.card("Partner database", partner_picker + partner_form)
            + '<div>' + ui.card("Assign a partner", assignment_form) + '<div class="section-gap">'
            + ui.card("Ad placement", placement_form) + "</div></div></div>",
            sub="the partner database is normally edited globally; assignments per site") + "</div>")
    body = (ui.card("Partner database", partner_table, flush=True, sub="advertising and affiliate partners")
            + '<div class="section-gap">' + ui.card("Partners per website", assignments, flush=True) + "</div>"
            + '<div class="section-gap">' + ui.card("Active placements per page type", placements, flush=True,
                                                     sub="formats of the editorial ad slot; labelled Annonce") + "</div>"
            + '<div class="section-gap">' + ui.card("Ad loading", gates, flush=True,
                                                     sub="locked in code for this phase") + "</div>" + editor)
    return _page(req, "Advertising & Affiliates", "/management/advertising", body, text=(
        "The central partner database (Google AdSense, Tradedoubler, Stay22 and future partners), which partners each "
        "site uses, and the ad placements per page type. Approved partners feed ads.txt. No ad, affiliate script, "
        "iframe or pixel is loaded in this phase; consent and security requirements come first."))


def advertising_draft(req: Request) -> Response:
    part = req.field("part")
    back = f"/management/advertising?scope={req.field('scope')}"

    def mutate(data: dict) -> dict:
        pid = req.field("pid", limit=40).strip()
        if part == "partner":
            if not pid:
                raise ServiceError("a partner id is required")
            preset = advertising.PRESETS.get(req.field("preset"), {})
            record = dict(data.setdefault("partners", {}).get(pid) or {})
            for key in ("name", "category", "seller_domain", "seller_name", "publisher_id", "relationship",
                        "certification_id", "documentation", "domain_requirements", "notes"):
                value = req.field(key, limit=600).strip() or preset.get(key, "")
                if value:
                    record[key] = value
                else:
                    record.pop(key, None)
            record["status"] = req.field("pstatus") or "proposed"
            data["partners"][pid] = record
        elif part == "assignment":
            if not pid:
                raise ServiceError("choose a partner")
            record = dict(data.setdefault("assignments", {}).get(pid) or {})
            for key, field_name in (("enabled", "enabled"), ("ads_txt", "ads_txt")):
                value = _tri_value(req.field(field_name))
                if value is None:
                    record.pop(key, None)
                else:
                    record[key] = value
            publisher = req.field("publisher_id", limit=100).strip()
            if publisher:
                record["publisher_id"] = publisher
            else:
                record.pop("publisher_id", None)
            if record:
                data["assignments"][pid] = record
            else:
                data["assignments"].pop(pid, None)
        elif part == "placement":
            plid = req.field("plid", limit=40).strip()
            if not plid:
                raise ServiceError("a placement id is required")
            placements = data.setdefault("placements", {})
            if req.field("remove") == "1":
                placements.pop(plid, None)
            else:
                page_type, _, position = req.field("position").partition(":")
                try:
                    priority = int(req.field("priority", "100") or 100)
                except ValueError:
                    raise ServiceError("priority must be a whole number") from None
                placements[plid] = {
                    "page_type": page_type, "position": position, "format": req.field("format"),
                    "active": req.field("active") == "on", "priority": priority,
                    "devices": [d.strip() for d in req.field("devices", limit=100).split(",") if d.strip()],
                    "label": req.field("label", limit=80).strip() or advertising.LABEL,
                    **({"partner": pid} if pid else {})}
        else:
            raise ServiceError("unknown form")
        return {k: v for k, v in data.items() if v}
    return _save(req, "ads", mutate, back)


# -- public files ----------------------------------------------------------------------------------------------------

def files_page(req: Request) -> Response:
    store, sites, conn = _store(req), _sites(req), cc(req).conn
    scope = _scope(req)
    selected = next((s for s in sites if s.site_id == req.arg("site")), sites[0] if sites else None)
    shown = ""
    if selected:
        eff = store.effective(selected.site_id, "files")["data"]
        paths = ["/robots.txt", "/ads.txt", "/.well-known/security.txt", *sorted(eff.get("verification") or {})]
        cards = []
        for path in paths:
            status, body_, _ = _render(req, selected, path)
            content = (f'<pre class="mono small">{h(body_)}</pre>' if status == 200 else
                       f'<p class="muted small">Not served (HTTP {status}): nothing configured or not complete.</p>')
            cards.append(ui.card(path, content, sub=f"HTTP {status} · exactly what {selected.domain} serves"))
        status, xml, _ = _render(req, selected, "/sitemap.xml")
        count = xml.count("<loc>") if status == 200 else 0
        info = [d["path"] for d in legal.available(store.effective(selected.site_id, "legal")["data"], site=selected,
                                                   settings=store.effective(selected.site_id, "settings")["data"],
                                                   ads=store.effective(selected.site_id, "ads")["data"])]
        cards.append(ui.card("/sitemap.xml", ui.kv([("URLs", h(count)), ("Information pages", h(", ".join(info) or "—")),
                                                    ("Canonical domain", h(seo_config.canonical_domain(
                                                        store.effective(selected.site_id, "seo")["data"], selected)))]),
                             sub="the engine's sitemap generator; only this site's public pages"))
        _, ads_problems = advertising.ads_txt_records(store.effective(selected.site_id, "ads")["data"])
        warn = "".join(f'<div class="small">{ui.badge("left out", "warn")} {h(p)}</div>' for p in ads_problems)
        picker = ('<form method="get" class="filters" action="/management/files">'
                  + ui.select("site", "Website", [(s.site_id, s.name or s.domain) for s in sites], selected.site_id,
                              autosubmit=True, blank=None) + "</form>")
        shown = picker + warn + '<div class="grid cols-2">' + "".join(cards) + "</div>"
    history = ui.table(["Revision", "Scope", "Kind", "Status", "Note", "Activated"], (
        [ui.link(f"/platform/config/revisions/{r['revision_id']}", f"#{r['revision_id']} v{r['version']}"),
         h(_scope_label(conn, r["scope"])), h(r["kind"]), ui.badge(r["status"]), f'<span class="small">{h(r["note"])}</span>',
         f'{ui.fmt_time(r["activated_at"])} {h(r["activated_by"] or "")}']
        for r in sorted(store.history(kind="files", limit=30) + store.history(kind="ads", limit=30),
                        key=lambda r: -r["revision_id"])[:30]), empty_text="No public-file revisions yet")
    editor = ""
    if can(req, "admin"):
        own, _ = _base(store, scope, "files")
        hidden = f'<input type="hidden" name="scope" value="{h(scope)}">'
        note = ui.field("note", "Why this change", required=True)
        rules = "\n".join(f"{v} {k}" for k, v in ((own.get("robots") or {}).get("rules") or {}).items())
        ads_cfg, sec = own.get("ads_txt") or {}, own.get("security_txt") or {}
        robots_form = ui.post_form(req, "/management/files/draft", hidden + '<input type="hidden" name="part" '
                                   'value="robots">' + ui.field("rules", "robots.txt rules of this scope", rules,
                                                                kind="textarea",
                                                                help_text="one per line: disallow /path · allow /path · "
                                                                          "none /path (removes an inherited rule)")
                                   + note + ui.button("Save robots rules as draft", kind="primary"), cls="")
        ads_form = ui.post_form(req, "/management/files/draft", hidden + '<input type="hidden" name="part" '
                                'value="ads_txt">' + _tri("enabled", "Serve ads.txt", ads_cfg.get("enabled"))
                                + ui.field("extra", "Extra ads.txt lines", "\n".join(ads_cfg.get("extra_lines") or []),
                                           kind="textarea", help_text="domain, account id, DIRECT|RESELLER[, cert id] "
                                                                      "or a variable such as ownerdomain=…")
                                + ui.field("contact", "contact= (mailto: or https://)", ads_cfg.get("contact", ""))
                                + note + ui.button("Save ads.txt settings as draft", kind="primary"), cls="")
        verify_form = ui.post_form(req, "/management/files/draft", hidden + '<input type="hidden" name="part" '
                                   'value="verification"><div class="form-grid">'
                                   + ui.field("path", "Path", placeholder="/google1234567890abcdef.html", required=True)
                                   + ui.field("purpose", "Purpose", placeholder="Google Search Console") + "</div>"
                                   + ui.field("content", "Content (plain text)", kind="textarea",
                                              help_text="leave empty and save to remove the file")
                                   + note + ui.button("Save verification file as draft", kind="primary"), cls="")
        security_form = ui.post_form(req, "/management/files/draft", hidden + '<input type="hidden" name="part" '
                                     'value="security_txt"><div class="form-grid">'
                                     + ui.field("contacts", "Contacts", "\n".join(sec.get("contact") or []),
                                                kind="textarea", help_text="mailto: or https://, one per line")
                                     + ui.field("expires", "Expires", sec.get("expires", ""), kind="date")
                                     + ui.field("policy", "Policy (https://)", sec.get("policy", ""))
                                     + ui.field("languages", "Preferred languages", sec.get("preferred_languages", ""),
                                                placeholder="da, en") + "</div>"
                                     + note + ui.button("Save security.txt as draft", kind="primary"), cls="")
        editor = ('<div class="section-gap">' + ui.card(
            f"Edit · {_scope_label(conn, scope)}", _scope_picker(req, "/management/files", scope)
            + '<div class="grid cols-2">' + ui.card("robots.txt", robots_form) + ui.card("ads.txt", ads_form)
            + ui.card("Domain verification", verify_form) + ui.card("security.txt", security_form) + "</div>",
            sub="partner records for ads.txt come from Advertising & Affiliates") + "</div>")
    body = (ui.card("Served files", shown or ui.empty("No sites"), sub="rendered in-process by the public engine")
            + '<div class="section-gap">' + ui.card("Version history", history, flush=True,
                                                     sub="public files and partner configuration") + "</div>" + editor)
    return _page(req, "Public files", "/management/files", body, text=(
        "robots.txt, ads.txt, domain verification files and security.txt are generated per domain from central "
        "configuration; nothing is edited on a server. While Shadow Mode is on, on staging installations and for "
        "inactive or noindex sites robots.txt disallows everything."))


def files_draft(req: Request) -> Response:
    part = req.field("part")
    back = f"/management/files?scope={req.field('scope')}"

    def mutate(data: dict) -> dict:
        if part == "robots":
            rules = {}
            for line in req.field("rules", limit=20000).splitlines():
                if not line.strip():
                    continue
                rule, _, path = line.strip().partition(" ")
                if rule.lower() not in public_files.RULES or not path.strip():
                    raise ServiceError(f"robots.txt line {line.strip()!r}: write disallow /path, allow /path or "
                                       "none /path")
                rules[path.strip()] = rule.lower()
            data["robots"] = {"rules": rules} if rules else {}
        elif part == "ads_txt":
            cfg = data.setdefault("ads_txt", {})
            enabled = _tri_value(req.field("enabled"))
            if enabled is None:
                cfg.pop("enabled", None)
            else:
                cfg["enabled"] = enabled
            lines = [x.strip() for x in req.field("extra", limit=20000).splitlines() if x.strip()]
            if lines:
                cfg["extra_lines"] = lines
            else:
                cfg.pop("extra_lines", None)
            contact = req.field("contact", limit=300).strip()
            if contact:
                cfg["contact"] = contact
            else:
                cfg.pop("contact", None)
        elif part == "verification":
            path = req.field("path", limit=200).strip()
            files = data.setdefault("verification", {})
            content = req.field("content", limit=1000).strip()
            if not content:
                files.pop(path, None)
            else:
                files[path] = {"content": content, **({"purpose": req.field("purpose", limit=200).strip()}
                                                      if req.field("purpose").strip() else {})}
        elif part == "security_txt":
            sec = {"contact": [x.strip() for x in req.field("contacts", limit=2000).splitlines() if x.strip()],
                   "expires": req.field("expires", limit=20).strip(), "policy": req.field("policy", limit=300).strip(),
                   "preferred_languages": req.field("languages", limit=40).strip()}
            data["security_txt"] = {k: v for k, v in sec.items() if v}
        else:
            raise ServiceError("unknown form")
        return {k: v for k, v in data.items() if v}
    return _save(req, "files", mutate, back)


# -- SEO -------------------------------------------------------------------------------------------------------------

SEO_FIELDS = [("site_name", "Site name"), ("title_template", "Title template"), ("home_title", "Front page title"),
              ("default_description", "Default description"), ("social_image", "Social image (Media Engine id)"),
              ("twitter_site", "X/Twitter account")]


def seo_page(req: Request) -> Response:
    store, sites, conn = _store(req), _sites(req), cc(req).conn
    scope = _scope(req)
    eff = {s.site_id: store.effective(s.site_id, "seo") for s in sites}
    flat = {s.site_id: sc._flatten(eff[s.site_id]["data"]) for s in sites}
    keys = [k for k, _ in SEO_FIELDS] + ["robots.index", "robots.follow", "canonical.host",
                                         "structured_data.organization", "sitemap.info_pages"]
    matrix = ui.table(["Setting", *[s.name or s.domain for s in sites]], (
        [f"<code>{h(k)}</code>"] + [
            f'<span class="small">{h(flat[s.site_id].get(k) if flat[s.site_id].get(k) not in ("", None) else "—")}</span>'
            + _sources_note(eff[s.site_id]["sources"], k) for s in sites] for k in keys))
    checks = []
    for s in sites:
        try:
            status, html, _ = _render(req, s, "/")
            r = seo_report(html, s.domain) if status == 200 else None
        except Exception as exc:  # shown to signed-in staff only
            r, status = {"problems": [f"{type(exc).__name__}"]}, 500
        checks.append([h(s.name or s.domain), ui.badge(str(status), "ok" if status == 200 else "bad"),
                       (f'<div><strong>{h(r["title"])}</strong></div><div class="small mono">{h(r["canonical"])}</div>'
                        f'<div class="small">robots {h(r["robots"])} · {h(", ".join(t or "?" for t in r["schema"]))}'
                        "</div>") if r and "title" in r else "—",
                       "".join(f'<div class="small">{ui.badge("check", "warn")} {h(p)}</div>' for p in r["problems"])
                       if r and r["problems"] else ui.badge("ok", "ok")])
    editor = ""
    if can(req, "admin"):
        own, _ = _base(store, scope, "seo")
        hidden = f'<input type="hidden" name="scope" value="{h(scope)}">'
        fields = "".join(ui.field(f"s_{k}", label, own.get(k, ""), help_text="empty = inherit") for k, label in SEO_FIELDS)
        selects = (_tri("index", "Indexing (index)", (own.get("robots") or {}).get("index"))
                   + _tri("follow", "Follow links", (own.get("robots") or {}).get("follow"))
                   + ui.select("canonical", "Canonical host", [("inherit", "Inherit"), *seo_config.CANONICAL_HOSTS.items()],
                               (own.get("canonical") or {}).get("host", "inherit"), blank=None)
                   + _tri("organization", "Organization structured data",
                          (own.get("structured_data") or {}).get("organization"))
                   + _tri("info_pages", "Information pages in the sitemap", (own.get("sitemap") or {}).get("info_pages")))
        form = ui.post_form(req, "/management/seo/draft", hidden + '<div class="form-grid">' + fields + selects + "</div>"
                            + ui.field("note", "Why this change", required=True)
                            + ui.button("Save SEO settings as draft", kind="primary"), cls="")
        editor = ('<div class="section-gap">' + ui.card(f"Edit · {_scope_label(conn, scope)}",
                                                        _scope_picker(req, "/management/seo", scope) + form,
                                                        sub="{title} and {site} in the title template") + "</div>")
    body = (ui.card("Effective SEO settings", matrix, flush=True, sub="value · where it is set")
            + '<div class="section-gap">' + ui.card("Metadata check (front page)", ui.table(
                ["Site", "HTTP", "Title / canonical / robots / schema", "Findings"], checks), flush=True,
                sub="rendered in-process; while Shadow Mode is on every page is noindex") + "</div>" + editor)
    return _page(req, "SEO & metadata", "/management/seo", body, text=(
        "Title templates, descriptions, Open Graph and X metadata, canonical host, structured-data defaults and "
        "robots directives. The defaults reproduce the existing SEO exactly; canonical URLs always use the "
        "registered domain over https."))


def seo_draft(req: Request) -> Response:
    back = f"/management/seo?scope={req.field('scope')}"

    def mutate(data: dict) -> dict:
        for key, _ in SEO_FIELDS:
            value = req.field(f"s_{key}", limit=400).strip()
            if value:
                data[key] = value
            else:
                data.pop(key, None)
        for group, key, field_name in (("robots", "index", "index"), ("robots", "follow", "follow"),
                                       ("structured_data", "organization", "organization"),
                                       ("sitemap", "info_pages", "info_pages")):
            value = _tri_value(req.field(field_name))
            part = data.setdefault(group, {})
            if value is None:
                part.pop(key, None)
            else:
                part[key] = value
        host = req.field("canonical")
        canonical = data.setdefault("canonical", {})
        if host in seo_config.CANONICAL_HOSTS:
            canonical["host"] = host
        else:
            canonical.pop("host", None)
        return {k: v for k, v in data.items() if v not in ({}, "", None)}
    return _save(req, "seo", mutate, back)


# -- brand & identity ------------------------------------------------------------------------------------------------

def identity_page(req: Request) -> Response:
    store, sites, conn = _store(req), _sites(req), cc(req).conn
    scope = _scope(req)
    rows = []
    for s in sites:
        brand = store.effective(s.site_id, "brand")
        ident = identity.of(brand["data"])
        settings = store.effective(s.site_id, "settings")
        rows.append([
            f'<strong>{h(brand["data"]["name"])}</strong><div class="small muted">{h(s.domain)} · logo: '
            f'{h(brand["data"].get("logo_url") or brand["data"]["logo_text"])}</div>',
            f'<span class="small">{h(ident.get("description") or "—")}</span>'
            + _sources_note(brand["sources"], "identity.description"),
            f'<span class="small">{h(settings["data"].get("contact_email") or "—")}</span>'
            + _sources_note(settings["sources"], "contact_email")
            + "".join(f'<div class="small">{h(v)}</div>' for v in (ident.get("contact") or {}).values() if v),
            " ".join(ui.ext_link(u, n) for n, u in identity.social_links(brand["data"])) or "—",
            "<br>".join(f'<span class="small">{h(label)} → {h(href)}</span>' for label, href in
                        identity.footer_links(brand["data"])) or "—",
            f'<span class="small">{h(ident.get("footer_text") or "—")}</span>'])
    table = ui.table(["Brand", "Short description", "Contact", "Social profiles", "Standard links", "Footer text"],
                     rows, empty_text="No sites")
    editor = ""
    if can(req, "admin"):
        own, _ = _base(store, scope, "brand")
        ident = identity.of(own)
        contact = ident.get("contact") or {}
        hidden = f'<input type="hidden" name="scope" value="{h(scope)}">'
        links = "\n".join(f'{x.get("label", "")} | {x.get("href", "")}' for x in ident.get("links") or [])
        form = ui.post_form(req, "/management/identity/draft", hidden
                            + ui.field("description", "Short description", ident.get("description", ""),
                                       help_text="used for SEO, structured data and the about page; empty = inherit")
                            + ui.field("footer_text", "Footer text", ident.get("footer_text", ""), kind="textarea")
                            + '<div class="form-grid">' + "".join(
                                ui.field(f"so_{n}", label, (ident.get("social") or {}).get(n, ""),
                                         placeholder="https://") for n, label in identity.SOCIAL.items())
                            + ui.field("phone", "Phone", contact.get("phone", ""))
                            + ui.field("address", "Postal address", contact.get("address", "")) + "</div>"
                            + ui.field("links", "Standard footer links", links, kind="textarea",
                                       help_text="one per line: Label | /path or https://…")
                            + ui.field("note", "Why this change", required=True)
                            + ui.button("Save identity as draft", kind="primary"), cls="")
        editor = ('<div class="section-gap">' + ui.card(
            f"Edit · {_scope_label(conn, scope)}", _scope_picker(req, "/management/identity", scope) + form,
            sub="saved as a brand revision of this scope; colours, fonts and design tokens are kept") + "</div>")
    body = (ui.card("Identity per website", table, flush=True,
                    sub="logo, colours and fonts stay in Site configuration → Brand profiles; the contact e-mail in "
                        "Local settings") + editor)
    return _page(req, "Brand & identity", "/management/identity", body, text=(
        "Site information on the existing brand profiles: short description, contact details, social profiles, "
        "footer text and standard links. The footer, the about and contact pages and the structured data read them."))


def identity_draft(req: Request) -> Response:
    back = f"/management/identity?scope={req.field('scope')}"

    def mutate(data: dict) -> dict:
        ident = {}
        for key in ("description", "footer_text"):
            value = req.field(key, limit=1000).strip()
            if value:
                ident[key] = value
        social = {n: req.field(f"so_{n}", limit=400).strip() for n in identity.SOCIAL if req.field(f"so_{n}").strip()}
        if social:
            ident["social"] = social
        contact = {k: req.field(k, limit=300).strip() for k in ("phone", "address") if req.field(k).strip()}
        if contact:
            ident["contact"] = contact
        links = []
        for line in req.field("links", limit=5000).splitlines():
            if not line.strip():
                continue
            label, sep, href = line.partition("|")
            if not sep:
                raise ServiceError(f"link line {line.strip()!r}: write Label | /path")
            links.append({"label": label.strip(), "href": href.strip()})
        if links:
            ident["links"] = links
        if ident:
            data["identity"] = ident
        else:
            data.pop("identity", None)
        return data
    return _save(req, "brand", mutate, back)


# -- changes & publishing --------------------------------------------------------------------------------------------

def changes_page(req: Request) -> Response:
    store, conn = _store(req), cc(req).conn
    pending = st.pending_summary(store)
    open_table = ui.table(["Draft", "Area", "Scope", "Note", "Created", "Validation", "Approval"], (
        [ui.link(f"/platform/config/revisions/{r['revision_id']}", f"#{r['revision_id']} v{r['version']}"),
         h(r["label"]), h(_scope_label(conn, r["scope"])), f'<span class="small">{h(r["note"])}</span>',
         f'{ui.fmt_time(r["created_at"])} {h(r["created_by"])}',
         ui.badge(f"{len(r['errors'])} error(s)", "bad") if r["errors"] else ui.badge("valid", "ok"),
         (ui.badge("approved", "ok") if r["approved"] else ui.badge("needs approval", "warn"))
         if r["needs_approval"] else ui.badge("not required")] for r in pending), empty_text="No open drafts")
    approvals = conn.execute("SELECT a.*, r.kind, r.scope, r.version, r.status FROM config_approvals a JOIN "
                             "config_revisions r ON r.revision_id = a.revision_id ORDER BY a.approval_id DESC LIMIT 30"
                             ).fetchall()
    approval_table = ui.table(["Revision", "Area", "Scope", "Approved", "Now"], (
        [ui.link(f"/platform/config/revisions/{a['revision_id']}", f"#{a['revision_id']} v{a['version']}"),
         h(sm.KIND_LABELS.get(a["kind"], a["kind"])), h(_scope_label(conn, a["scope"])),
         f'{ui.fmt_time(a["approved_at"])} {h(a["approved_by"])}', ui.badge(a["status"])] for a in approvals),
        empty_text="No approvals yet")
    recent = [r for r in store.history(limit=200) if r["kind"] in (*sm.MANAGED_KINDS, "brand")][:30]
    history = ui.table(["Revision", "Area", "Scope", "Status", "Note", "Activated"], (
        [ui.link(f"/platform/config/revisions/{r['revision_id']}", f"#{r['revision_id']} v{r['version']}"),
         h(sm.KIND_LABELS.get(r["kind"], "Brand & identity" if r["kind"] == "brand" else r["kind"])),
         h(_scope_label(conn, r["scope"])), ui.badge(r["status"]), f'<span class="small">{h(r["note"])}</span>',
         f'{ui.fmt_time(r["activated_at"])} {h(r["activated_by"] or "")}'] for r in recent),
        empty_text="No revisions yet")
    steps = ('<ol class="list small"><li><strong>Edit</strong> – a form in one of the areas saves a draft for a scope '
             "(global, group or site).</li><li><strong>Validate</strong> – the draft and the merged result for every "
             "affected site are checked (missing legal information, partner data, file formats, secrets).</li>"
             "<li><strong>Preview</strong> – the final content per site (legal pages, served files).</li>"
             "<li><strong>Affected sites</strong> – the impact preview lists every site and value that changes; local "
             "overrides are never overwritten.</li><li><strong>Approve</strong> – an administrator records the review "
             "(Site Management areas).</li><li><strong>Activate</strong> – an administrator activates; the websites "
             "read it on the next request. Rollback restores an earlier version as a new draft.</li></ol>"
             '<p class="small muted">Nothing is activated automatically and nothing is deployed. While Shadow Mode is '
             "on, no page is indexed.</p>")
    body = ('<div class="grid cols-2">' + ui.card("How a change is published", steps)
            + ui.card("Open drafts", open_table, flush=True) + "</div>"
            + '<div class="grid cols-2 section-gap">' + ui.card("Approvals", approval_table, flush=True)
            + ui.card("Recent revisions", history, flush=True, sub="Site Management and brand") + "</div>")
    return _page(req, "Changes & publishing", "/management/changes", body)
