"""Shared website components (Visual Experience, Phase 8.2). Identical for every site; brands supply tokens
(theme.css) and layout choices (body classes). Every value is escaped here. The standard event card keeps the
design-version markers of Phase 8.0 (``data-version``); variants add ``data-variant``."""
from __future__ import annotations

import hashlib
from datetime import date
from html import escape
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlencode

from .. import design_system as ds
from ..media.public import SIZES

WEEKDAYS = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
MONTHS = ("januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september", "oktober", "november",
          "december")
CARD_VARIANTS = ("standard", "featured", "compact", "editorial")


def e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


def date_short(value: str | None) -> str:
    d = _day(value)
    return f"{WEEKDAYS[d.weekday()][:3]}. {d.day}. {MONTHS[d.month - 1][:3]}." if d else ""


def date_long(value: str | None) -> str:
    d = _day(value)
    return f"{WEEKDAYS[d.weekday()].capitalize()} {d.day}. {MONTHS[d.month - 1]} {d.year}" if d else ""


def when(event: Mapping[str, Any], *, long: bool = False) -> str:
    text = date_long(event["start"]) if long else date_short(event["start"])
    if event["time_known"]:
        text += f" kl. {event['time']}"
    return text


def _variant(text: str, count: int = 6) -> int:
    return int(hashlib.sha256((text or "-").encode("utf-8")).hexdigest()[:4], 16) % count + 1


# -- images ----------------------------------------------------------------------------------------------------------

def picture(img: Mapping[str, Any], *, sizes: str = "card", eager: bool = False, use_hero: bool = False) -> str:
    """Responsive image: WebP and JPEG sources, intrinsic size against layout shift, lazy by default."""
    dims = f' width="{int(img["width"])}" height="{int(img["height"])}"' if img.get("width") else ""
    loading = 'loading="eager" fetchpriority="high"' if eager else 'loading="lazy"'
    src = img.get("hero_url") if use_hero else img["url"]
    sources = ""
    if img.get("srcset_webp"):
        sources += f'<source type="image/webp" srcset="{e(img["srcset_webp"])}" sizes="{e(SIZES[sizes])}">'
    if img.get("srcset"):
        sources += f'<source type="image/jpeg" srcset="{e(img["srcset"])}" sizes="{e(SIZES[sizes])}">'
    referrer = "" if img.get("local") else ' referrerpolicy="no-referrer"'
    return (f'<picture>{sources}<img src="{e(src)}" alt="{e(img.get("alt") or "")}"{dims} {loading} '
            f'decoding="async"{referrer}></picture>')


def credit(img: Mapping[str, Any]) -> str:
    return f'<span class="credit">{e(img["attribution"])}</span>' if img.get("attribution") else ""


def media(event: Mapping[str, Any], *, large: bool = False, sizes: str = "card", eager: bool = False) -> str:
    """Approved image, or a designed fallback in the brand's colours (date and category)."""
    cls = "media large" if large else "media"
    if event.get("image"):
        img = event["image"]
        return f'<div class="{cls}">{picture(img, sizes=sizes, eager=eager, use_hero=large)}{credit(img)}</div>'
    return fallback(event, cls)


def fallback(event: Mapping[str, Any], cls: str = "media") -> str:
    d = _day(event.get("start"))
    day = f'<span class="fb-day">{d.day}</span><span class="fb-month">{MONTHS[d.month - 1][:3]}</span>' if d else ""
    return (f'<div class="{cls} fallback fb-{_variant(event.get("category") or event.get("title"))}" aria-hidden="true">'
            f'<span class="fb-art"></span><span class="fb-date">{day}</span>'
            f'<span class="fb-cat">{e(event.get("category") or "Event")}</span></div>')


def badges(event: Mapping[str, Any]) -> str:
    out = ""
    if event.get("cancelled"):
        out += '<span class="badge danger">Aflyst</span>'
    if event.get("demo"):
        out += '<span class="badge demo" title="Fiktive testdata i demo-databasen">Demo-data</span>'
    return out


def distance(event: Mapping[str, Any], city: str) -> str:
    km = event.get("distance_km")
    if km is None:
        return ""
    where = f" fra {e(city)}" if city else " fra centrum"
    return f'<span class="geo">{"under 1" if km < 1 else f"{km:.0f}"} km{where}</span>'


def _time(event: Mapping[str, Any]) -> str:
    stamp = event["start"][:16] if event["time_known"] else event["start_date"]
    return f'<time datetime="{e(stamp)}">{e(when(event))}</time>'


def _meta(event: Mapping[str, Any]) -> str:
    return f'<p class="meta">{_time(event)}' + (f" · {e(event['venue'])}" if event["venue"] else "") + "</p>"


# -- event cards -----------------------------------------------------------------------------------------------------

def event_card(event: Mapping[str, Any], design_version: str, city: str, variant: str = "standard") -> str:
    """One card component with four approved variants; the brand decides corners, borders and colours."""
    link = e(event["url"])
    version = ds.DESIGN_VERSIONS[design_version]["components"]["event_card"]
    if variant == "featured":
        return (f'<article class="card event-card featured" data-component="event_card" data-variant="featured" '
                f'data-version="{e(version)}">'
                f'<a class="card-link" href="{link}">{media(event, large=True, sizes="wide")}<div class="card-overlay">'
                f'<p class="kicker">{e(event["category"] or "Event")}</p><h3>{e(event["title"])}</h3>{_meta(event)}'
                f'{badges(event)}</div></a></article>')
    if variant == "compact":
        d = _day(event.get("start"))
        block = (f'<span class="date-block"><span>{d.day}</span><small>{MONTHS[d.month - 1][:3]}</small></span>'
                 if d else "")
        return (f'<article class="card event-card compact" data-component="event_card" data-variant="compact" '
                f'data-version="{e(version)}">'
                f'<a class="card-link" href="{link}">{block}<div class="card-body"><h3>{e(event["title"])}</h3>'
                f'{_meta(event)}</div>{badges(event)}</a></article>')
    if variant == "editorial":
        text = (event.get("description") or "").strip()
        teaser = f'<p class="standfirst">{e(text[:140] + ("…" if len(text) > 140 else ""))}</p>' if text else ""
        return (f'<article class="card event-card editorial" data-component="event_card" data-variant="editorial" '
                f'data-version="{e(version)}">'
                f'<a class="card-link" href="{link}">{media(event)}<div class="card-body">'
                f'<p class="kicker">{e(event["category"] or "Event")}</p><h3>{e(event["title"])}</h3>{teaser}'
                f'{_meta(event)}</div></a></article>')
    if version == "1.1":
        body = (f'<span class="chip">{e(event["category"] or "Event")}</span><h3>{e(event["title"])}</h3>'
                f'<p class="venue">{e(event["venue"])}</p><p class="meta">{_time(event)}</p>')
    else:
        kicker = f'<p class="kicker">{e(event["category"])}</p>' if event["category"] else ""
        body = f'{kicker}<h3>{e(event["title"])}</h3>{_meta(event)}'
    return (f'<article class="card event-card" data-component="event_card" data-variant="standard" '
            f'data-version="{e(version)}"><a class="card-link" href="{link}">{media(event)}'
            f'<div class="card-body">{body}<p class="card-foot">{distance(event, city)}{badges(event)}</p></div></a>'
            "</article>")


def event_grid(events: Sequence[Mapping[str, Any]], design_version: str, city: str, *, cls: str = "",
               variant: str = "standard") -> str:
    return (f'<div class="grid {e(cls)}" data-component="event_grid">'
            + "".join(event_card(ev, design_version, city, variant) for ev in events) + "</div>")


def mosaic(events: Sequence[Mapping[str, Any]], design_version: str, city: str) -> str:
    """One featured card beside up to four standard cards."""
    if not events:
        return ""
    rest = "".join(event_card(ev, design_version, city) for ev in events[1:5])
    single = " single" if len(events) == 1 else ""
    return (f'<div class="mosaic{single}" data-component="mosaic">{event_card(events[0], design_version, city, "featured")}'
            + (f'<div class="mosaic-rest">{rest}</div>' if rest else "") + "</div>")


def rail(events: Sequence[Mapping[str, Any]], design_version: str, city: str, label: str) -> str:
    """Horizontal scroll-snapping row without JavaScript; the page itself never scrolls sideways."""
    cards = "".join(f"<li>{event_card(ev, design_version, city)}</li>" for ev in events)
    return f'<div class="rail" role="region" aria-label="{e(label)}" tabindex="0"><ul>{cards}</ul></div>'


def compact_list(events: Sequence[Mapping[str, Any]], design_version: str, city: str) -> str:
    return ('<div class="compact-list" data-component="compact_list">'
            + "".join(event_card(ev, design_version, city, "compact") for ev in events) + "</div>")


# -- articles --------------------------------------------------------------------------------------------------------

def article_card(article: Mapping[str, Any], *, lead: bool = False) -> str:
    img = article.get("image")
    visual = (f'<div class="media{" large" if lead else ""}">{picture(img, sizes="wide" if lead else "card")}</div>'
              if img else f'<div class="media fallback fb-{_variant(article["headline"])}" aria-hidden="true">'
                          f'<span class="fb-art"></span><span class="fb-cat">Guide</span></div>')
    return (f'<article class="card article-card{" lead" if lead else ""}" data-component="article_card">'
            f'<a class="card-link" href="{e(article["url"])}">{visual}<div class="card-body"><p class="kicker">'
            f'Redaktionelt</p><h3>{e(article["headline"])}</h3><p class="standfirst">{e(article["introduction"])}</p>'
            "</div></a></article>")


def editorial_block(articles: Sequence[Mapping[str, Any]]) -> str:
    if not articles:
        return ""
    rest = "".join(article_card(a) for a in articles[1:4])
    return (f'<div class="editorial-block">{article_card(articles[0], lead=True)}'
            + (f'<div class="editorial-rest">{rest}</div>' if rest else "") + "</div>")


def figure(img: Mapping[str, Any], *, wide: bool = False) -> str:
    caption = " · ".join(x for x in (e(img.get("caption")), e(img.get("attribution"))) if x)
    return (f'<figure class="figure{" wide" if wide else ""}" data-component="figure">'
            f'{picture(img, sizes="wide" if wide else "card")}'
            + (f"<figcaption>{caption}</figcaption>" if caption else "") + "</figure>")


def pull_quote(text: str, cite: str = "") -> str:
    return (f'<blockquote class="pull-quote" data-component="pull_quote"><p>{e(text)}</p>'
            + (f"<cite>{e(cite)}</cite>" if cite else "") + "</blockquote>")


def fact_box(title: str, rows: Sequence[tuple[str, str]]) -> str:
    items = "".join(f"<div><dt>{e(k)}</dt><dd>{v}</dd></div>" for k, v in rows)
    return f'<aside class="fact-box" data-component="fact_box"><h2>{e(title)}</h2><dl>{items}</dl></aside>'


def category_chips(items: Iterable[tuple[str, int]], *, active: str = "") -> str:
    links = "".join(
        f'<a class="chip{" active" if name == active else ""}" href="/events?{e(urlencode({"category": name}))}">'
        f'{e(name)} <span>{count}</span></a>' for name, count in items)
    return f'<nav class="chips" aria-label="Kategorier" data-component="filters">{links}</nav>' if links else ""


def category_tiles(items: Iterable[tuple[str, int]], images: Mapping[str, Mapping[str, Any]]) -> str:
    tiles = []
    for name, count in items:
        img = images.get(name)
        visual = f'<span class="tile-img">{picture(img, sizes="card")}</span>' if img else '<span class="fb-art"></span>'
        tiles.append(f'<a class="cat-tile fb-{_variant(name)}{" has-img" if img else ""}" '
                     f'href="/events?{e(urlencode({"category": name}))}">{visual}<span class="tile-text">'
                     f'<span>{e(name)}</span><small>{count} events</small></span></a>')
    return f'<div class="cat-grid" data-component="category_tiles">{"".join(tiles)}</div>'


# -- page frame ------------------------------------------------------------------------------------------------------

def logo(brand: Mapping[str, Any], *, size: int = 36) -> str:
    if brand.get("logo_url"):
        return f'<img class="logo-img" src="{e(brand["logo_url"])}" alt="{e(brand["logo_text"])}" height="{size}">'
    return (f'<span class="logo-mark" aria-hidden="true">{logo_svg(brand, inline=True)}</span>'
            f'<span class="logo-text">{e(brand["logo_text"])}</span>')


def logo_svg(brand: Mapping[str, Any], *, inline: bool = False) -> str:
    """Generated brand mark: the first letter on the brand's primary colour with a secondary accent."""
    c = brand["colors"]
    letter = e((brand.get("logo_text") or "E").strip()[:1].upper())
    head = '<svg viewBox="0 0 64 64" aria-hidden="true"' + ("" if inline else ' xmlns="http://www.w3.org/2000/svg"')
    return (f'{head}><rect width="64" height="64" rx="16" fill="{e(c["primary"])}"/>'
            f'<circle cx="50" cy="14" r="8" fill="{e(c["secondary"])}"/>'
            f'<text x="32" y="45" text-anchor="middle" font-family="system-ui, Segoe UI, Arial, sans-serif" '
            f'font-size="36" font-weight="800" fill="{e(ds.on_color(c["primary"], c["text"]))}">{letter}</text></svg>')


def header(ctx, nav: Sequence[tuple[str, str]], active: str, *, search: bool) -> str:
    links = "".join(f'<li><a href="{e(href)}"{" aria-current=page" if href == active else ""}>{e(text)}</a></li>'
                    for text, href in nav)
    form = ('<form class="header-search" action="/events" method="get" role="search">'
            '<label class="sr-only" for="hq">Søg</label><input id="hq" type="search" name="q" '
            'placeholder="Søg events" maxlength="100"><button type="submit">Søg</button></form>') if search else ""
    mobile = ('<form class="mobile-search" action="/events" method="get"><label class="sr-only" for="mq">Søg</label>'
              '<input id="mq" type="search" name="q" placeholder="Søg events" maxlength="100">'
              '<button type="submit">Søg</button></form>') if search else ""
    return (f'<header class="site-header" data-component="header"><div class="wrap header-row">'
            f'<a class="logo" href="/" aria-label="{e(ctx.site.name or ctx.site.domain)} – forside">{logo(ctx.brand)}</a>'
            f'<nav class="nav-desktop" aria-label="Hovedmenu" data-component="navigation"><ul>{links}</ul></nav>'
            f'{form}<details class="nav-mobile"><summary>Menu</summary><div class="nav-panel"><ul>{links}</ul>'
            f'{mobile}</div></details></div></header>')


def footer(ctx, nav: Sequence[tuple[str, str]], year: int) -> str:
    """Shared footer. Site Management M1 adds, only when configured: footer text, phone, postal address and social
    profiles from Brand & Identity, and an Information column with the site's active legal and information pages
    and its standard links. Without them the output is unchanged."""
    from ..site_management import identity, legal
    links = "".join(f'<li><a href="{e(href)}">{e(text)}</a></li>' for text, href in nav)
    contact = ctx.settings.get("contact_email") or ""
    contact_html = f'<p><a href="mailto:{e(contact)}">{e(contact)}</a></p>' if contact else ""
    tagline = ctx.settings.get("tagline") or f"Events i {ctx.site.city or ctx.site.name} og omegn."
    ident = identity.of(ctx.brand)
    details = ident.get("contact") or {}
    extra = "".join(f"<p>{'<br>'.join(e(line) for line in block.splitlines())}</p>"
                    for block in (ident.get("footer_text") or "").split("\n\n") if block.strip())
    extra += "".join(f"<p>{e(value)}</p>" for value in (details.get("phone"), details.get("address")) if value)
    social = identity.social_links(ctx.brand)
    if social:
        extra += ('<ul class="footer-social" aria-label="Sociale medier">' + "".join(
            f'<li><a href="{e(url)}" rel="me noopener">{e(name)}</a></li>' for name, url in social) + "</ul>")
    try:
        info = [(doc["title"], doc["path"]) for doc in legal.available(
            getattr(ctx, "legal", None) or {}, site=ctx.site, settings=ctx.settings,
            ads=getattr(ctx, "ads", None) or {})]
        info += identity.footer_links(ctx.brand)
    except Exception:  # malformed configuration: no information column rather than a broken page
        info = []
    info_html = ('<nav aria-label="Information"><h2>Information</h2><ul>' + "".join(
        f'<li><a href="{e(href)}">{e(text)}</a></li>' for text, href in info) + "</ul></nav>") if info else ""
    return (f'<footer class="site-footer" data-component="footer"><div class="wrap footer-grid'
            f'{" footer-info" if info_html else ""}">'
            f'<div><a class="logo" href="/">{logo(ctx.brand, size=28)}</a><p>{e(tagline)}</p>{extra}{contact_html}'
            f'</div><nav aria-label="Sidefod"><h2>Udforsk</h2><ul>{links}</ul></nav>{info_html}'
            '<div><h2>Om oplysningerne</h2><p>Events samles fra officielle kilder og kontrolleres, før de vises. '
            "Tidspunkter, adresser, billetlinks og billeder vises kun, når de er bekræftet. Tjek altid arrangørens "
            "side før du tager afsted.</p></div></div>"
            f'<div class="wrap footer-bottom"><span>© {year} {e(ctx.site.name or ctx.site.domain)}</span>'
            '<span>Del af Event Universe</span></div></footer>')


def breadcrumbs(items: Sequence[tuple[str, str]]) -> str:
    parts = []
    for i, (text, href) in enumerate(items):
        last = i == len(items) - 1
        parts.append(f'<li><span aria-current="page">{e(text)}</span></li>' if last or not href else
                     f'<li><a href="{e(href)}">{e(text)}</a></li>')
    return f'<nav class="crumbs" aria-label="Brødkrummer"><ol>{"".join(parts)}</ol></nav>'


def pagination(path: str, params: Mapping[str, str], page: int, pages: int) -> str:
    if pages <= 1:
        return ""

    def link(n: int) -> str:
        return f"{path}?{urlencode({**{k: v for k, v in params.items() if v}, 'page': n})}"
    prev_html = f'<a rel="prev" href="{e(link(page - 1))}">← Forrige</a>' if page > 1 else '<span></span>'
    next_html = f'<a rel="next" href="{e(link(page + 1))}">Næste →</a>' if page < pages else '<span></span>'
    return (f'<nav class="pager" aria-label="Sider">{prev_html}<span>Side {page} af {pages}</span>{next_html}'
            "</nav>")


def section(title: str, body: str, *, more: tuple[str, str] | None = None, cls: str = "", intro: str = "") -> str:
    link = f'<a class="more" href="{e(more[1])}">{e(more[0])} →</a>' if more else ""
    text = f'<p class="section-intro">{e(intro)}</p>' if intro else ""
    return (f'<section class="section {e(cls)}"><div class="wrap"><div class="section-head"><div><h2>{e(title)}</h2>'
            f'{text}</div>{link}</div>{body}</div></section>')


def empty(text: str) -> str:
    return f'<div class="empty"><p>{e(text)}</p></div>'


def page(*, lang: str, head: str, body_class: str, design: str, banner: str, header_html: str, main: str,
         footer_html: str) -> str:
    return (f'<!doctype html><html lang="{e(lang)}"><head>{head}</head>'
            f'<body class="{e(body_class)}" data-design="{e(design)}">{banner}'
            '<a class="skip" href="#main">Spring til indhold</a>'
            f'{header_html}<main id="main">{main}</main>{footer_html}</body></html>')
