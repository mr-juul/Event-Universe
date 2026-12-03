"""Control Center → Website Preview. Renders every site in-process with the public website engine (the same code
that serves the public sites), checks configuration, brand, distribution, rendering, sitemap and SEO metadata, and
links to the local public server. Inactive sites are opened through a time-limited preview link (admin only).
Nothing here activates or publishes anything."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

from . import ui
from .base import act, actor, can, cc, render
from .http import Request, Response
from .services import ServiceError
from .ui import h
from .. import design_system as ds, design_tokens as dt, site_config as sc
from ..public import cache as preview_tokens, styleguide
from ..public.app import PublicEngine
from ..sites import SiteRegistry
from .views_platform import swatch


def _public_url(req: Request, domain: str) -> str:
    template = (cc(req).env.get("EVENT_UNIVERSE_PUBLIC_URL") or "http://{domain}.localhost:8800").strip()
    return template.replace("{domain}", domain).rstrip("/")


def _render(req: Request, site, path: str, params: dict | None = None):
    engine = PublicEngine(cc(req).settings, clock=cc(req).clock)
    page = engine.render(cc(req).conn, site, path, params or {}, preview=not site.active)
    return page.status, page.body if isinstance(page.body, str) else page.body.decode("utf-8", "replace"), page


def seo_report(html: str, domain: str) -> dict:
    def meta(attr: str, name: str) -> str | None:
        found = re.search(rf'<meta {attr}="{re.escape(name)}" content="([^"]*)"', html)
        return found.group(1) if found else None
    title = re.search(r"<title>(.*?)</title>", html, re.S)
    canonical = re.search(r'<link rel="canonical" href="([^"]*)"', html)
    types, problems = [], []
    for raw in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            types.append(json.loads(raw).get("@type"))
        except ValueError:
            problems.append("structured data is not valid JSON")
    description = meta("name", "description") or ""
    report = {"title": title.group(1) if title else None, "description": description,
              "canonical": canonical.group(1) if canonical else None, "og_title": meta("property", "og:title"),
              "og_url": meta("property", "og:url"), "og_type": meta("property", "og:type"),
              "robots": meta("name", "robots") or "index, follow", "schema": types}
    if not report["title"]:
        problems.append("missing <title>")
    if not 50 <= len(description) <= 160:
        problems.append(f"meta description is {len(description)} characters (aim for 50-160)")
    if not (report["canonical"] or "").startswith((f"https://{domain}/", f"https://www.{domain}/")):
        problems.append("canonical URL is not on the site's own domain")
    if report["og_url"] != report["canonical"]:
        problems.append("og:url differs from the canonical URL")
    report["problems"] = problems
    return report


def site_status(req: Request, site) -> dict:
    conn = cc(req).conn
    store = sc.ConfigStore(conn)
    checks = {}
    config_errors = []
    for kind in sc.ALL_KINDS:
        found = store.site_checks(site.site_id, kind)
        config_errors += [f"{kind}: {p['message']}" for p in found if p["level"] == "error"]
    checks["configuration"] = (not config_errors, "; ".join(config_errors) or "all kinds valid")
    brand_errors = [p["message"] for p in ds.validate_brand(store.effective(site.site_id, "brand")["data"])
                    if p["level"] == "error"]
    checks["brand"] = (not brand_errors, "; ".join(brand_errors) or "valid, WCAG AA contrast")
    linked = conn.execute("SELECT COUNT(*) FROM event_site_links WHERE site_id = ? AND active = 1",
                          (site.site_id,)).fetchone()[0]
    checks["distribution"] = (linked > 0 or not site.active,
                              f"{linked} linked events" if site.active else "inactive: receives events when active")
    try:
        status, _, _ = _render(req, site, "/")
        checks["rendering"] = (status == 200, f"front page HTTP {status}")
    except Exception as exc:  # shown to signed-in staff only
        checks["rendering"] = (False, f"{type(exc).__name__}: {exc}"[:200])
    try:
        status, body, _ = _render(req, site, "/sitemap.xml")
        locs = [n.text or "" for n in ET.fromstring(body.encode("utf-8")).iter(
            "{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
        foreign = [u for u in locs if not u.startswith(f"https://{site.domain}/")]
        checks["sitemap"] = (status == 200 and not foreign, f"{len(locs)} URLs" + (
            f"; {len(foreign)} on another domain" if foreign else ""))
    except Exception as exc:
        checks["sitemap"] = (False, f"{type(exc).__name__}: {exc}"[:200])
    checks["critical"] = (all(ok for ok, _ in checks.values()), "none" if all(ok for ok, _ in checks.values())
                          else "see failing checks")
    return checks


LABELS = {"configuration": "Configuration valid", "brand": "Brand profile valid",
          "distribution": "Geographic distribution", "rendering": "Rendering works", "sitemap": "Sitemap works",
          "critical": "No critical errors"}


def design_system_card(req: Request, site, brand_eff: dict, base: str) -> str:
    """Editorial design system (Design D1) for one site: its resolved design-2.0 tokens with the scope each value
    comes from, contrast and fallback checks, and the style guide rendered in-process by the public engine."""
    resolved = dt.resolve(dt.EDITORIAL_VERSION, brand_eff["data"], brand_sources=brand_eff["sources"])
    engine = PublicEngine(cc(req).settings, clock=cc(req).clock)
    try:
        status = engine.render(cc(req).conn, site, "/_design", {}, preview=True).status
    except Exception as exc:  # shown to signed-in staff only
        status = f"{type(exc).__name__}"
    rows = [[f'<code>{h(name)}</code>',
             (swatch(resolved.values[name]) if dt.TOKENS[name].kind == "color" else "")
             + f'<span class="mono small">{h(resolved.settings[name])}</span>',
             h(resolved.sources[name].split(":")[0])] for name in dt.OVERRIDABLE]
    checks = dt.contrast_problems(resolved.values) + resolved.problems
    findings = ("".join(f'<div class="small">{ui.badge(p["level"], "bad" if p["level"] == "error" else "warn")} '
                        f'{h(p["message"])}</div>' for p in checks)
                or f'{ui.badge("ok", "ok")} <span class="small">all contrast rules pass, no fallback</span>')
    version = ds.DESIGN_VERSIONS[dt.EDITORIAL_VERSION]
    links = (f'<li>{ui.ext_link(base + "/_design", "Style guide with this brand")}</li>'
             f'<li>{ui.ext_link(base + "/_design?tokens=defaults", "Style guide with global defaults")}</li>')
    accent_note = ""
    current = styleguide.legacy_accent(brand_eff["data"]) if brand_eff["sources"].get("colors.primary") else None
    own_accent = brand_eff["sources"].get("tokens.color.accent") == f"site:{site.site_id}"
    if current and not own_accent and current != resolved.values["color.accent"]:
        keeps = not dt.resolve(dt.EDITORIAL_VERSION, {"tokens": {"color.accent": current}}).problems
        accent_note = (f'<div class="small">{ui.badge("brand colour", "warn")} Design {dt.EDITORIAL_VERSION} would use '
                       f'the global accent {swatch(resolved.values["color.accent"])}{h(resolved.values["color.accent"])}'
                       f', not this site\'s current colour {swatch(current)}{h(current)}. '
                       + (f'To keep it, activate the brand revision <code>{h(json.dumps({"tokens": {"color.accent": current}}))}'
                          f'</code> before the site moves to {dt.EDITORIAL_VERSION}.' if keeps else
                          "That colour does not meet the editorial contrast rules; choose an accessible accent.")
                       + f' {ui.ext_link(base + "/_design?accent=legacy", "Preview it")}</div>')
    design = sc.ConfigStore(cc(req).conn).effective(site.site_id, "design")["data"]["version"]
    in_use = ds.token_set(design) == "editorial"
    return ui.card(
        f"Design system {dt.EDITORIAL_VERSION} (editorial)",
        ui.kv([("Status", ui.badge("in use" if in_use else version["status"], "ok" if in_use else "warn")
                + ' <span class="small muted">'
                + ("the house style (EventCPH design) on this site" if in_use else
                   "released; the Site Design agent moves this site to the house style") + "</span>"),
               ("Style guide", ui.badge(f"HTTP {status}", "ok" if status == 200 else "bad")
                + f'<ul class="list">{links}</ul>'),
               ("Checks", findings + accent_note)])
        + ui.table(["Overridable token", "Value", "Set in"], rows),
        sub="tokens: design default ← global ← groups ← site")


def website_preview(req: Request, site_id: str | None = None, new_link: str = "") -> Response:
    conn = cc(req).conn
    sites = SiteRegistry(conn).list()
    selected = next((s for s in sites if s.site_id == (site_id or req.arg("site"))), sites[0] if sites else None)
    statuses = {s.site_id: site_status(req, s) for s in sites}
    overview = ui.table(["Site", "Status", *LABELS.values()], (
        [ui.link(f"/website-preview?site={s.site_id}", s.name or s.domain) + f'<div class="small muted">'
         f'{h(s.domain)}</div>', ui.badge("active" if s.active else "inactive")]
        + [ui.badge("ok" if statuses[s.site_id][k][0] else "fail", "ok" if statuses[s.site_id][k][0] else "bad")
           + f'<div class="small muted">{h(statuses[s.site_id][k][1])}</div>' for k in LABELS] for s in sites),
        empty_text="No sites")
    detail = ""
    if selected:
        store = sc.ConfigStore(conn)
        eff = store.effective_all(selected.site_id)
        brand = eff["brand"]["data"]
        base = _public_url(req, selected.domain)
        _, home_html, _ = _render(req, selected, "/")
        event_link = re.search(r'href="(/events/[A-Za-z0-9-]+/[a-z0-9-]+)"', home_html)
        article_link = re.search(r'href="(/articles/[A-Za-z0-9-]+/[a-z0-9-]+)"', home_html)
        pages = [("Front page", "/"), ("Event listing", "/events")]
        if event_link:
            pages.append(("Event detail", event_link.group(1)))
        pages.append(("Articles", "/articles"))
        if article_link:
            pages.append(("Article", article_link.group(1)))
        pages += [("Sitemap", "/sitemap.xml"), ("robots.txt", "/robots.txt")]
        seo_rows = []
        for label, path in pages[:5]:
            try:
                status, html, _ = _render(req, selected, path)
            except Exception as exc:
                seo_rows.append([h(label), ui.badge("error", "bad"), f'<span class="small">{h(type(exc).__name__)}: '
                                 f'{h(str(exc)[:160])}</span>', "", ""])
                continue
            r = seo_report(html, selected.domain) if status == 200 and html.startswith("<!doctype") else None
            seo_rows.append([
                ui.ext_link(base + path, label) if selected.active else h(label),
                ui.badge(str(status), "ok" if status == 200 else "bad"),
                (f'<div><strong>{h(r["title"])}</strong></div><div class="small">{h(r["description"])}</div>'
                 f'<div class="small mono">{h(r["canonical"])}</div>') if r else "—",
                (f'<span class="small">{h(", ".join(t or "?" for t in r["schema"]) or "—")} · robots '
                 f'{h(r["robots"])}</span>') if r else "—",
                ("".join(f'<div class="small">{ui.badge("check", "warn")} {h(p)}</div>' for p in r["problems"])
                 or ui.badge("ok", "ok")) if r else "—"])
        seo_table = ui.table(["Page", "HTTP", "Title / description / canonical", "Schema", "Findings"], seo_rows)
        features = " ".join(ui.tag(sc.FEATURES[k][0]) for k, on in eff["features"]["data"].items() if on)
        links = "".join(f'<li>{ui.ext_link(base + p, t)}</li>' for t, p in pages)
        if not selected.active:
            links = ('<li class="muted">The site is inactive: the public server answers 404. Use a preview link.</li>')
        token_form = ""
        if can(req, "admin"):
            token_form = (ui.action_button(req, "/website-preview/token", "Create preview link (60 min)",
                                           icon_name="eye", fields={"site_id": selected.site_id}, small=False)
                          + ui.action_button(req, "/website-preview/revoke", "Revoke preview links", kind="ghost",
                                             fields={"site_id": selected.site_id}, small=False))
        link = new_link
        shown = (f'<div class="notice ok">{ui.icon("eye")}<span>Preview link (shown once, valid 60 minutes, this '
                 f'site only): <a href="{h(link)}" target="_blank" rel="noopener">{h(link)}</a></span></div>'
                 if link else "")
        detail = (
            '<div class="grid cols-2 section-gap">'
            + ui.card(f"{selected.name or selected.domain}", ui.kv([
                ("Domain", h(selected.domain)), ("Status", ui.badge("active" if selected.active else "inactive")),
                ("Local address", ui.ext_link(base + "/", base + "/") if selected.active else h(base + "/")),
                ("Brand", "".join(swatch(brand["colors"][k]) for k in ds.COLOR_KEYS) + h(brand["name"])),
                ("Fonts", h(f'{brand["typography"]["heading"]} / {brand["typography"]["body"]} · scale '
                            f'{brand["typography"]["scale"]}')),
                ("Design version", h(eff["design"]["data"]["version"])), ("Features on", features or "—")]))
            + ui.card("Open the website", f'<ul class="list">{links}</ul>{shown}{token_form}',
                      sub="same engine as the public sites") + "</div>"
            + '<div class="section-gap">' + ui.card("SEO metadata check", seo_table, flush=True,
                                                     sub="rendered in-process by the public engine") + "</div>"
            + '<div class="section-gap">' + design_system_card(req, selected, eff["brand"], base) + "</div>")
    body = (ui.page_head("Website preview", eyebrow="PLATFORM",
                         text="Every site rendered by the one public website engine. Start the local server with "
                              "<code>python -m event_universe site serve</code>. Preview never activates or "
                              "publishes anything.")
            + ui.card("Site status", overview, flush=True) + detail)
    return render(req, "Website preview", body, (("Sites", "/sites"), ("Website preview", "")))


def website_preview_page(req: Request) -> Response:
    return website_preview(req)


def preview_token(req: Request) -> Response:
    site_id = req.field("site_id")
    try:
        site = SiteRegistry(cc(req).conn).get(site_id)
        token = preview_tokens.issue_preview(cc(req).conn, site.site_id, actor=actor(req), clock=cc(req).clock)
    except ValueError as exc:
        return Response.redirect(f"/website-preview?site={site_id}", error=str(exc))
    link = f"{_public_url(req, site.domain)}/_preview?token={token}"
    return website_preview(req, site.site_id, new_link=link)


def revoke_tokens(req: Request) -> Response:
    site_id = req.field("site_id")
    return act(f"/website-preview?site={site_id}", lambda: f"{preview_tokens.revoke_previews(cc(req).conn, site_id, actor=actor(req), clock=cc(req).clock)} preview link(s) revoked")
