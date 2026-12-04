"""Public pages in editorial design 2.0 (the EventCPH D2.1 house style: ink masthead, cover hero with tonight's
agenda, accent quick-link band, spotlight, poster rails, colour bands, day columns and an agenda). Used for every
site whose design version uses the editorial token set; the 1.x pages in pages.py stay unchanged.

Same contracts as pages.py: the read model comes from public/data.py (rights-checked images, site-linked events,
approved articles), every component comes from public/editorial.py, and nothing here contains a colour, size or
font. Missing data leaves a section out instead of showing an empty or misleading block."""
from __future__ import annotations

import re
from datetime import date, timedelta
from urllib.parse import urlencode

from . import ads as ads_mod, components as c, data, editorial as ed, seo

E = c.e


def _site_dict(site) -> dict:
    return {"site_id": site.site_id, "domain": site.domain, "active": site.active, "radius_km": site.radius_km}


def _city(ctx) -> str:
    return ctx.site.city or ctx.site.name or ctx.site.domain


def _image(url: str | None) -> dict | None:
    return ({"url": url, "attribution": "", "alt": "", "caption": "", "srcset": "", "srcset_webp": "", "width": None,
             "height": None, "hero_url": url, "local": False} if url else None)


def _featured(conn, ctx, today: date, preview: bool, exclude: set[str]) -> str:
    """The featured slot under "Ugens udvalgte": sponsored first, then the owner's pick, else chosen automatically."""
    from .. import featured
    item = featured.slot(conn, _site_dict(ctx.site), today, exclude_events=exclude, preview=preview)
    if not item:
        return ""
    sponsored = item["kind"] == "sponsored"
    kicker = f"Sponsoreret · i samarbejde med {item['sponsor']}" if sponsored else "Fremhævet"
    body = ed.hero("split", kicker=kicker, title=item["headline"], lede=ed._clip(item["introduction"] or "", 240),
                   image=_image(item["image"]), level="h2", size="small", cta=("Læs mere", item["url"]),
                   image_position="left")
    return (f'<section class="ed-section ed-section--tight ed-featured{" ed-featured--sponsored" if sponsored else ""}" '
            f'data-component="featured" data-kind="{E(item["kind"])}">{body}</section>')


def featured_page(eng, conn, ctx, feature_id: str, slug: str | None, today: date, preview: bool, *, not_found,
                  page_cls):
    """The owner's own piece (sponsored or pinned) as a full page; only while it runs."""
    from .. import featured
    from ..site_management.legal import body_html
    item = featured.is_visible(conn, feature_id, ctx.site.site_id, today)
    if item is None:
        raise not_found
    url = f"/fremhaevet/{feature_id}/{data.slugify(item['headline'])}"
    if slug != data.slugify(item["headline"]):
        return page_cls(301, "", headers=[("Location", url)], max_age=3600)
    sponsored = bool(item["sponsored"])
    label = f"Sponsoreret indhold · i samarbejde med {item['sponsor']}" if sponsored else "Redaktionen anbefaler"
    hero = ed.article_hero({"headline": item["headline"], "introduction": item["introduction"],
                            "image": _image(item["image_url"]), "type": "guide"},
                           crumbs=[("Forside", "/"), (item["headline"], "")], label=label, layout="cover")
    rel = "sponsored noopener" if sponsored else "noopener"
    link = (f'<p><a class="ed-button ed-button--accent" href="{E(item["link_url"])}" rel="{rel}" target="_blank">'
            f'{E(item["link_text"] or "Læs mere")}</a></p>') if item["link_url"] else ""
    notice = (f'<p class="ed-notice" role="note">Dette er sponsoreret indhold betalt af {E(item["sponsor"])}.</p>'
              if sponsored else "")
    blocks = []
    for block in (item["body"] or "").replace("\r\n", "\n").split("\n\n"):
        block = block.strip()
        if block.startswith("## "):
            heading, _, rest = block.partition("\n")
            blocks.append(f"<h2>{E(heading[3:].strip())}</h2>" + (body_html(rest) if rest.strip() else ""))
        elif block:
            blocks.append(body_html(block))
    main = hero + _band(f'<div class="ed-stack">{notice}<div class="ed-prose">{"".join(blocks)}</div>{link}'
                        f'{ads_mod.slot(eng.ads(ctx, preview), "article", "before_gallery")}</div>')
    page = eng._frame(ctx, title=item["headline"], description=item["introduction"] or item["headline"], path=url,
                      main=main, preview=preview, og_type="article", image=item["image_url"] or None)
    if sponsored:  # paid content is not offered to search engines as editorial content
        page.body = page.body.replace("<title>", '<meta name="robots" content="noindex, follow"><title>', 1)
    return page


WEEKDAYS = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
MONTHS = ("januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september", "oktober", "november",
          "december")


def _kind_noun(ev: dict) -> str:
    category = (ev.get("category") or "").lower()
    if any(k in category for k in ("musik", "music", "koncert", "pop", "rock", "jazz", "hiphop", "metal", "elektronisk",
                                   "soul", "folk", "klassisk", "singer", "indie", "punk", "blues")):
        return "koncerten"
    if any(k in category for k in ("teater", "scene", "show", "forestilling", "musical", "opera")):
        return "forestillingen"
    return "arrangementet"


def _short_text(ev: dict, city: str) -> str:
    """A short factual text from the event's own data, for events whose source publishes no description. Written in
    the old Eventcph style: the fact first (who, where, when), then what the reader should check before going."""
    try:
        day = date.fromisoformat(ev["start_date"])
        when = f"{WEEKDAYS[day.weekday()]} {day.day}. {MONTHS[day.month - 1]} {day.year}"
    except (KeyError, TypeError, ValueError):
        when = ""
    where = ev.get("venue") or ""
    town = ev.get("city") or city
    place = where + (f" i {town}" if town and town.casefold() not in where.casefold() else "")
    category = (ev.get("category") or "").lower()
    music = any(k in category for k in ("musik", "koncert", "pop", "rock", "jazz", "hiphop", "metal", "elektronisk",
                                        "soul", "folk", "klassisk", "singer"))
    kind = "Koncerten" if music else "Forestillingen" if any(k in category for k in ("teater", "scene", "show")) \
        else "Arrangementet"
    title = ev["title"]
    if place and where.casefold() not in title.casefold():
        text = f"{title} er programsat på {place} {when}".rstrip() + "."
    else:
        text = f"{title} finder sted {when}".rstrip() + (f" i {town}" if town and not where else "") + "."
    if ev.get("time_known") and ev.get("time"):
        text += f" {kind} begynder kl. {ev['time'].replace(':', '.')} ifølge arrangøren."
    if ev.get("ticket_url"):
        text += " Billetter sælges via arrangørens billetside; tjek dørtider og billetstatus der, før du tager afsted."
    elif ev.get("official_url"):
        text += " Se arrangørens side for billetter, tider og ændringer, før du tager afsted."
    return text


def _event_links(ev: dict, city: str) -> str:
    """Useful next steps: tickets, the organiser's page, directions and more of the same on the site."""
    links = []
    if (ev.get("ticket_url") or "").startswith("https://"):
        links.append(ed.link("Køb billetter", ev["ticket_url"], external=True))
    if ev.get("official_url"):
        links.append(ed.link("Arrangørens side om eventet", ev["official_url"], external=True))
    elif ev.get("source_home"):
        links.append(ed.link(f"Programmet hos {ev.get('venue') or 'arrangøren'}", ev["source_home"], external=True))
    place = ", ".join(x for x in (ev.get("venue"), ev.get("address"), ev.get("city") or city) if x)
    if place:
        links.append(ed.link("Find vej (Google Maps)", "https://www.google.com/maps/search/?" + urlencode(
            {"api": "1", "query": place}), external=True))
    if ev.get("venue"):
        links.append(ed.link(f"Flere events på {ev['venue']}", "/events?" + urlencode({"q": ev["venue"]})))
    if ev.get("category"):
        links.append(ed.link(f"Flere events i {ev['category'].lower()}", "/events?" + urlencode(
            {"category": ev["category"]})))
    links.append(ed.link("Det sker i weekenden", "/events?when=weekend"))
    return ('<aside class="ed-panel ed-fact-box" data-component="event_links"><h2 class="ed-label">Links</h2>'
            '<ul class="ed-prose">' + "".join(f"<li>{x}</li>" for x in links) + "</ul></aside>")


def _band(inner: str, cls: str = "") -> str:
    return f'<section class="ed-section {cls}"><div class="ed-container">{inner}</div></section>' if inner else ""


def _with_images_first(events: list[dict]) -> list[dict]:
    return sorted(events, key=lambda ev: 0 if (ev.get("image") or {}).get("url") else 1)


def _pager(base: str, params: dict, page: int, pages: int) -> str:
    if pages <= 1:
        return ""

    def link(n: int) -> str:
        return f"{base}?{urlencode({**{k: v for k, v in params.items() if v}, 'page': n})}"
    prev_html = ed.button("Forrige", link(page - 1), "outline") if page > 1 else ""
    next_html = ed.button("Næste", link(page + 1), "outline") if page < pages else ""
    return (f'<nav class="ed-pager" aria-label="Sider">{prev_html}<span class="ed-label">Side {page} af {pages}'
            f"</span>{next_html}</nav>")


# -- page shell --------------------------------------------------------------------------------------------------------

def wordmark_brand(ctx) -> dict:
    """The masthead shows the site's own name unless the brand sets a logo or its own logo text."""
    from ..design_system import BASE_BRAND
    brand = dict(ctx.brand)
    if not brand.get("logo_url") and brand.get("logo_text") in (None, "", BASE_BRAND["logo_text"]):
        brand["logo_text"] = ctx.site.name or ctx.site.domain
    return brand


def chrome(ctx, nav: list[tuple[str, str]], active: str, year: int) -> tuple[str, str]:
    """Masthead and footer of every editorial page."""
    from ..site_management import identity, legal
    brand = wordmark_brand(ctx)
    header = ed.masthead(brand, nav, active, search="/events" if ctx.features["search"] else "", tone="ink")
    try:
        info = [(doc["title"], doc["path"]) for doc in legal.available(
            getattr(ctx, "legal", None) or {}, site=ctx.site, settings=ctx.settings,
            ads=getattr(ctx, "ads", None) or {})]
        info += identity.footer_links(ctx.brand)
        social = identity.social_links(ctx.brand)
    except Exception:  # malformed configuration: no information links rather than a broken page
        info, social = [], []
    tagline = ctx.settings.get("tagline") or f"Koncerter, kultur og oplevelser i {_city(ctx)} og omegn."
    footer = ed.footer(brand, ctx.site.name or ctx.site.domain, nav, year=year, tagline=tagline, secondary=info,
                       social=social, contact_email=ctx.settings.get("contact_email") or "")
    return header, footer


# -- front page --------------------------------------------------------------------------------------------------------

def home(eng, conn, ctx, today: date, preview: bool):
    site, f, s = ctx.site, ctx.features, ctx.settings
    days, city = int(s["listing_days"]), _city(ctx)
    upcoming, total = data.list_events(conn, site.site_id, today, listing_days=days, limit=60)
    soon = [ev for ev in upcoming if (ev.get("start") or "")[:10] <= (today + timedelta(days=1)).isoformat()][:3]
    arts = data.articles(conn, _site_dict(site), today, preview=preview, limit=5) if f["editorial_articles"] else []
    lead_article = next((a for a in arts if (a.get("image") or {}).get("url")), None)
    feature = next((ev for ev in upcoming if (ev.get("image") or {}).get("url")), None)
    tagline = s.get("tagline") or f"Koncerter, kultur, sport og oplevelser i {city} og omegn."
    sections = []

    # 1. cover hero with tonight's agenda beside it
    agenda = ""
    if f["event_calendar"] and (soon or upcoming):
        agenda = ed.collection("I aften og i morgen" if soon else "Det næste", soon or upcoming[:3], layout="rows",
                               city=city, more_link=("Alt i dag", "/events?when=today") if soon else
                               ("Alle events", "/events"), anchor="ed-now")
    if lead_article:
        sections.append(ed.hero("cover", kicker=ed.article_label(lead_article), title=lead_article["headline"],
                                lede=lead_article.get("introduction") or "", image=lead_article["image"],
                                cta=("Læs guiden", lead_article["url"]), aside_html=agenda, size="xl"))
    elif feature:
        sections.append(ed.hero("cover", kicker=" · ".join(x for x in ("Udvalgt", feature.get("category")) if x),
                                title=feature["title"], lede=ed._clip(feature.get("description") or tagline, 220),
                                image=feature["image"], cta=("Se eventet", feature["url"]), aside_html=agenda,
                                size="xl"))
    else:
        sections.append(ed.hero("stage", kicker=site.name or site.domain, title=f"Det sker i {city}", lede=tagline,
                                aside_html=agenda, tone="ink", size="xl",
                                cta=("Se alle events", "/events") if f["event_calendar"] else None))

    if f["event_calendar"]:
        # 2. accent band with the listing's periods
        sections.append('<div class="ed-section--strip ed-on-accent"><div class="ed-container">'
                        + ed.quick_links([("I aften", "/events?when=today"), ("Denne weekend", "/events?when=weekend"),
                                          ("Næste 7 dage", "/events?when=week")], label="Find noget at lave")
                        + "</div></div>")
        # 3. the week's picks
        week, _ = data.list_events(conn, site.site_id, today, listing_days=days, when="week", limit=30)
        picks = _with_images_first(week)[:6] or _with_images_first(upcoming)[:6]
        sections.append(_band(ed.collection("Ugens udvalgte", picks, kicker="Denne uge", layout="spotlight",
                                            city=city, more_link=("Hele ugen", "/events?when=week"), size="display"),
                              "ed-section--tight"))
        sections.append(_featured(conn, ctx, today, preview, {ev["id"] for ev in picks}))
        sections.append(_band(ads_mod.slot(eng.ads(ctx, preview), "home", "after_spotlight"), "ed-section--tight"))
        # 4. the largest category as a poster rail on an ink band
        cats = data.categories(conn, site.site_id, today, days)
        if cats:
            top = cats[0][0]
            in_top, _ = data.list_events(conn, site.site_id, today, listing_days=days, category=top, limit=8)
            if len(in_top) >= 3:
                sections.append(_band(ed.collection(f"{top} i de kommende uger", in_top, kicker="Mest i kalenderen",
                                                    layout="rail", card="poster", city=city, size="display",
                                                    more_link=(f"Alle: {top}", f"/events?{urlencode({'category': top})}")),
                                      "ed-inverse"))
    # 5. articles
    if arts:
        lead, rest = arts[0], arts[1:5]
        body = (f'<div class="ed-grid ed-split"><div class="ed-split-main">{ed.story_card(lead, "lead")}</div>'
                + (f'<div class="ed-split-aside">{ed.article_list(rest)}</div>' if rest else "") + "</div>")
        sections.append(_band(ed.section_head("Seneste artikler", kicker="Redaktionen", size="display",
                                              more_link=("Alle artikler", "/articles")) + body))
        sections.append(_band(ads_mod.slot(eng.ads(ctx, preview), "home", "after_articles"), "ed-section--tight"))
    if f["event_calendar"]:
        # 6. categories on the accent band
        if f["category_filters"] and cats:
            images = {}
            for ev in upcoming:
                if (ev.get("image") or {}).get("url") and ev.get("category") and ev["category"] not in images:
                    images[ev["category"]] = ev["image"]
            chips = ed.category_tiles(cats[4:16], layout="chips")
            sections.append(_band(ed.section_head("Find din næste oplevelse", kicker="Kategorier", size="display",
                                                  intro="Kategorierne kommer direkte fra kalenderens data.")
                                  + ed.featured_categories(cats[:4], images=images)
                                  + (f'<div class="ed-page-gap">{chips}</div>' if chips else ""), "ed-on-accent"))
        # 7. the weekend as day columns
        weekend, _ = data.list_events(conn, site.site_id, today, listing_days=days, when="weekend", limit=30)
        if weekend:
            sections.append(_band(ed.collection("Weekenden", weekend, kicker="Fredag til søndag", layout="days",
                                                city=city, today=today, size="display",
                                                more_link=("Hele weekenden", "/weekend" if f["weekend_guides"]
                                                           else "/events?when=weekend")), "ed-section--deep"))
        # 8. the next days as an agenda, then the way to everything else
        nearest = [ev for ev in upcoming if (ev.get("start") or "")[:10] <= (today + timedelta(days=3)).isoformat()]
        sections.append(_band(ads_mod.slot(eng.ads(ctx, preview), "home", "in_agenda"), "ed-section--tight"))
        after = ('<div class="ed-page-after ed-actions">' + ed.button(f"Se alle {total} events", "/events")
                 + (ed.search_field(size="inline", field_id="ed-home-q") if f["search"] else "") + "</div>")
        sections.append(_band(ed.collection("De næste dage", nearest[:24] or upcoming[:12], kicker="Kalender",
                                            layout="agenda", city=city, today=today, size="display",
                                            empty_text="Der er ingen kommende events i området lige nu.") + after))
    image = (lead_article or {}).get("image") or (feature or {}).get("image")
    description = (f"{total} kommende events i {city} og omegn: koncerter, kultur, sport og oplevelser samlet ét "
                   f"sted af {site.name or site.domain}.")
    return eng._frame(ctx, title=site.name or site.domain, description=description, path="/",
                      main="".join(sections), preview=preview, active="/", image=image["url"] if image else None,
                      structured=[seo.website_schema(eng.seo_site(ctx), search=f["search"])])


# -- listing -----------------------------------------------------------------------------------------------------------

def listing(eng, conn, ctx, params: dict, today: date, preview: bool, *, title: str, base: str, not_found):
    site, f, s = ctx.site, ctx.features, ctx.settings
    days, size, city = int(s["listing_days"]), int(s["page_size"]), _city(ctx)
    cats = data.categories(conn, site.site_id, today, days)
    category = params.get("category") if params.get("category") in dict(cats) and f["category_filters"] else ""
    when = params.get("when") if params.get("when") in data.WHEN else ("weekend" if base == "/weekend" else "all")
    sort = params.get("sort") if params.get("sort") in data.SORTS else "date"
    q = (params.get("q") or "")[:100].strip() if f["search"] else ""
    try:
        page_no = max(1, min(int(params.get("page", "1")), 1000))
    except ValueError:
        page_no = 1
    events, total = data.list_events(conn, site.site_id, today, listing_days=days, when=when, category=category,
                                      q=q, sort=sort, limit=size, offset=(page_no - 1) * size)
    pages = max(1, -(-total // size))
    if page_no > pages:
        raise not_found
    heading = category or (f"{title} i {city}" if base == "/events" else title)
    tools = ed.event_filters(categories=cats if f["category_filters"] else (), category=category, q=q, when=when,
                             sort=sort, action=base, search=f["search"], show_when=base == "/events",
                             collapsed=True, summary="Filtrér", periods=base == "/events")
    backdrop = next((ev["image"] for ev in events if (ev.get("image") or {}).get("url")), None)
    meta = (f'<p class="ed-meta"><span>{total} {"event" if total == 1 else "events"}</span>'
            f"<span>inden for {site.radius_km:g} km af {E(city)}</span>"
            + (f"<span>søgning: “{E(q)}”</span>" if q else "") + "</p>")
    parts = [ed.page_head(heading, kicker=site.name or site.domain, meta_html=meta, tools_html=tools, tone="ink",
                          image=backdrop)]
    plain = page_no == 1 and not (q or category) and when == "all"
    if plain:
        picks = [ev for ev in events if (ev.get("image") or {}).get("url")][:4]
        if len(picks) >= 2:
            parts.append(_band(ed.collection("Udvalgt lige nu", picks, kicker="Redaktionen anbefaler", layout="rail",
                                             card="poster", city=city, size="display"), "ed-inverse ed-section--tight"))
            parts.append(_band(ads_mod.slot(eng.ads(ctx, preview), "listing", "after_picks"), "ed-section--tight"))
    shown_from, shown_to = (page_no - 1) * size + 1, min(total, page_no * size)
    intro = f"Viser {shown_from}–{shown_to} af {total} events." if total > size else ""
    paging = _pager(base, {"q": q, "category": category, "when": when if base == "/events" and when != "all" else "",
                           "sort": sort if sort != "date" else ""}, page_no, pages)
    ad = ads_mod.slot(eng.ads(ctx, preview), "listing", "in_agenda") if events else ""
    if ad:
        parts.append(_band(ad, "ed-section--tight"))
    parts.append(_band(ed.collection("Alle events" if plain else "Resultater", events, kicker="Efter dato",
                                     intro_text=intro, layout="agenda", city=city, today=today, size="display",
                                     empty_text="Ingen events matcher dine valg. Prøv en anden kategori eller periode.")
                       + paging, "ed-section--tight"))
    canonical = base + (f"?{urlencode({'category': category})}" if category else "")
    page = eng._frame(ctx, title=f"{heading}" + (f" – side {page_no}" if page_no > 1 else ""),
                      description=f"{total} events inden for {site.radius_km:g} km af {city}. Find tid, sted og "
                                  "officielle links.", path=canonical, main="".join(parts), preview=preview,
                      active=base,
                      structured=[seo.breadcrumb_schema(eng.seo_site(ctx), [("Forside", "/"), (title, base)])])
    if q:  # search result pages are not indexed
        page.body = page.body.replace("<title>", '<meta name="robots" content="noindex, follow"><title>', 1)
    return page


# -- event -------------------------------------------------------------------------------------------------------------

def event(eng, conn, ctx, event_id: str, slug: str | None, today: date, preview: bool, *, not_found, page_cls):
    site = ctx.site
    ev = data.event_detail(conn, site.site_id, event_id, today)
    if ev is None:
        raise not_found
    if slug != ev["slug"]:
        return page_cls(301, "", headers=[("Location", ev["url"])], max_age=3600)
    city = _city(ctx)
    if not ctx.features["ticket_links"]:
        ev = {**ev, "ticket_url": None}
    crumbs = [("Forside", "/"), ("Events", "/events")]
    if ev.get("category"):
        crumbs.append((ev["category"], f"/events?{urlencode({'category': ev['category']})}"))
    crumbs.append((ev["title"], ""))
    hero = ed.event_hero(ev, layout="stage", city=city, crumbs=crumbs, official=True, link=False, kicker="")
    paragraphs = [p.strip() for p in (ev.get("description") or "").split("\n") if p.strip()]
    written = conn.execute("SELECT text, generation FROM event_texts WHERE event_id = ?", (ev["id"],)).fetchone()
    if paragraphs and len(paragraphs[0]) <= 220:  # the hero already shows a first paragraph this short in full
        paragraphs = paragraphs[1:]
    organiser = ""
    if written and written[1] == "rules":
        # The organiser's own description from the official page: the facts first (house style), then their words.
        paragraphs, organiser = [_short_text(ev, city)], written[0]
    elif written:  # the Event Enrichment agent's text (AI, from the event's own data) leads the page
        paragraphs = [written[0]] + paragraphs
    elif not (ev.get("description") or "").strip():
        paragraphs = [_short_text(ev, city)]
    status = (ed.empty_state("Arrangementet er aflyst", "Arrangøren har aflyst. Tjek arrangørens side for "
                             "refusion og nye datoer.") if ev.get("cancelled") else "")
    body = status + (ed.intro(paragraphs[0], dropcap=True) if paragraphs else "")
    if len(paragraphs) > 1:
        body += '<div class="ed-prose">' + "".join(f"<p>{E(p)}</p>" for p in paragraphs[1:]) + "</div>"
    if organiser:
        parts = re.split(r"(?<=[.!])\s+", organiser)
        chunks = [" ".join(parts[i:i + 3]) for i in range(0, len(parts), 3)]
        who = ev.get("venue") or "Arrangøren"
        body += (f'<div class="ed-prose"><h2>Om {E(_kind_noun(ev))}</h2><p class="ed-caption">Sådan beskriver '
                 f'{E(who)} det på sin egen side:</p>' + "".join(f"<p>{E(c)}</p>" for c in chunks) + "</div>")
    extra = (ev.get("images") or [])[1:2]
    body += "".join(ed.figure(img, size="wide") for img in extra)
    body += _event_links(ev, city)
    practical = ed.event_practical(ev, city=city, note="Kilde: arrangørens officielle side. Tjek altid detaljerne "
                                                       "der, før du tager afsted.")
    aside_ad = ads_mod.slot(eng.ads(ctx, preview), "event", "aside")
    # With an ad in the column the practical box is not sticky: it would otherwise slide over the ad.
    aside = f'<div class="ed-stack">{practical}{aside_ad}</div>' if aside_ad else f'<div class="ed-sticky">{practical}</div>'
    main = hero + _band(f'<div class="ed-grid ed-split ed-split--aside-first"><div class="ed-split-aside">{aside}'
                        f'</div><div class="ed-split-main ed-stack">{body}'
                        + ads_mod.slot(eng.ads(ctx, preview), "event", "after_body") + "</div></div>")
    related = data.related(conn, site.site_id, ev, today, limit=8)
    before_related = ads_mod.slot(eng.ads(ctx, preview), "event", "before_related")
    if before_related:
        main += _band(before_related, "ed-section--tight")
    if related:
        main += _band(ed.collection(f"Mere i {ev['category']}" if ev.get("category") else "Relaterede events",
                                    related, kicker="Det kunne også være noget", layout="rail", card="poster",
                                    city=city, size="display"), "ed-inverse")
    articles = (data.articles_for_event(conn, _site_dict(site), ev["id"], today, preview)
                if ctx.features["editorial_articles"] else [])
    if articles:
        main += _band(ed.related_articles(articles))
    summary = c.date_long(ev["start"]) + (f" kl. {ev['time']}" if ev.get("time_known") else "") + \
        (f" · {ev['venue']}" if ev.get("venue") else "")
    img = ev.get("image")
    seo_crumbs = [("Forside", "/"), ("Events", "/events"), (ev["title"], ev["url"])]
    return eng._frame(ctx, title=ev["title"], description=f"{summary}. {ev.get('description') or _short_text(ev, city)}"
                      .strip(),
                      path=ev["url"], main=main, preview=preview, image=img["url"] if img else None, active="/events",
                      structured=[seo.event_schema(ev, eng.seo_site(ctx)),
                                  seo.breadcrumb_schema(eng.seo_site(ctx), seo_crumbs)])


# -- articles ----------------------------------------------------------------------------------------------------------

def articles(eng, conn, ctx, today: date, preview: bool):
    arts = data.articles(conn, _site_dict(ctx.site), today, preview=preview)
    head = ed.page_head("Guides og artikler", kicker=ctx.site.name or ctx.site.domain, tone="ink",
                        meta_html=f'<p class="ed-meta"><span>Redaktionelt indhold om events i {E(_city(ctx))}</span></p>')
    if arts:
        body = ed.story_card(arts[0], "lead", eager=True)
        if len(arts) > 1:
            body += ads_mod.slot(eng.ads(ctx, preview), "listing", "after_picks")
            body += ('<div class="ed-page-gap ed-grid ed-cards">' + "".join(ed.story_card(a) for a in arts[1:])
                     + "</div>")
    else:
        body = ed.empty_state("Der er ingen godkendte artikler endnu", "Redaktionen arbejder på det.",
                              action=("Se kommende events", "/events"))
    return eng._frame(ctx, title="Guides og artikler", description=f"Guides og artikler om events i {_city(ctx)}.",
                      path="/articles", main=head + _band(body), preview=preview, active="/articles")


def article(eng, conn, ctx, content_id: str, slug: str | None, today: date, preview: bool, *, not_found, page_cls):
    site = ctx.site
    art = data.article(conn, _site_dict(site), content_id, today, preview=preview)
    if art is None:
        moved = data.retired_article_target(conn, site.site_id, content_id, today)
        if moved:
            return page_cls(301, "", headers=[("Location", moved)], max_age=3600)
        raise not_found
    if slug != art["slug"]:
        return page_cls(301, "", headers=[("Location", art["url"])], max_age=3600)
    images = art.get("images") or ([art["image"]] if art.get("image") else [])
    cover, rest = (images[0], images[1:]) if images else (None, [])
    related = data.events_by_ids(conn, site.site_id, art["event_ids"], today)
    crumbs = [("Forside", "/"), ("Artikler", "/articles"), (art["headline"], "")]
    hero = ed.article_hero({**art, "image": cover}, crumbs=crumbs, layout="cover")
    blocks = []
    if art.get("archived"):
        blocks.append('<p class="ed-notice" role="note">Arkiv: Artiklen er overført fra det tidligere website og '
                      "opdateres ikke længere. Tjek arrangørens aktuelle information.</p>")
    ad_state = eng.ads(ctx, preview)
    if art.get("sections"):
        from ..site_management.legal import body_html
        written = 0
        for sec in art["sections"]:
            if sec.get("quote"):
                blocks.append(ed.pull_quote(sec["quote"], sec.get("cite", "")))
                continue
            heading = f'<h2>{E(sec.get("heading"))}</h2>' if sec.get("heading") else ""
            blocks.append(f'<div class="ed-prose">{heading}{body_html(sec.get("text") or "")}</div>')
            written += 1
            if written == 1 and (art.get("fact_box") or {}).get("rows"):
                box = art["fact_box"]
                blocks.append(ed.fact_box(box.get("title") or "Fakta", [
                    (r["label"], E(r["value"]) + (f'<br><span class="ed-caption">{E(r["event"])}</span>'
                                                  if r.get("event") else "")) for r in box["rows"][:8]]))
            if written == 2 and rest:
                blocks.append(ed.figure(rest[0], size="wide"))
            if ad_state and written % 2 == 0 and written < len(art["sections"]):
                blocks.append(ads_mod.slot(ad_state, "article", "in_body", index=written))
    else:
        blocks.append('<div class="ed-prose">' + "".join(
            f"<h2>{E(b[3:])}</h2>" if b.startswith("## ") else f"<p>{E(b)}</p>"
            for b in (art.get("body") or "").split("\n") if b.strip()) + "</div>")
    if len(rest) > 1:
        blocks.append(ads_mod.slot(ad_state, "article", "before_gallery"))
        blocks.append(ed.gallery(rest[1:5], layout="mosaic"))
    sources = data.article_sources(conn, art["source_refs"])
    if sources:
        blocks.append('<aside class="ed-panel ed-fact-box"><h2 class="ed-label">Kilder</h2><ul class="ed-prose">'
                      + "".join(f"<li>{ed.link(x['title'], x['url'], external=True)}"
                                + (f" · {E(x['publisher'])}" if x.get("publisher") else "") + "</li>"
                                for x in sources) + "</ul></aside>")
    if len(rest) <= 1:  # no gallery: the end-of-article slot sits after the text, where readers decide what next
        blocks.append(ads_mod.slot(ad_state, "article", "before_gallery"))
    main = hero + _band(f'<div class="ed-stack">{"".join(blocks)}</div>')
    city = _city(ctx)
    if related:
        main += _band(ed.collection("Events i artiklen", related, kicker="Se også", layout="rail", card="poster",
                                    city=city, size="display"), "ed-inverse")
    others = [a for a in data.articles(conn, _site_dict(site), today, preview=preview, limit=4) if a["id"] != art["id"]]
    if others:
        main += _band(ed.related_articles(others, title="Læs også"))
    seo_crumbs = [("Forside", "/"), ("Artikler", "/articles"), (art["headline"], art["url"])]
    return eng._frame(ctx, title=art["headline"], description=art["description"], path=art["url"], main=main,
                      preview=preview, og_type="article", image=cover["url"] if cover else None, active="/articles",
                      structured=[seo.article_schema({**art, "image": cover}, eng.seo_site(ctx)),
                                  seo.breadcrumb_schema(eng.seo_site(ctx), seo_crumbs)])


# -- information pages and errors --------------------------------------------------------------------------------------

def info_page(eng, ctx, doc: dict, preview: bool, *, extra_html: str = ""):
    from ..site_management import legal
    crumbs = [("Forside", "/"), (doc["title"], doc["path"])]
    first = next((s["text"] for s in doc["sections"] if s["text"].strip()), "")
    version = f'<p class="ed-caption">Version {E(doc["version"])}</p>' if doc.get("version") else ""
    main = (ed.page_head(doc["title"], kicker=ctx.site.name or ctx.site.domain)
            + _band(f'<div class="ed-prose" data-component="info_page" data-page="{E(doc["page"])}">'
                    f"{legal.document_html(doc)}{extra_html}</div>{version}"))
    return eng._frame(ctx, title=doc["title"], description=f'{doc["title"]}: {" ".join(first.split())}',
                      path=doc["path"], main=main, preview=preview,
                      structured=[seo.breadcrumb_schema(eng.seo_site(ctx), crumbs)])


CONTACT_STATUS = {
    "sendt": ("ok", "Tak for din besked. Vi har modtaget den og svarer så hurtigt, vi kan."),
    "fejl": ("bad", "Beskeden blev ikke sendt. Udfyld navn, en gyldig e-mailadresse og en besked, og prøv igen."),
    "for-mange": ("bad", "Beskeden blev ikke sendt, fordi der er sendt mange beskeder på kort tid. Prøv igen senere "
                         "eller skriv en e-mail."),
}


def contact_form(ctx, status: str = "") -> str:
    """The contact form below the contact page's text. Plain HTML (no script); the hidden "website" field is a
    trap for automated senders. Messages go to the Control Center inbox only."""
    note = ""
    if status in CONTACT_STATUS:
        tone, text = CONTACT_STATUS[status]
        note = f'<p class="ed-notice ed-notice--{tone}" role="status">{E(text)}</p>'
    head = '<section id="kontaktformular" class="ed-contact" data-component="contact_form"><h2>Skriv til os</h2>'
    if status == "sendt":
        return head + note + "</section>"
    return (
        head + note
        + '<form class="ed-form" method="post" action="/kontakt">'
        '<p class="ed-field"><label for="cf-name">Navn</label><input id="cf-name" name="name" required '
        'maxlength="120" autocomplete="name"></p>'
        '<p class="ed-field"><label for="cf-email">E-mail</label><input id="cf-email" name="email" type="email" '
        'required maxlength="200" autocomplete="email"></p>'
        '<p class="ed-field"><label for="cf-subject">Emne <span class="ed-caption">(valgfrit)</span></label>'
        '<input id="cf-subject" name="subject" maxlength="200"></p>'
        '<p class="ed-field"><label for="cf-message">Besked</label><textarea id="cf-message" name="message" rows="7" '
        'required maxlength="5000"></textarea></p>'
        '<p class="ed-hp" aria-hidden="true"><label for="cf-website">Lad dette felt være tomt</label>'
        '<input id="cf-website" name="website" tabindex="-1" autocomplete="off"></p>'
        '<p class="ed-caption">Vi bruger dine oplysninger til at svare dig. Læs mere i '
        '<a href="/privatlivspolitik">privatlivspolitikken</a>.</p>'
        '<p><button class="ed-button" type="submit">Send besked</button></p></form></section>')


def not_found_main() -> str:
    return (ed.page_head("Siden findes ikke", kicker="404")
            + _band(ed.empty_state("Den side, du leder efter, findes ikke eller er ikke længere tilgængelig.",
                                   action=("Se kommende events", "/events"))))
