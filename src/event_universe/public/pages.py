"""Page compositions of the public website (Visual Experience, Phase 8.2). Each page varies its sections
(mosaic, rail, tiles, editorial block, compact list) so no two sections look alike; all of them are shared
components, and the brand only chooses tokens and layout options."""
from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from . import components as c, data, seo


def _site_dict(site) -> dict:
    return {"site_id": site.site_id, "domain": site.domain, "active": site.active, "radius_km": site.radius_km}


def _hero_image(img: dict | None) -> str:
    if not img:
        return ""
    return f'<div class="hero-photo">{c.picture(img, sizes="hero", eager=True, use_hero=True)}</div>'


def home(eng, conn, ctx, today: date, preview: bool):
    site, f, s, brand = ctx.site, ctx.features, ctx.settings, ctx.brand
    days, city = int(s["listing_days"]), site.city or site.name
    layout = brand.get("layout", {}).get("hero", "image")
    stats = data.site_stats(conn, site.site_id, today, days)
    cats = data.categories(conn, site.site_id, today, days)
    upcoming, _ = data.list_events(conn, site.site_id, today, listing_days=days, limit=30)
    weekend, _ = data.list_events(conn, site.site_id, today, listing_days=days, when="weekend", limit=10)
    feature = next((ev for ev in upcoming if ev["image"]), upcoming[0] if upcoming else None)
    picked = upcoming[:5]
    highlights, seen = [], {ev["id"] for ev in picked}
    categories_seen: set[str] = set()
    for ev in upcoming[5:]:
        if ev["category"] not in categories_seen and ev["id"] not in seen:
            highlights.append(ev)
            categories_seen.add(ev["category"])
        if len(highlights) == 4:
            break
    later = [ev for ev in upcoming[5:] if ev not in highlights][:6]
    search = (f'<form class="hero-search" action="/events" method="get" role="search"><label class="sr-only" '
              f'for="q">Søg efter events</label><input id="q" type="search" name="q" maxlength="100" '
              f'placeholder="Kunstner, sted eller kategori"><button type="submit">Find events</button></form>'
              if f["search"] else "")
    chips = c.category_chips(cats[:6]) if f["category_filters"] else ""
    tagline = s.get("tagline") or f"Koncerter, kultur, sport og oplevelser i {city} og omegn."
    feature_link = (f'<a class="hero-feature" href="{c.e(feature["url"])}"><small>Udvalgt</small>'
                    f'<strong>{c.e(feature["title"])}</strong><span>{c.e(c.when(feature))}'
                    f'{" · " + c.e(feature["venue"]) if feature["venue"] else ""}</span></a>' if feature else "")
    stats_html = (f'<dl class="hero-stats"><div><dt>Kommende events</dt><dd>{stats["events"]}</dd></div>'
                  f'<div><dt>Steder</dt><dd>{stats["venues"]}</dd></div><div><dt>Område</dt>'
                  f'<dd>{site.radius_km:g} km</dd></div></dl>')
    image = feature["image"] if feature and layout in ("image", "split") else None
    copy = (f'<div class="hero-copy"><p class="eyebrow">{c.e(site.name or site.domain)}</p>'
            f'<h1>Det sker i {c.e(city)}</h1><p class="lead">{c.e(tagline)}</p>{search}{chips}</div>')
    if layout == "split" and image:
        hero_inner = f'{copy}<div class="hero-side">{_hero_image(image)}{feature_link}{stats_html}</div>'
        background = ""
    else:
        hero_inner = f'{copy}<div class="hero-side">{feature_link}{stats_html}</div>'
        background = _hero_image(image) if layout == "image" else ""
    hero = (f'<section class="hero hero-{c.e(layout)} hero-art" data-component="hero">{background}'
            f'<div class="wrap hero-inner">{hero_inner}</div></section>')
    sections = [hero]
    design = ctx.design_version
    if f["event_calendar"]:
        sections.append(c.section("Udvalgte kommende events", c.mosaic(picked, design, city) if picked else
                                  c.empty("Der er ingen kommende events i området lige nu."),
                                  more=("Alle events", "/events"),
                                  intro=f"Det næste, der sker inden for {site.radius_km:g} km af {city}."))
        sections.append(c.section("Denne weekend", c.rail(weekend, design, city, "Events denne weekend") if weekend
                                  else c.empty("Ingen events i weekenden endnu."),
                                  more=("Hele weekenden", "/weekend") if f["weekend_guides"] else
                                  ("Se kalenderen", "/events?when=weekend"), cls="alt"))
    if f["category_filters"] and cats:
        images = {}
        for ev in upcoming:
            if ev["image"] and ev["category"] and ev["category"] not in images:
                images[ev["category"]] = ev["image"]
        sections.append(c.section("Populære kategorier", c.category_tiles(cats[:8], images),
                                  intro="Find præcis den slags oplevelse, du er i humør til."))
    if f["editorial_articles"]:
        arts = data.articles(conn, _site_dict(site), today, preview=preview, limit=4)
        if arts:
            sections.append(c.section("Guides og artikler", c.editorial_block(arts), more=("Alle artikler",
                                                                                      "/articles"), cls="ink",
                                      intro="Redaktionelt udvalgt og godkendt."))
    if highlights:
        sections.append(c.section("Kommende højdepunkter", c.event_grid(highlights, design, city, cls="four",
                                                                     variant="editorial")))
    if later:
        sections.append(c.section("Senere i kalenderen", c.compact_list(later, design, city), cls="alt",
                                  more=("Se alle", "/events")))
    description = (f"{stats['events']} kommende events i {city} og omegn: koncerter, kultur, sport og oplevelser "
                   f"samlet ét sted af {site.name or site.domain}.")
    return eng._frame(ctx, title=site.name or site.domain, description=description, path="/",
                      main="".join(sections), preview=preview, active="/",
                      image=image["url"] if image else None,
                      structured=[seo.website_schema(eng.seo_site(ctx), search=f["search"])])


def event(eng, conn, ctx, event_id: str, slug: str | None, today: date, preview: bool, *, not_found, page_cls):
    site = ctx.site
    ev = data.event_detail(conn, site.site_id, event_id, today)
    if ev is None:
        raise not_found
    if slug != ev["slug"]:
        return page_cls(301, "", headers=[("Location", ev["url"])], max_age=3600)
    city = site.city or site.name
    facts = [("Dato", c.e(c.date_long(ev["start"])))]
    facts.append(("Tidspunkt", c.e(f"kl. {ev['time']}") if ev["time_known"] else
                  '<span class="muted">Tidspunkt ikke bekræftet – se arrangørens side</span>'))
    if ev["venue"]:
        facts.append(("Sted", c.e(ev["venue"])))
    if ev["address"]:
        facts.append(("Adresse", c.e(", ".join(x for x in (ev["address"], f"{ev['postal_code'] or ''} "
                                                             f"{ev['city']}".strip()) if x))))
    elif ev["city"]:
        facts.append(("By", c.e(ev["city"])))
    if ev["category"]:
        facts.append(("Kategori", f'<a href="/events?{c.e(urlencode({"category": ev["category"]}))}">'
                                  f'{c.e(ev["category"])}</a>'))
    if ev["distance_km"] is not None:
        facts.append(("Afstand", c.distance(ev, city)))
    actions = ""
    if ev["ticket_url"] and ctx.features["ticket_links"] and not ev["cancelled"]:
        actions += (f'<a class="button secondary" href="{c.e(ev["ticket_url"])}" rel="noopener noreferrer nofollow '
                    f'sponsored" target="_blank">Billetter</a>')
    if ev["official_url"]:
        actions += (f'<a class="button" href="{c.e(ev["official_url"])}" rel="noopener noreferrer nofollow" '
                    f'target="_blank">Officiel eventside</a>')
    status = ('<p class="notice danger" role="status">Arrangementet er aflyst ifølge arrangøren.</p>'
              if ev["cancelled"] else "")
    description = "".join(f"<p>{c.e(p)}</p>" for p in ev["description"].split("\n") if p.strip())
    gallery = "".join(c.figure(img) for img in ev.get("images", [])[1:4])
    articles = data.articles_for_event(conn, _site_dict(site), ev["id"], today, preview) \
        if ctx.features["editorial_articles"] else []
    related = data.related(conn, site.site_id, ev, today, limit=8)
    crumbs = [("Forside", "/"), ("Events", "/events"), (ev["title"], ev["url"])]
    img = ev["image"]
    hero_media = (_hero_image(img) + (c.credit(img) if img.get("attribution") else "")) if img else ""
    main = (f'<article class="event-detail" data-component="event_detail">'
            f'<header class="detail-hero{"" if img else " no-image hero-art"}">{hero_media}'
            f'<div class="wrap detail-hero-inner">{c.breadcrumbs(crumbs[:2] + [(ev["title"], "")])}'
            f'<p class="kicker">{c.e(ev["category"] or "Event")}</p><h1>{c.e(ev["title"])}</h1>'
            f'<p class="when-line">{c.e(c.when(ev, long=True))}{" · " + c.e(ev["venue"]) if ev["venue"] else ""}</p>'
            f'<div class="hero-badges">{c.badges(ev)}</div></div></header>'
            f'<div class="wrap detail-layout"><div class="detail-main">{status}'
            + (f'<section class="prose"><h2>Om arrangementet</h2>{description}</section>' if description else
               '<section class="prose"><p class="muted">Arrangøren har ikke givet en beskrivelse. Se den officielle '
               "eventside for detaljer.</p></section>")
            + (f'<div class="gallery">{gallery}</div>' if gallery else "")
            + (f'<section class="prose"><h2>Læs også</h2><div class="grid">'
               + "".join(c.article_card(a) for a in articles[:2]) + "</div></section>" if articles else "")
            + f'</div><aside class="practical" aria-label="Praktisk information"><h2>Praktisk</h2><dl class="facts">'
            + "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in facts)
            + f'</dl><div class="actions">{actions}</div><p class="small muted">Priser og billetstatus vises ikke her, '
            "før de er bekræftet. Tjek arrangørens side.</p></aside></div></article>"
            + (c.section("Relaterede events", c.rail(related, ctx.design_version, city, "Relaterede events"),
                         cls="alt") if related else ""))
    summary = f"{c.date_long(ev['start'])}" + (f" kl. {ev['time']}" if ev["time_known"] else "") + \
              (f" · {ev['venue']}" if ev["venue"] else "")
    return eng._frame(ctx, title=ev["title"], description=f"{summary}. {ev['description']}".strip(), path=ev["url"],
                      main=main, preview=preview, og_type="website", image=img["url"] if img else None,
                      active="/events", structured=[seo.event_schema(ev, eng.seo_site(ctx)),
                                                    seo.breadcrumb_schema(eng.seo_site(ctx), crumbs)])


def articles(eng, conn, ctx, today: date, preview: bool):
    arts = data.articles(conn, _site_dict(ctx.site), today, preview=preview)
    body = (c.editorial_block(arts) + ('<div class="grid three section-gap">' + "".join(
        c.article_card(a) for a in arts[4:]) + "</div>" if len(arts) > 4 else "")) if arts else \
        c.empty("Der er ingen godkendte artikler for området endnu.")
    main = (f'<section class="page-head"><div class="wrap">{c.breadcrumbs([("Forside", "/"), ("Artikler", "")])}'
            f'<h1>Guides og artikler</h1><p class="lead">Redaktionelt indhold om events i '
            f'{c.e(ctx.site.city or ctx.site.name)}.</p></div></section><section class="section"><div class="wrap">'
            f"{body}</div></section>")
    return eng._frame(ctx, title="Guides og artikler", description=f"Guides og artikler om events i "
                      f"{ctx.site.city or ctx.site.name}.", path="/articles", main=main, preview=preview,
                      active="/articles")


def article(eng, conn, ctx, content_id: str, slug: str | None, today: date, preview: bool, *, not_found, page_cls):
    site = ctx.site
    art = data.article(conn, _site_dict(site), content_id, today, preview=preview)
    if art is None:
        raise not_found
    if slug != art["slug"]:
        return page_cls(301, "", headers=[("Location", art["url"])], max_age=3600)
    images = art.get("images") or ([art["image"]] if art["image"] else [])
    cover, rest = (images[0], images[1:]) if images else (None, [])
    related = data.events_by_ids(conn, site.site_id, art["event_ids"], today)
    blocks = []
    if art["sections"]:
        written = 0
        for sec in art["sections"]:
            if sec.get("quote"):
                blocks.append(c.pull_quote(sec["quote"], sec.get("cite", "")))
                continue
            blocks.append(f'<h2>{c.e(sec.get("heading"))}</h2><p>{c.e(sec.get("text"))}</p>')
            written += 1
            if written == 1 and art.get("fact_box", {}).get("rows"):
                box = art["fact_box"]
                blocks.append(c.fact_box(box.get("title") or "Fakta", [
                    (r["label"], c.e(r["value"]) + (f'<br><span class="muted">{c.e(r["event"])}</span>'
                                                     if r.get("event") else "")) for r in box["rows"][:8]]))
            elif written == 1 and related:
                blocks.append(c.fact_box("Fakta", [(c.date_short(ev["start"]), c.e(ev["title"]) + (
                    f'<br><span class="muted">{c.e(ev["venue"])}</span>' if ev["venue"] else "")) for ev in related[:4]]))
            if written == 2 and rest:
                blocks.append(f'<div class="gallery">{"".join(c.figure(img) for img in rest[:2])}</div>' if len(rest) > 1
                              else c.figure(rest[0], wide=True))
    else:
        blocks += [f"<h2>{c.e(b[3:])}</h2>" if b.startswith("## ") else f"<p>{c.e(b)}</p>"
                   for b in art["body"].split("\n") if b.strip()]
    if rest and not any('class="gallery"' in b or 'data-component="figure"' in b for b in blocks):
        blocks.append(f'<div class="gallery">{"".join(c.figure(img) for img in rest[:4])}</div>')
    sources = data.article_sources(conn, art["source_refs"])
    sources_html = ('<section class="sources"><h2>Kilder</h2><ul>' + "".join(
        f'<li><a href="{c.e(x["url"])}" rel="noopener noreferrer nofollow" target="_blank">{c.e(x["title"])}</a>'
        f'{" · " + c.e(x["publisher"]) if x["publisher"] else ""}</li>' for x in sources) + "</ul></section>"
        if sources else "")
    others = [a for a in data.articles(conn, _site_dict(site), today, preview=preview, limit=4) if a["id"] != art["id"]]
    date_html = (f'<p class="meta-line">Redaktionelt godkendt <time datetime="{c.e(art["approved_at"][:10])}">'
                 f'{c.e(c.date_long(art["approved_at"]))}</time></p>' if art["approved_at"] else "")
    crumbs = [("Forside", "/"), ("Artikler", "/articles"), (art["headline"], art["url"])]
    cover_html = (f'<figure class="article-cover wrap">{c.picture(cover, sizes="hero", eager=True, use_hero=True)}'
                  + (f'<figcaption>{" · ".join(x for x in (c.e(cover.get("caption")), c.e(cover.get("attribution"))) if x)}'
                     "</figcaption>" if cover.get("caption") or cover.get("attribution") else "") + "</figure>"
                  if cover else "")
    main = (f'<article class="article" data-component="article"><header class="article-hero wrap narrow">'
            f'{c.breadcrumbs(crumbs[:2] + [(art["headline"], "")])}<p class="kicker">Guide</p>'
            f'<h1>{c.e(art["headline"])}</h1>'
            + (f'<p class="subheadline">{c.e(art["subheadline"])}</p>' if art.get("subheadline") else "")
            + f'<p class="standfirst">{c.e(art["introduction"])}</p>{date_html}</header>'
            f'{cover_html}<div class="wrap narrow"><div class="prose">{"".join(blocks)}</div>{sources_html}</div>'
            "</article>"
            + (c.section("Events i artiklen", c.event_grid(related, ctx.design_version, site.city or site.name,
                                                           cls="three")) if related else "")
            + (c.section("Redaktionelle anbefalinger", '<div class="grid three">' + "".join(
                c.article_card(a) for a in others[:3]) + "</div>", cls="alt") if others else ""))
    return eng._frame(ctx, title=art["headline"], description=art["description"], path=art["url"], main=main,
                      preview=preview, og_type="article", image=cover["url"] if cover else None, active="/articles",
                      structured=[seo.article_schema({**art, "image": cover}, eng.seo_site(ctx)),
                                  seo.breadcrumb_schema(eng.seo_site(ctx), crumbs)])


def info_page(eng, ctx, doc: dict, preview: bool):
    """A legal or information page generated from its central template and the site's variables (Site Management
    M1). Only complete, approved and active pages reach this function."""
    from ..site_management import legal
    crumbs = [("Forside", "/"), (doc["title"], doc["path"])]
    first = next((s["text"] for s in doc["sections"] if s["text"].strip()), "")
    version = f'<p class="small muted">Version {c.e(doc["version"])}</p>' if doc.get("version") else ""
    main = (f'<section class="page-head"><div class="wrap narrow">{c.breadcrumbs([crumbs[0], (doc["title"], "")])}'
            f'<h1>{c.e(doc["title"])}</h1></div></section><section class="section"><div class="wrap narrow">'
            f'<div class="prose" data-component="info_page" data-page="{c.e(doc["page"])}">'
            f'{legal.document_html(doc)}</div>{version}</div></section>')
    return eng._frame(ctx, title=doc["title"], description=f'{doc["title"]}: {" ".join(first.split())}',
                      path=doc["path"], main=main, preview=preview,
                      structured=[seo.breadcrumb_schema(eng.seo_site(ctx), crumbs)])
