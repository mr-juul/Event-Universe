"""Editorial design 2.0 component library (Design D1 foundation, D2 complete library, D2.1 visual direction
"Contemporary Urban Culture Magazine": mega type, ink and accent colour bands, category chips, date stamps, posters,
stage heroes, agenda and day columns, numbered guides).

Same contract as the 1.x components (public/components.py): input is the read model of public/data.py (event and
article dicts) and media/public.py (image dicts, already rights-checked for the site); output is HTML in which every
value is escaped and which uses only the ed- classes of public/static/editorial.css, whose values are design tokens.
No component contains a colour, size or font, and missing data never produces an empty or misleading element. Colour
bands use only the brand's own colours (ink and the accent); fallbacks without an approved image become ink or
accent posters.

Groups: utilities, media, navigation, heroes, event cards, editorial (articles), discovery. Component internals are
intrinsically responsive (they adapt to their container); page layout uses the breakpoint tokens. The style guide
(/_design) shows every component; public pages adopt them when design 2.0 is approved."""
from __future__ import annotations

import re
import zlib
from datetime import date, timedelta
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlencode

from . import components as c, data

DESIGN = "2.0"
EVENT_VARIANTS = ("feature", "standard", "portrait", "brief", "row", "compact", "editorial", "horizontal", "image",
                  "poster")
EVENT_ALIASES = {"featured": "feature", "image-led": "image"}
STORY_VARIANTS = ("lead", "standard", "text", "numbered", "compact")
HERO_VARIANTS = ("cover", "split", "typographic", "editorial", "event", "stage")
HERO_LAYOUTS = ("cover", "split", "typographic", "editorial", "stage")
BUTTON_VARIANTS = ("primary", "accent", "outline", "text")
RATIOS = ("panorama", "wide", "landscape", "portrait", "square")
COLLECTION_LAYOUTS = ("grid", "rail", "rows", "mosaic", "spotlight", "agenda", "days")
# Colour bands (D2.1): the brand's own colours as full surfaces; never a new hue.
TONES = ("ink", "accent")
TONE_CLASSES = {"ink": "ed-inverse", "accent": "ed-on-accent"}
# Ad slots (D2.1 revision 2): the space reserved per breakpoint tier (phones and breakpoint.sm, breakpoint.md,
# breakpoint.lg) in IAB sizes that also cover the Danish standards (a 930 x 180 panorama fits the 970 x 250 billboard).
# Width None is the full width of the column (the Stay22 map, 380 px high as in Stay22's own embed).
AD_FORMATS = {
    "billboard": ((300, 250), (728, 90), (970, 250)),
    "leaderboard": ((320, 100), (728, 90), (728, 90)),
    "inline": ((300, 250), (728, 90), (728, 90)),
    "rectangle": ((300, 250), (300, 250), (300, 250)),
    "halfpage": ((300, 250), (300, 250), (300, 600)),
    "map": ((None, 380), (None, 450), (None, 450)),
}
AD_PROVIDERS = {"adsense": "Google AdSense", "stay22": "Stay22", "tradedoubler": "Tradedoubler"}
# Responsive image sizes per ratio (media/public.py SIZES): which variant (thumb/card/hero) the browser picks.
SIZES = {"panorama": "hero", "wide": "wide", "landscape": "card", "portrait": "card", "square": "thumb"}
SOCIAL = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok", "youtube": "YouTube",
          "linkedin": "LinkedIn", "x": "X", "threads": "Threads", "bluesky": "Bluesky", "mastodon": "Mastodon"}
ARTICLE_LABELS = {"event_article": "Artikel", "weekend_guide": "Weekendguide", "weekly_roundup": "Ugens udvalg",
                  "artist_feature": "Portræt", "venue_feature": "Spillested", "thematic_guide": "Guide",
                  "trend_article": "Tendens", "local_news": "Nyt"}
EXTERNAL = '<span class="ed-external" aria-hidden="true">↗</span><span class="ed-sr-only"> (åbner ekstern side)</span>'
_EMAIL = re.compile(r"^[^@\s\"'<>]{1,64}@[^@\s\"'<>]{1,190}\.[A-Za-z]{2,}$")

e = c.e


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def tone_for(item: Mapping[str, Any]) -> str:
    """Deterministic band tone (ink or accent) for an item without an approved image, so a row of typographic
    fallbacks alternates without randomness and without introducing a colour (CRC-32: stable across runs)."""
    key = f"{item.get('id') or ''}{item.get('title') or item.get('headline') or item.get('category') or ''}"
    return TONES[zlib.crc32(key.encode("utf-8")) % len(TONES)]


def fit(text: str, size: str = "xl") -> str:
    """Display class for a headline by its length and its longest word: mega type for short headlines, smaller
    steps for long ones or long (compound) words, so a long title never breaks a composition (no JavaScript, no
    measuring; browsers often lack Danish hyphenation)."""
    words = " ".join((text or "").split())
    n, longest = len(words), max((len(w) for w in words.split(" ")), default=0)
    if size == "xl" and n <= 32 and longest <= 11:
        return "ed-display-xxl"
    return "ed-display-xl" if n <= 56 and longest <= 16 else "ed-display"


def href_ok(href: Any, *, external: bool = False) -> bool:
    """Internal links are site paths or fragments; external links must be https. Nothing else becomes a link."""
    if not isinstance(href, str) or not href or len(href) > 2000 or re.search(r"[\s\x00-\x1f\\]", href):
        return False
    if external:
        return href.startswith("https://")
    return (href.startswith(("/", "#")) and not href.startswith("//")) or href.startswith("https://")


# -- utilities: links, buttons, labels, metadata ---------------------------------------------------------------------

def link(text: str, href: str, *, external: bool = False, cls: str = "ed-link") -> str:
    if not text:
        return ""
    if not href_ok(href, external=external):
        return e(text)
    rel = ' rel="nofollow noopener"' if external else ""
    return f'<a class="{e(cls)}" href="{e(href)}"{rel}>{e(text)}{EXTERNAL if external else ""}</a>'


def button(text: str, href: str, variant: str = "primary", *, small: bool = False, external: bool = False) -> str:
    """A link styled as a button; primary (ink), accent (at most once per view), outline or text."""
    if not text or not href_ok(href, external=external):
        return ""
    cls = "ed-button" + (f" ed-button--{variant}" if variant in BUTTON_VARIANTS[1:] else "")
    cls += " ed-button--small" if small else ""
    rel = ' rel="nofollow noopener"' if external else ""
    return f'<a class="{cls}" href="{e(href)}"{rel}>{e(text)}{EXTERNAL if external else ""}</a>'


def submit_button(text: str, variant: str = "primary") -> str:
    cls = "ed-button" + (f" ed-button--{variant}" if variant in BUTTON_VARIANTS[1:] else "")
    return f'<button class="{cls}" type="submit">{e(text)}</button>'


def more(text: str, href: str) -> str:
    return f'<a class="ed-more" href="{e(href)}">{e(text)}</a>' if text and href_ok(href) else ""


def meta(items: Sequence[str]) -> str:
    """Metadata line; ``items`` are HTML fragments that are already escaped (separators come from CSS)."""
    parts = "".join(f"<span>{item}</span>" for item in items if item)
    return f'<p class="ed-meta">{parts}</p>' if parts else ""


def _when(event: Mapping[str, Any], *, long: bool = False) -> str:
    start = event.get("start") or event.get("start_date") or ""
    text = c.date_long(start) if long else c.date_short(start)
    if text and event.get("time_known") and event.get("time"):
        text += f" kl. {event['time']}"
    return text


def _range(event: Mapping[str, Any]) -> str | None:
    first, last = _day(event.get("start")), _day(event.get("end"))
    if not first or not last or last <= first:
        return None
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}.–{last.day}. {c.MONTHS[first.month - 1][:3]}."
    return f"{first.day}. {c.MONTHS[first.month - 1][:3]}.–{last.day}. {c.MONTHS[last.month - 1][:3]}."


def _stamp(event: Mapping[str, Any]) -> str:
    start = event.get("start") or ""
    if event.get("time_known") and len(start) >= 16:
        return start[:16]
    return event.get("start_date") or start[:10]


def date_label(event: Mapping[str, Any], style: str = "short") -> str:
    """``short`` (fre. 20. nov. kl. 20:00, or 20.–22. nov. for multi-day events), ``long`` (Fredag 20. november
    2026 kl. 20:00), ``block`` (day numeral and month for date columns and posters) or ``stamp`` (weekday, day
    numeral and month as a ticket-stub badge for images and heroes). Always a <time> element."""
    stamp = _stamp(event)
    if not _day(stamp):
        return ""
    if style == "block":
        d = _day(stamp)
        return (f'<time class="ed-date" datetime="{e(stamp)}"><span class="ed-date-day">{d.day}</span>'
                f'<span class="ed-date-month">{e(c.WEEKDAYS[d.weekday()][:3])} {e(c.MONTHS[d.month - 1][:3])}'
                "</span></time>")
    if style == "stamp":
        d = _day(stamp)
        return (f'<time class="ed-stamp" datetime="{e(stamp)}"><span class="ed-stamp-weekday">'
                f'{e(c.WEEKDAYS[d.weekday()][:3])}</span><span class="ed-stamp-day">{d.day}</span>'
                f'<span class="ed-stamp-month">{e(c.MONTHS[d.month - 1][:3])}</span></time>')
    span = _range(event) if style == "short" else None
    text = (span + (f" fra kl. {event['time']}" if event.get("time_known") and event.get("time") else "")
            if span else _when(event, long=style == "long"))
    return f'<time datetime="{e(stamp)}">{e(text)}</time>'


def time_tag(event: Mapping[str, Any], *, long: bool = False) -> str:
    return date_label(event, "long" if long else "short")


def location_parts(event: Mapping[str, Any], city: str = "") -> list[str]:
    """The event's town when it differs from the site's city (and is not already in the venue name) and the
    distance from the site's centre; escaped fragments for ``meta``."""
    parts = []
    town = (event.get("city") or "").strip()
    venue = (event.get("venue") or "").casefold()
    if town and town.casefold() != (city or "").casefold() and town.casefold() not in venue:
        parts.append(e(town))
    km = event.get("distance_km")
    if isinstance(km, (int, float)) and city:
        parts.append(f'{"under 1" if km < 1 else f"{km:.0f}"} km fra {e(city)}')
    return parts


def location_label(event: Mapping[str, Any], city: str = "") -> str:
    parts = location_parts(event, city)
    return f'<span class="ed-location-label">{" · ".join(parts)}</span>' if parts else ""


def event_meta(event: Mapping[str, Any], *, when: bool = True, venue: bool = True, city: str = "",
               location: bool = True) -> str:
    items = [date_label(event)] if when else []
    if venue and event.get("venue"):
        items.append(e(event["venue"]))
    if location:
        items += location_parts(event, city)
    return meta(items)


def venue_info(event: Mapping[str, Any], *, address: bool = True) -> str:
    """Venue name and, only when the data layer verified it, the street address."""
    lines = [f'<span class="ed-venue-name">{e(event["venue"])}</span>'] if event.get("venue") else []
    if address and event.get("address"):
        town = f"{event.get('postal_code') or ''} {event.get('city') or ''}".strip()
        lines.append(f'<span class="ed-venue-address">{e(", ".join(x for x in (event["address"], town) if x))}</span>')
    return f'<p class="ed-venue-info" data-component="venue">{"".join(lines)}</p>' if lines else ""


def flags(item: Mapping[str, Any]) -> str:
    out = []
    if item.get("cancelled"):
        out.append('<span class="ed-flag ed-flag--solid">Aflyst</span>')
    if item.get("synthetic"):
        out.append('<span class="ed-flag" title="Syntetisk eksempelindhold til designgennemgang">Syntetisk</span>')
    elif item.get("demo"):
        out.append('<span class="ed-flag" title="Fiktive testdata i demo-databasen">Demo-data</span>')
    return f'<div class="ed-flags">{"".join(out)}</div>' if out else ""


def tag(text: str, href: str = "", *, current: bool = False, solid: bool = False) -> str:
    """Outline tag, or with ``solid`` a filled category chip in the accent colour (inverted on accent bands)."""
    if not text:
        return ""
    cls = "ed-tag ed-tag--solid" if solid else "ed-tag"
    if href and href_ok(href):
        return f'<a class="{cls}" href="{e(href)}"{" aria-current=true" if current else ""}>{e(text)}</a>'
    return f'<span class="{cls}">{e(text)}</span>'


def ticket_link(event: Mapping[str, Any]) -> str:
    """Only a ticket link the data layer verified (https); prices and availability are never shown. In-page
    fragments are accepted so the style guide can demonstrate the link without an external address."""
    url = event.get("ticket_url")
    if href_ok(url, external=True):
        return f'<a class="ed-ticket" href="{e(url)}" rel="nofollow noopener">Billetter{EXTERNAL}</a>'
    if isinstance(url, str) and url.startswith("#") and href_ok(url):
        return f'<a class="ed-ticket" href="{e(url)}">Billetter{EXTERNAL}</a>'
    return ""


def divider(style: str = "hairline") -> str:
    cls = {"rule": "ed-rule ed-rule--strong", "ornament": "ed-rule ed-rule--ornament"}.get(style, "ed-rule")
    return f'<hr class="{cls}">'


def empty_state(title: str, text: str = "", *, action: tuple[str, str] | None = None) -> str:
    """A designed, typographic empty state (no illustration, nothing that depends on loading)."""
    return (f'<div class="ed-empty" data-component="empty_state"><p class="ed-title-lg">{e(title)}</p>'
            + (f'<p class="ed-empty-text">{e(text)}</p>' if text else "")
            + (button(action[0], action[1], "outline") if action else "") + "</div>")


def pull_quote(text: str, cite: str = "", *, variant: str = "rule") -> str:
    """``rule`` (accent rule), ``centered`` (between hairlines) or ``statement`` (display-size quote for a colour
    band between article sections)."""
    if not text:
        return ""
    cls = "ed-quote" + {"centered": " ed-quote--centered", "statement": " ed-quote--statement"}.get(variant, "")
    return (f'<blockquote class="{cls}" data-component="pull_quote"><p>{e(text)}</p>'
            + (f"<cite>{e(cite)}</cite>" if cite else "") + "</blockquote>")


def stats(items: Iterable[tuple[Any, str]]) -> str:
    """Key figures as large numerals with a label (e.g. upcoming events, venues); figures without a value are left
    out, zero is shown."""
    parts = "".join(f'<li><span class="ed-stat-value">{e(str(value))}</span><span class="ed-stat-label">{e(text)}'
                    "</span></li>" for value, text in items if value not in (None, "") and text)
    return f'<ul class="ed-stats" data-component="stats">{parts}</ul>' if parts else ""


def quick_links(items: Iterable[tuple[str, str]], *, label: str = "Genveje") -> str:
    """A row of large shortcut buttons (e.g. the listing's periods: I aften, Denne weekend, Næste 7 dage) for a colour
    band or a page top; they take the band's button colours and wrap on phones."""
    links = "".join(f'<li><a class="ed-button ed-button--quick" href="{e(href)}">{e(text)}</a></li>'
                    for text, href in items if text and href_ok(href))
    return (f'<nav class="ed-quick" aria-label="{e(label)}" data-component="quick_links"><ul>{links}</ul></nav>'
            if links else "")


def page_head(title: str, *, kicker: str = "", meta_html: str = "", tools_html: str = "", level: str = "h1",
              tone: str = "", image: Mapping[str, Any] | None = None) -> str:
    """Compact top of a listing page: a page title (display size, far below a hero's), one metadata line and tools
    such as a collapsed filter (the filter button sits top right from breakpoint.sm), so the content starts high on
    the page instead of below a hero. ``tone`` ink or accent (revision 2) makes it a full-bleed colour band with its
    own container, placed directly in <main> like a hero; an approved ``image`` (rights-checked by the data layer)
    fills an ink band as a dimmed backdrop with its credit. Pass ``tone`` with the image: if the image's rights lapse,
    the band stays (typographic) instead of falling back to the plain top. ``meta_html`` and ``tools_html`` are
    escaped HTML fragments."""
    level = level if level in ("h1", "h2", "h3") else "h1"
    has_image = bool(image and image.get("url"))
    tone = "ink" if has_image else tone if tone in TONES else ""
    cls = "ed-page-head" + (" ed-page-head--tools" if tools_html else "")
    body = ('<div class="ed-page-head-title">' + (f'<p class="ed-kicker">{e(kicker)}</p>' if kicker else "")
            + f'<{level} class="ed-display">{e(title)}</{level}>{meta_html}</div>{tools_html}')
    if not tone:
        return f'<header class="{cls}" data-component="page_head" data-design="{DESIGN}">{body}</header>'
    backdrop = ""
    if has_image:
        credit = f'<span class="ed-credit">{e(image["attribution"])}</span>' if image.get("attribution") else ""
        backdrop = (f'<div class="ed-hero-media">{c.picture(image, sizes="hero", eager=True, use_hero=True)}</div>'
                    + credit)
    band = f'ed-page-head-band {TONE_CLASSES[tone]}{" ed-page-head-band--image" if has_image else ""}'
    return (f'<header class="{band}" data-component="page_head" data-design="{DESIGN}">{backdrop}'
            f'<div class="ed-container {cls}">{body}</div></header>')


def ad_slot(placement: str, *, format: str = "billboard", provider: str = "", label: str = "Annonce",
            preview: bool = False, inner_html: str = "") -> str:
    """Reserved, labelled ad space (D2.1 revision 2). The slot reserves its format's size per breakpoint tier
    (AD_FORMATS), so an ad that loads late never moves the page, and always shows its label: advertising must be
    recognisable as advertising. It loads nothing itself; ``inner_html`` is the partner's ad unit (already escaped
    markup from public/ads.py) when Site Management allows ads on the page.
    ``preview`` (style guide, mockups) shows format, sizes and provider inside the reserved frame."""
    fmt = format if format in AD_FORMATS else "billboard"
    name = re.sub(r"[^a-z0-9]+", "-", (placement or "").lower()).strip("-")[:60] or fmt
    who = provider if provider in AD_PROVIDERS else ""
    inner = inner_html
    if preview:
        sizes = "".join(f'<span class="ed-ad-size ed-ad-size--{tier}">{"100 %" if w is None else w} × {h}</span>'
                        for tier, (w, h) in zip(("mobile", "md", "lg"), AD_FORMATS[fmt]))
        inner = (f'<span class="ed-ad-preview"><strong>{fmt.capitalize()}</strong>{sizes}'
                 f'<span>{e(AD_PROVIDERS.get(who, "Annonceplads"))}</span></span>')
    return (f'<div class="ed-ad ed-ad--{fmt}{" ed-ad--preview" if preview else ""}" data-component="ad_slot" '
            f'data-design="{DESIGN}" data-ad-placement="{name}" data-ad-format="{fmt}"'
            + (f' data-ad-provider="{who}"' if who else "")
            + f'><p class="ed-label ed-ad-label">{e(label.strip() or "Annonce")}</p>'
            f'<div class="ed-ad-frame">{inner}</div></div>')


def facts(rows: Sequence[tuple[str, str]]) -> str:
    """Fact list; values are HTML fragments that are already escaped. Rows without a value are left out."""
    items = "".join(f"<div><dt>{e(k)}</dt><dd>{v}</dd></div>" for k, v in rows if k and v)
    return f'<dl class="ed-facts" data-component="facts">{items}</dl>' if items else ""


def intro(text: str, *, dropcap: bool = False) -> str:
    """Introductory text below an article or section title."""
    if not text:
        return ""
    return f'<p class="ed-intro{" ed-intro--dropcap" if dropcap else ""}" data-component="intro">{e(text)}</p>'


# -- media -----------------------------------------------------------------------------------------------------------

def media(item: Mapping[str, Any], *, ratio: str = "landscape", eager: bool = False, label: str = "",
          tone: str = "") -> str:
    """Approved image in one of the token ratios, or the designed typographic fallback (never a broken image).
    ``item["image"]`` comes from the data layer, which shows only images whose rights are approved, unexpired and
    allowed on this site; anything else arrives as None and gets the fallback (``tone`` ink or accent: a colour
    band instead of the default paper)."""
    ratio = ratio if ratio in RATIOS else "landscape"
    cls = "ed-media" + (f" ed-media--{ratio}" if ratio != "landscape" else "")
    img = item.get("image")
    if img and img.get("url"):
        credit = f'<span class="ed-credit">{e(img["attribution"])}</span>' if img.get("attribution") else ""
        picture = c.picture(img, sizes=SIZES[ratio], eager=eager, use_hero=ratio in ("panorama", "wide"))
        return f'<div class="{cls}">{picture}{credit}</div>'
    return fallback(item, cls, label=label, tone=tone)


def fallback(item: Mapping[str, Any], cls: str = "ed-media", *, label: str = "", tone: str = "") -> str:
    d = _day(item.get("start"))
    when = f'<span class="ed-fallback-date">{d.day}<small>{e(c.MONTHS[d.month - 1])}</small></span>' if d else ""
    text = label or item.get("category") or "Event"
    toned = f" ed-fallback--{tone}" if tone in TONES else ""
    return (f'<div class="{cls} ed-fallback{toned}" aria-hidden="true">{when}'
            f'<span class="ed-fallback-cat">{e(text)}</span></div>')


def figure(image: Mapping[str, Any] | None, *, size: str = "text", caption: str = "", ratio: str = "",
           eager: bool = False) -> str:
    """Editorial image: text width, wide (breaks out of the text column) or full bleed; natural proportions unless a
    token ratio is given. Caption and credit below the image. No approved image, no figure."""
    if not image or not image.get("url"):
        return ""
    size = size if size in ("text", "wide", "full") else "text"
    picture = c.picture(image, sizes="card" if size == "text" else "wide" if size == "wide" else "hero",
                        eager=eager, use_hero=size != "text")
    body = f'<div class="ed-media ed-media--{ratio}">{picture}</div>' if ratio in RATIOS else picture
    caption = caption or image.get("caption") or ""
    parts = [f'<span class="ed-figure-caption">{e(caption)}</span>' if caption else "",
             f'<span class="ed-figure-credit">{e(image["attribution"])}</span>' if image.get("attribution") else ""]
    text = "".join(parts)
    return (f'<figure class="ed-figure ed-figure--{size}" data-component="figure">{body}'
            + (f'<figcaption class="ed-caption">{text}</figcaption>' if text else "") + "</figure>")


def gallery(images: Sequence[Mapping[str, Any]], *, layout: str = "grid", label: str = "Billedgalleri") -> str:
    """Approved images with captions and credits; ``feature`` gives the first image the full width, ``mosaic`` is an
    asymmetric zigzag (wide, tall, tall, wide) that keeps two columns on phones."""
    if layout == "mosaic":
        shown = [img for img in images if img and img.get("url")]
        items = [figure(img, ratio="landscape" if i % 4 in (0, 3) else "portrait") for i, img in enumerate(shown)]
    else:
        items = [figure(img, ratio="portrait" if layout == "grid" and i % 3 == 1 else "landscape")
                 for i, img in enumerate(images) if img and img.get("url")]
    if not items:
        return ""
    layout = layout if layout in ("grid", "feature", "mosaic") else "grid"
    return (f'<div class="ed-gallery ed-gallery--{layout}" role="group" aria-label="{e(label)}" '
            f'data-component="gallery">{"".join(items)}</div>')


# -- navigation ------------------------------------------------------------------------------------------------------

def wordmark(brand: Mapping[str, Any], href: str = "/", *, monogram: bool = False) -> str:
    """Approved logo image (height from a token, any width), or the logo text set in the display face; an optional
    monogram (first letter) for square spaces."""
    name = brand.get("logo_text") or brand.get("name") or "Event"
    if brand.get("logo_url"):
        inner = f'<img src="{e(brand["logo_url"])}" alt="{e(name)}">'
    else:
        mark = f'<span class="ed-monogram" aria-hidden="true">{e(name.strip()[:1].upper())}</span>' if monogram else ""
        inner = f'{mark}<span class="ed-wordmark-text">{e(name)}</span>'
    return f'<a class="ed-wordmark" href="{e(href if href_ok(href) else "/")}">{inner}</a>'


def _links(nav: Sequence[tuple[str, str]], active: str) -> str:
    return "".join(f'<li><a href="{e(href)}"{" aria-current=page" if href == active else ""}>{e(text)}</a></li>'
                   for text, href in nav if text and href_ok(href))


def masthead(brand: Mapping[str, Any], nav: Sequence[tuple[str, str]], active: str = "", *, home: str = "/",
             secondary: Sequence[tuple[str, str]] = (), search: str = "", layout: str = "split",
             compact: bool = False, monogram: bool = False, search_id: str = "ed-menu-q", tone: str = "paper") -> str:
    """Site header. Desktop: wordmark and primary navigation (``layout`` split or centered), optional secondary
    navigation above. Below breakpoint.md, or always when ``compact``: a <details> menu (works without JavaScript)
    with primary and secondary links and a search field. ``tone`` paper (default) or ink (a dark bar)."""
    links = _links(nav, active)
    extra = _links(secondary, active)
    cls = "ed-masthead" + (" ed-masthead--centered" if layout == "centered" else "") + (
        " ed-masthead--compact" if compact else "") + (" ed-masthead--ink" if tone == "ink" else "")
    top = (f'<div class="ed-masthead-top"><div class="ed-container"><nav class="ed-nav-secondary" '
           f'aria-label="Sekundær menu"><ul>{extra}</ul></nav></div></div>' if extra else "")
    search_link = (f'<a class="ed-masthead-search" href="{e(search)}">Søg</a>' if search and href_ok(search) else "")
    panel_search = (search_field(action=search, size="inline", field_id=search_id)
                    if search and href_ok(search) else "")
    panel_extra = f'<ul class="ed-nav-panel-secondary">{extra}</ul>' if extra else ""
    return (f'<header class="{cls}" data-component="header" data-design="{DESIGN}">{top}<div class="ed-container '
            f'ed-masthead-row">{wordmark(brand, home, monogram=monogram)}<nav class="ed-nav" aria-label="Hovedmenu" '
            f'data-component="navigation"><ul>{links}</ul></nav>{search_link}<details class="ed-nav-mobile"><summary>'
            f'Menu</summary><nav class="ed-nav-panel" aria-label="Hovedmenu (mobil)"><ul>{links}</ul>{panel_extra}'
            f"{panel_search}</nav></details></div></header>")


def breadcrumbs(items: Sequence[tuple[str, str]]) -> str:
    """Path to the current page; the last item is the current page and is not a link."""
    items = [(t, h) for t, h in items if t]
    if not items:
        return ""
    parts = []
    for i, (text, href) in enumerate(items):
        if i == len(items) - 1:
            parts.append(f'<li><span aria-current="page">{e(text)}</span></li>')
        else:
            parts.append(f'<li><a href="{e(href)}">{e(text)}</a></li>' if href_ok(href) else f"<li><span>{e(text)}</span></li>")
    return f'<nav class="ed-breadcrumbs" aria-label="Brødkrummer" data-component="breadcrumbs"><ol>{"".join(parts)}</ol></nav>'


def section_head(title: str, *, kicker: str = "", intro: str = "", more_link: tuple[str, str] | None = None,
                 level: str = "h2", anchor: str = "", size: str = "default") -> str:
    """Section heading; ``size`` display gives the page's main sections display-size type on a heavy bar."""
    level = level if level in ("h2", "h3", "h4") else "h2"
    ident = f' id="{e(anchor)}"' if anchor else ""
    cls = "ed-section-head" + (" ed-section-head--display" if size == "display" else "")
    return (f'<header class="{cls}" data-component="section_heading"><div>'
            + (f'<p class="ed-kicker">{e(kicker)}</p>' if kicker else "")
            + f'<{level} class="ed-heading"{ident}>{e(title)}</{level}>'
            + (f'<p class="ed-section-intro">{e(intro)}</p>' if intro else "") + "</div>"
            + (more(*more_link) if more_link else "") + "</header>")


def social_links(items: Iterable[tuple[str, str]]) -> str:
    """Configured social profiles only (https), as text links: no icon fonts or third-party widgets."""
    links = "".join(f'<li><a href="{e(url)}" rel="me noopener">{e(SOCIAL.get(str(network).lower(), network))}'
                    f"{EXTERNAL if url.startswith('https://') else ''}</a></li>"
                    for network, url in items if network and (href_ok(url, external=True) or str(url).startswith("#")))
    return f'<ul class="ed-social" data-component="social_links">{links}</ul>' if links else ""


def footer(brand: Mapping[str, Any], site_name: str, nav: Sequence[tuple[str, str]], *, year: int, tagline: str,
           home: str = "/", secondary: Sequence[tuple[str, str]] = (), social: Iterable[tuple[str, str]] = (),
           contact_email: str = "") -> str:
    links = _links(nav, "")
    social_html = social_links(social)
    contact = (f'<p><a class="ed-link" href="mailto:{e(contact_email)}">{e(contact_email)}</a></p>'
               if contact_email and _EMAIL.match(contact_email) else "")
    follow = f'<div><h2>Følg os</h2>{social_html}</div>' if social_html else ""
    extra = _links(secondary, "")
    return (f'<footer class="ed-footer" data-component="footer" data-design="{DESIGN}"><div class="ed-container">'
            f'<div class="ed-footer-grid"><div>{wordmark(brand, home)}<p class="ed-footer-note">{e(tagline)}</p>'
            f'{contact}</div><nav aria-label="Sidefod"><h2>Udforsk</h2><ul>{links}</ul></nav>{follow}<div><h2>Om '
            'oplysningerne</h2><p class="ed-footer-note">Events samles fra officielle kilder og kontrolleres, før de '
            'vises. Tjek altid arrangørens side, før du tager afsted.</p></div></div>'
            f'<div class="ed-footer-bottom"><span>© {year} {e(site_name)}</span>'
            + (f'<nav aria-label="Sidefod, sekundær"><ul class="ed-footer-secondary">{extra}</ul></nav>' if extra else "")
            + "<span>Del af Event Universe</span></div></div></footer>")


# -- heroes ----------------------------------------------------------------------------------------------------------

def _cta(cta: Sequence[str] | None, variant: str) -> str:
    if not cta or len(cta) < 2:
        return ""
    return button(cta[0], cta[1], variant, external=len(cta) > 2 and cta[2] == "external")


def _stage_media(image: Mapping[str, Any] | None) -> str:
    if not image or not image.get("url"):
        return ""
    credit = f'<span class="ed-credit">{e(image["attribution"])}</span>' if image.get("attribution") else ""
    return f'<div class="ed-stage-media">{c.picture(image, sizes="hero", eager=True, use_hero=True)}{credit}</div>'


def hero(variant: str, *, kicker: str, title: str, lede: str = "", image: Mapping[str, Any] | None = None,
         meta_html: str = "", actions_html: str = "", issue: Sequence[str] = (), aside_html: str = "",
         level: str = "h1", size: str = "large", subtitle: str = "", cta: Sequence[str] | None = None,
         secondary_cta: Sequence[str] | None = None, image_position: str = "right", overlay: str = "gradient",
         mobile: str = "overlay", tone: str = "", crumbs: Sequence[tuple[str, str]] = (), stamp_html: str = "",
         _variant_name: str = "") -> str:
    """Layouts: ``cover`` (full-bleed image; ``overlay`` gradient, full or panel; ``mobile`` overlay or stack;
    ``aside_html`` beside the copy), ``split`` (asymmetric copy and image), ``editorial`` (large image with an
    overlapping copy block; collapses to a typographic composition without an image), ``typographic`` (no image) and
    ``stage`` (D2.1: the photo beside a colour panel; the panel alone without an image). ``size`` small, large or xl
    (mega type, stepped down for long headlines). ``tone`` ink or accent puts split, editorial, typographic and stage
    heroes on a colour band. Images must come from the data layer (rights-checked); ``*_html`` arguments are escaped
    HTML fragments."""
    layout = variant if variant in HERO_LAYOUTS else "typographic"
    name = _variant_name or layout
    level = level if level in ("h1", "h2", "h3") else "h1"
    has_image = bool(image and image.get("url"))
    if layout == "editorial" and not has_image:
        layout = "typographic"
    classes = ["ed-hero", f"ed-hero--{layout}"]
    if size == "small":
        classes.append("ed-hero--small")
    elif size == "xl":
        classes.append("ed-hero--xl")
    if layout == "cover":
        classes += ["ed-inverse", f"ed-hero--overlay-{overlay if overlay in ('gradient', 'full', 'panel') else 'gradient'}"]
        if mobile == "stack" and has_image:
            classes.append("ed-hero--mobile-stack")
    if layout in ("split", "editorial", "stage") and image_position == "left":
        classes.append("ed-hero--image-left")
    if name == "editorial" and layout == "typographic":
        classes.append("ed-hero--no-image")
    if layout == "stage":
        classes += ["ed-stage"] + ([] if has_image else ["ed-hero--no-image"])
    elif tone in TONES and layout != "cover":
        classes += [TONE_CLASSES[tone], "ed-hero--toned"]
    heading_cls = fit(title) if size == "xl" else "ed-display" if size == "small" else "ed-display-xl"
    heading = f'<{level} class="{heading_cls}">{e(title)}</{level}>'
    kicker_html = f'<p class="ed-kicker">{e(kicker)}</p>' if kicker else ""
    subtitle_html = f'<p class="ed-hero-subtitle">{e(subtitle)}</p>' if subtitle else ""
    lede_html = f'<p class="ed-lede">{e(lede)}</p>' if lede else ""
    buttons = actions_html + _cta(cta, "primary") + _cta(secondary_cta, "text" if layout not in ("cover", "stage")
                                                         else "outline")
    actions = f'<div class="ed-actions">{buttons}</div>' if buttons else ""
    crumbs_html = breadcrumbs(crumbs) if crumbs else ""
    copy = f"{crumbs_html}{stamp_html}{kicker_html}{heading}{subtitle_html}{lede_html}"
    head = (f'<section class="{" ".join(classes)}" data-component="hero" data-design="{DESIGN}" '
            f'data-variant="{e(name)}">')
    if layout == "cover":
        photo = ""
        if has_image:
            credit = f'<span class="ed-credit">{e(image["attribution"])}</span>' if image.get("attribution") else ""
            photo = f'<div class="ed-hero-media">{c.picture(image, sizes="hero", eager=True, use_hero=True)}</div>{credit}'
        side = f'<div class="ed-hero-aside">{aside_html}</div>' if aside_html else ""
        return (f'{head}{photo}<div class="ed-container ed-hero-body{" ed-hero-body--aside" if side else ""}">'
                f'<div class="ed-hero-copy">{copy}{meta_html}{actions}</div>{side}</div></section>')
    if layout == "stage":
        panel = TONE_CLASSES.get(tone, "ed-inverse")
        return (f'{head}<div class="ed-stage-panel {panel}"><div class="ed-hero-copy">{copy}{meta_html}{actions}'
                f'{aside_html}</div></div>{_stage_media(image if has_image else None)}</section>')
    if layout in ("split", "editorial"):
        figure_html = media({"image": image, "category": kicker}, ratio="wide" if layout == "editorial" else
                            "landscape", eager=True)
        return (f'{head}<div class="ed-container ed-grid"><div class="ed-hero-copy">{copy}{actions}{meta_html}</div>'
                f'<div class="ed-hero-figure">{figure_html}</div></div></section>')
    issue_html = "".join(f"<span>{e(x)}</span>" for x in issue if x)
    issue_line = f'<p class="ed-issue ed-label">{issue_html}</p>' if issue_html else ""
    side = f"{meta_html}{aside_html}"
    return (f'{head}<div class="ed-container">{crumbs_html}{issue_line}{stamp_html}{kicker_html}{heading}'
            f'{subtitle_html}<div class="ed-hero-lede"><div>{lede_html}{actions}</div>'
            + (f"<div>{side}</div>" if side else "") + "</div></div></section>")


def event_hero(event: Mapping[str, Any], *, layout: str = "auto", city: str = "", level: str = "h1",
               size: str = "large", kicker: str = "Udvalgt", cta_text: str = "Se eventet", link: bool = True,
               overlay: str = "gradient", mobile: str = "stack", tone: str = "",
               crumbs: Sequence[tuple[str, str]] = (), official: bool = False, image_position: str = "right") -> str:
    """Featured event hero. With an approved image: cover (default), split or stage. Without one: a typographic
    poster with the date as a large numeral (``stage``: the colour panel alone). A verified ticket link becomes an
    action; ``stage`` puts it first as the accent button and, with ``official``, adds the organiser's page."""
    label = " · ".join(x for x in (kicker, event.get("category") or "") if x)
    cta = (cta_text, event["url"]) if link and event.get("url") else None
    url = event.get("ticket_url")
    ticket = (("Billetter", url, "external") if href_ok(url, external=True) else
              ("Billetter", url) if isinstance(url, str) and url.startswith("#") and href_ok(url) else None)
    lede = _clip(event.get("description") or "", 220)
    meta_html = event_meta(event, city=city) + flags(event)
    image = event.get("image") if (event.get("image") or {}).get("url") else None
    if layout == "stage":
        actions = _cta(ticket, "accent")
        site = event.get("official_url")
        if official and href_ok(site, external=True):
            actions += button("Arrangørens side", site, "outline" if ticket else "accent", external=True)
        return hero("stage", kicker=label, title=event["title"], lede=lede, image=image, meta_html=meta_html,
                    actions_html=actions, level=level, size="xl" if size == "large" else size, cta=cta, tone=tone,
                    crumbs=crumbs, stamp_html=date_label(event, "stamp"), image_position=image_position,
                    _variant_name="event")
    if image and layout in ("auto", "cover", "split"):
        return hero("split" if layout == "split" else "cover", kicker=label, title=event["title"], lede=lede,
                    image=image, meta_html=meta_html, level=level, size=size, cta=cta, secondary_cta=ticket,
                    overlay=overlay, mobile=mobile, tone=tone, crumbs=crumbs, _variant_name="event")
    level = level if level in ("h1", "h2", "h3") else "h1"
    heading_cls = fit(event["title"]) if size == "xl" else "ed-display" if size == "small" else "ed-display-xl"
    heading = f'<{level} class="{heading_cls}">{e(event["title"])}</{level}>'
    buttons = _cta(cta, "primary") + _cta(ticket, "outline")
    toned = f" {TONE_CLASSES[tone]} ed-hero--toned" if tone in TONES else ""
    return (f'<section class="ed-hero ed-hero--poster{" ed-hero--small" if size == "small" else ""}{toned}" '
            f'data-component="hero" data-design="{DESIGN}" data-variant="event"><div class="ed-container ed-grid">'
            f'<div class="ed-hero-date">{date_label(event, "block")}</div><div class="ed-hero-copy">'
            + (breadcrumbs(crumbs) if crumbs else "") + (f'<p class="ed-kicker">{e(label)}</p>' if label else "")
            + heading + (f'<p class="ed-lede">{e(lede)}</p>' if lede else "") + meta_html
            + (f'<div class="ed-actions">{buttons}</div>' if buttons else "") + "</div></div></section>")


# -- event cards -----------------------------------------------------------------------------------------------------

def _heading(level: str, default: str = "h3") -> str:
    return level if level in ("h2", "h3", "h4") else default


def _title_link(url: Any, text: str) -> str:
    """The card's single link; a card without a valid address shows its title without a link."""
    return (f'<a class="ed-card-link" href="{e(url)}">{e(text)}</a>' if href_ok(url)
            else f'<span class="ed-card-title-text">{e(text)}</span>')


def event_card(event: Mapping[str, Any], variant: str = "standard", *, city: str = "", eager: bool = False,
               horizontal: bool = False, ticket: bool = True, level: str = "h3", column: str = "date") -> str:
    """Ten variants so a page never repeats one card: feature (lead, 16:9), standard (3:2, date label), portrait
    (4:5), brief (typographic), row (calendar list; ``column`` time for agenda rows under a day heading), compact
    (square thumbnail), editorial (4:5 with standfirst), horizontal (image beside text, stacks in narrow containers),
    image (image-led, title on an ink panel) and poster (D2.1: the title set over the photo with a date stamp, or a
    colour-band poster with the date as a large numeral when no image is approved). Aliases: featured, image-led.
    One link per card (the title) plus, when verified, a ticket link. ``level`` is the title's heading level (h2-h4)
    so cards fit the page outline."""
    variant = EVENT_ALIASES.get(variant, variant)
    variant = variant if variant in EVENT_VARIANTS else "standard"
    lv = _heading(level)
    link_html = _title_link(event.get("url"), event["title"])

    def title(cls: str) -> str:
        return f'<{lv} class="{cls}">{link_html}</{lv}>'
    kicker = f'<p class="ed-kicker">{e(event["category"])}</p>' if event.get("category") else ""
    tickets = ticket_link(event) if ticket else ""
    cls = f"ed-card ed-event ed-event--{variant}" + (" ed-card--horizontal" if horizontal else "")
    timed = variant == "row" and column == "time"
    cls += " ed-event--timed" if timed else ""
    head = f'<article class="{cls}" data-component="event_card" data-design="{DESIGN}" data-variant="{variant}">'
    date = date_label(event)
    date_line = f'<p class="ed-label">{date}</p>' if date else ""
    text = (event.get("description") or "").strip()
    tone = tone_for(event)  # colour-band fallback when no approved image exists
    if variant == "feature":
        lede = f'<p class="ed-lede">{e(_clip(text, 200))}</p>' if text else ""
        return (f'{head}{media(event, ratio="wide", eager=eager, tone=tone)}<div class="ed-card-body">{kicker}'
                f'{title("ed-title-lg")}{lede}{event_meta(event, city=city)}{flags(event)}{tickets}</div></article>')
    if variant == "standard":
        return (f'{head}{media(event, tone=tone)}<div class="ed-card-body">{date_line}{title("ed-title")}'
                f'{event_meta(event, when=False, city=city)}{flags(event)}{tickets}</div></article>')
    if variant == "portrait":
        return (f'{head}{media(event, ratio="portrait", tone=tone)}<div class="ed-card-body">{kicker}'
                f'{title("ed-title")}{event_meta(event, city=city)}{flags(event)}{tickets}</div></article>')
    if variant == "editorial":
        lede = f'<p class="ed-lede ed-clamp">{e(_clip(text, 160))}</p>' if text else ""
        return (f'{head}{media(event, ratio="portrait", tone=tone)}<div class="ed-card-body">{kicker}'
                f'{title("ed-title-lg")}{lede}{event_meta(event, city=city)}{flags(event)}{tickets}</div></article>')
    if variant == "horizontal":
        lede = f'<p class="ed-lede ed-clamp">{e(_clip(text, 140))}</p>' if text else ""
        return (f'{head}{media(event, tone=tone)}<div class="ed-card-body">{kicker}{title("ed-title")}{lede}'
                f'{event_meta(event, city=city)}{flags(event)}{tickets}</div></article>')
    if variant == "image":
        return (f'{head}{media(event, ratio="portrait", eager=eager, tone="ink")}<div class="ed-card-body ed-inverse">'
                f'{date_line}{title("ed-title")}{event_meta(event, when=False, city=city)}{flags(event)}</div>'
                "</article>")
    if variant == "poster":
        has_image = bool((event.get("image") or {}).get("url"))
        body = "ed-on-image" if has_image else TONE_CLASSES[tone]
        stamp = date_label(event, "stamp") if has_image else ""
        overlay = f'<div class="ed-card-overlay" aria-hidden="true">{stamp}</div>' if stamp else ""
        return (f'{head}{media(event, ratio="portrait", eager=eager, tone=tone)}{overlay}<div class="ed-card-body '
                f'{body}">{kicker}{title("ed-title")}{event_meta(event, city=city)}{flags(event)}{tickets}</div>'
                "</article>")
    if variant == "brief":
        return (f'{head}<div class="ed-card-body">{date_line}{title("ed-title-sm")}'
                f'{event_meta(event, when=False, city=city)}{flags(event)}</div></article>')
    if variant == "compact":
        return (f'{head}{media(event, ratio="square")}<div class="ed-card-body">{title("ed-title-sm")}'
                f'{event_meta(event, venue=False, location=False)}{flags(event)}</div></article>')
    d = _day(_stamp(event))
    aside = tag(event.get("category") or "") + flags(event) + tickets
    aside_html = f'<div class="ed-row-aside ed-tags">{aside}</div>' if aside else ""
    if timed:
        # Under a day heading the date is known; the column shows the start time (nothing when it is unknown).
        stamp = _stamp(event)
        time_col = (f'<time class="ed-row-time" datetime="{e(stamp)}">{e(event["time"])}</time>'
                    if event.get("time_known") and event.get("time") else "")
        return (f'{head}{time_col}<div class="ed-card-body">{title("ed-title")}'
                f'{event_meta(event, when=False, city=city)}</div>{aside_html}</article>')
    date_col = (f'<p class="ed-date" aria-hidden="true"><span class="ed-date-day">{d.day}</span><span '
                f'class="ed-date-month">{e(c.WEEKDAYS[d.weekday()][:3])} {e(c.MONTHS[d.month - 1][:3])}</span></p>'
                if d else "")
    return (f'{head}{date_col}<div class="ed-card-body">{title("ed-title")}{event_meta(event, city=city)}</div>'
            + aside_html + "</article>")


# -- editorial: articles ---------------------------------------------------------------------------------------------

def story_meta(article: Mapping[str, Any]) -> str:
    items = [e(article["byline"])] if article.get("byline") else []
    if _day(article.get("approved_at")):
        items.append(f'<time datetime="{e(article["approved_at"][:10])}">{e(c.date_long(article["approved_at"]))}</time>')
    if article.get("reading_minutes"):
        items.append(f'{int(article["reading_minutes"])} min. læsning')
    return meta(items)


def article_label(article: Mapping[str, Any], label: str | None = None) -> str:
    return label if label is not None else ARTICLE_LABELS.get(article.get("type") or "", "Guide")


def story_card(article: Mapping[str, Any], variant: str = "standard", *, number: int | None = None,
               label: str | None = None, eager: bool = False, horizontal: bool = False, level: str = "h3") -> str:
    """Article cards: lead (featured article; wide image, display headline), standard (3:2), text (no image,
    accent rule), numbered (lists) and compact (square thumbnail, for asides)."""
    variant = variant if variant in STORY_VARIANTS else "standard"
    lv = _heading(level)
    label = article_label(article, label)
    link_html = _title_link(article.get("url"), article["headline"])

    def title(cls: str) -> str:
        return f'<{lv} class="{cls}">{link_html}</{lv}>'
    kicker = f'<p class="ed-kicker">{e(label)}</p>' if label else ""
    text = (article.get("introduction") or "").strip()
    cls = f"ed-card ed-story ed-story--{variant}" + (" ed-card--horizontal" if horizontal else "")
    head = (f'<article class="{cls}" data-component="article_card" data-design="{DESIGN}" '
            f'data-variant="{variant}">')
    if variant == "lead":
        lede = f'<p class="ed-lede">{e(_clip(text, 240))}</p>' if text else ""
        return (f'{head}{media(article, ratio="panorama", eager=eager, label=label, tone=tone_for(article))}'
                f'<div class="ed-card-body">{kicker}'
                f'{title("ed-title-lg")}{lede}{story_meta(article)}{flags(article)}</div></article>')
    if variant == "numbered":
        shown = f"{number:02d}" if number is not None else "–"
        return (f'{head}<p class="ed-numeral" aria-hidden="true">{shown}</p><div class="ed-card-body">'
                f'{title("ed-title")}{story_meta(article)}{flags(article)}</div></article>')
    if variant == "compact":
        return (f'{head}{media(article, ratio="square", label=label)}<div class="ed-card-body">{kicker}'
                f'{title("ed-title-sm")}{flags(article)}</div></article>')
    lede = f'<p class="ed-lede ed-clamp">{e(_clip(text, 180))}</p>' if text else ""
    visual = media(article, label=label, tone=tone_for(article)) if variant == "standard" else ""
    return (f'{head}{visual}<div class="ed-card-body">{kicker}{title("ed-title-lg" if variant == "text" else "ed-title")}'
            f'{lede}{story_meta(article) if variant == "text" else ""}{flags(article)}</div></article>')


def article_list(articles: Sequence[Mapping[str, Any]], *, variant: str = "numbered", label: str | None = None,
                 level: str = "h3") -> str:
    """A list of articles: numbered (ordered, e.g. "Mest læste"), text or compact."""
    variant = variant if variant in ("numbered", "text", "compact") else "numbered"
    items = "".join(f"<li>{story_card(a, variant, number=i, label=label, level=level)}</li>"
                    for i, a in enumerate(articles, 1))
    if not items:
        return ""
    tag_name = "ol" if variant == "numbered" else "ul"
    return f'<{tag_name} class="ed-article-list ed-article-list--{variant}" data-component="article_list">{items}</{tag_name}>'


def article_hero(article: Mapping[str, Any], *, crumbs: Sequence[tuple[str, str]] = (), label: str | None = None,
                 level: str = "h1", layout: str = "standard", tone: str = "ink") -> str:
    """Top of an article. ``standard``: breadcrumbs, label, display headline, subheadline, introduction, byline; then
    the cover image (21:9) with caption and credit, or a typographic opening when no image is approved. D2.1:
    ``cover`` (guides: the photo full-bleed behind a mega headline, the introduction below as a dropcap standfirst)
    and ``stage`` (event articles and portraits: the photo beside a colour panel). Both fall back to a typographic
    colour band without an approved image."""
    level = level if level in ("h1", "h2", "h3") else "h1"
    label = article_label(article, label)
    if layout in ("cover", "stage"):
        image = article.get("image") if (article.get("image") or {}).get("url") else None
        headline = f'<{level} class="{fit(article["headline"])}">{e(article["headline"])}</{level}>'
        sub = f'<p class="ed-hero-subtitle">{e(article["subheadline"])}</p>' if article.get("subheadline") else ""
        top = (breadcrumbs(crumbs) if crumbs else "") + (f'<p class="ed-kicker">{e(label)}</p>' if label else "")
        if layout == "stage":
            classes = "ed-article-hero ed-article-hero--stage ed-stage" + ("" if image else " ed-hero--no-image")
            return (f'<header class="{classes}" data-component="article_hero" data-design="{DESIGN}"><div '
                    f'class="ed-stage-panel {TONE_CLASSES.get(tone, "ed-inverse")}"><div class="ed-hero-copy">{top}'
                    f'{headline}{sub}{intro(article.get("introduction") or "")}{story_meta(article)}{flags(article)}'
                    f'</div></div>{_stage_media(image)}</header>')
        photo = ""
        if image:
            credit = f'<span class="ed-credit">{e(image["attribution"])}</span>' if image.get("attribution") else ""
            photo = (f'<div class="ed-hero-media">{c.picture(image, sizes="hero", eager=True, use_hero=True)}</div>'
                     f"{credit}")
        band = "ed-inverse" if image else TONE_CLASSES.get(tone, "ed-inverse")
        standfirst = intro(article.get("introduction") or "", dropcap=True)
        return (f'<header class="ed-article-hero ed-article-hero--cover" data-component="article_hero" '
                f'data-design="{DESIGN}"><div class="ed-article-hero-band {band}'
                f'{"" if image else " ed-article-hero-band--typographic"}">'
                f'{photo}<div class="ed-container ed-article-hero-head">{top}{headline}{sub}{story_meta(article)}'
                f'{flags(article)}</div></div>'
                + (f'<div class="ed-container ed-article-hero-intro">{standfirst}</div>' if standfirst else "")
                + "</header>")
    cover = figure(article.get("image"), size="wide", ratio="panorama", eager=True)
    return (f'<header class="ed-article-hero{"" if cover else " ed-article-hero--no-image"}" data-component="article_hero"'
            f' data-design="{DESIGN}"><div class="ed-container ed-article-hero-head">{breadcrumbs(crumbs)}'
            + (f'<p class="ed-kicker">{e(label)}</p>' if label else "")
            + f'<{level} class="ed-display">{e(article["headline"])}</{level}>'
            + (f'<p class="ed-hero-subtitle">{e(article["subheadline"])}</p>' if article.get("subheadline") else "")
            + intro(article.get("introduction") or "") + story_meta(article) + flags(article) + "</div>"
            + (f'<div class="ed-container ed-article-hero-cover">{cover}</div>' if cover else "") + "</header>")


def _next(level: str) -> str:
    return {"h2": "h3", "h3": "h4"}.get(level, "h4")


def fact_box(title: str, rows: Sequence[tuple[str, str]], *, note: str = "", anchor: str = "",
             level: str = "h2") -> str:
    """Boxed facts beside or inside an article (values are escaped HTML fragments)."""
    body = facts(rows)
    if not body:
        return ""
    lv = _heading(level, "h2")
    ident = anchor or "ed-facts-" + re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40]
    return (f'<aside class="ed-fact-box ed-panel" aria-labelledby="{e(ident)}" data-component="fact_box">'
            f'<{lv} class="ed-label" id="{e(ident)}">{e(title)}</{lv}>{body}'
            + (f'<p class="ed-caption">{e(note)}</p>' if note else "") + "</aside>")


def event_practical(event: Mapping[str, Any], *, city: str = "", title: str = "Praktisk", note: str = "",
                    anchor: str = "ed-practical", level: str = "h2", official: bool = True) -> str:
    """The event page's practical box on an ink panel: when (long date and time), where (venue and the verified
    address), distance, and the actions: a verified ticket link as the accent button, the organiser's official
    page (https) as the second action or, without tickets, the accent one. No prices or availability, and nothing
    at all for missing data."""
    when = date_label(event, "long")
    venue = venue_info(event)
    rows = []
    town = (event.get("city") or "").strip()
    if town and not event.get("address") and town.casefold() != (city or "").casefold():
        rows.append(("By", e(town)))
    km = event.get("distance_km")
    if isinstance(km, (int, float)) and city:
        rows.append(("Afstand", f'{"under 1" if km < 1 else f"{km:.0f}"} km fra {e(city)}'))
    tickets = ticket_link(event) and button("Billetter", event["ticket_url"], "accent",
                                            external=event["ticket_url"].startswith("https://"))
    site = event.get("official_url") if official else None
    site_button = (button("Arrangørens side", site, "outline" if tickets else "accent", external=True)
                   if href_ok(site, external=True) else "")
    actions = f'<div class="ed-actions">{tickets}{site_button}</div>' if tickets or site_button else ""
    if not (when or venue or actions):
        return ""
    lv = _heading(level, "h2")
    return (f'<aside class="ed-practical ed-inverse" aria-labelledby="{e(anchor)}" data-component="practical">'
            f'<{lv} class="ed-label" id="{e(anchor)}">{e(title)}</{lv}>'
            + (f'<p class="ed-practical-when">{when}</p>' if when else "") + venue + facts(rows) + flags(event)
            + actions + (f'<p class="ed-caption">{e(note)}</p>' if note else "") + "</aside>")


def guide_list(stops: Sequence[Mapping[str, Any]], *, start: int = 1, city: str = "", level: str = "h2") -> str:
    """A guide's numbered stops (D2.1): a large accent numeral, a heading, plain text and, optionally, the event as
    a horizontal card. An ordered list, so the numbering is also semantic; ``start`` continues a guide that is
    interrupted by a quote or a band."""
    lv = _heading(level, "h2")
    items = []
    for number, stop in enumerate((s for s in stops if s.get("heading")), max(1, int(start))):
        text = f'<div class="ed-prose"><p>{e(stop["text"])}</p></div>' if stop.get("text") else ""
        card = event_card(stop["event"], "horizontal", city=city, level=_next(lv)) if stop.get("event") else ""
        items.append(f'<li class="ed-guide-stop"><p class="ed-guide-number" aria-hidden="true">{number:02d}</p>'
                     f'<div class="ed-guide-body"><{lv} class="ed-heading">{e(stop["heading"])}</{lv}>{text}{card}'
                     "</div></li>")
    if not items:
        return ""
    return f'<ol class="ed-guide" start="{max(1, int(start))}" data-component="guide_list">{"".join(items)}</ol>'


def related_articles(articles: Sequence[Mapping[str, Any]], *, title: str = "Læs også", variant: str = "text",
                     anchor: str = "ed-related-articles", level: str = "h2") -> str:
    if not articles:
        return ""
    variant = variant if variant in ("text", "standard", "compact") else "text"
    lv = _heading(level, "h2")
    cards = "".join(story_card(a, variant, level=_next(lv)) for a in articles[:3])
    return (f'<section class="ed-related" aria-labelledby="{e(anchor)}" data-component="related_articles">'
            f'{section_head(title, anchor=anchor, level=lv)}<div class="ed-grid ed-cards">{cards}</div></section>')


def related_events(events: Sequence[Mapping[str, Any]], *, title: str = "Relaterede events", variant: str = "standard",
                   city: str = "", anchor: str = "ed-related-events", level: str = "h2") -> str:
    if not events:
        return ""
    lv = _heading(level, "h2")
    cards = "".join(event_card(ev, variant, city=city, level=_next(lv)) for ev in events[:4])
    return (f'<section class="ed-related" aria-labelledby="{e(anchor)}" data-component="related_events">'
            f'{section_head(title, anchor=anchor, level=lv)}<div class="ed-grid ed-cards ed-cards--four">{cards}</div>'
            "</section>")


# -- discovery -------------------------------------------------------------------------------------------------------

def _category_href(name: str, base: str = "/events") -> str:
    return f"{base}?{urlencode({'category': name})}"


def category_tiles(items: Iterable[tuple[str, int]], *, images: Mapping[str, Mapping[str, Any]] | None = None,
                   base: str = "/events", active: str = "", layout: str = "tiles") -> str:
    """Categories from the database with counts, linking to the existing listing filter (?category=). ``layout``
    tiles (typographic tiles, optional images) or chips (D2.1: a compact row of chips with counts that scrolls
    sideways on phones, for filter bars)."""
    if layout == "chips":
        chips = "".join(
            f'<li><a class="ed-tag ed-chip" href="{e(_category_href(name, base))}"'
            f'{" aria-current=true" if name == active else ""}>{e(name)}<span class="ed-chip-count">{int(count)}'
            f'<span class="ed-sr-only"> {"event" if int(count) == 1 else "events"}</span></span></a></li>'
            for name, count in items if name)
        return f'<ul class="ed-chips" data-component="category_tiles">{chips}</ul>' if chips else ""
    tiles = []
    for name, count in items:
        if not name:
            continue
        img = (images or {}).get(name)
        visual = media({"image": img}, ratio="landscape") if img and img.get("url") else ""
        current = " aria-current=true" if name == active else ""
        tiles.append(f'<li><a class="ed-category-tile{" ed-category-tile--image" if visual else ""}" '
                     f'href="{e(_category_href(name, base))}"{current}>{visual}<span class="ed-category-name">{e(name)}'
                     f'</span><span class="ed-label">{int(count)} {"event" if int(count) == 1 else "events"}</span>'
                     "</a></li>")
    return (f'<ul class="ed-category-tiles" data-component="category_tiles">{"".join(tiles)}</ul>' if tiles else "")


def featured_categories(items: Sequence[tuple[str, int]], *, images: Mapping[str, Mapping[str, Any]] | None = None,
                        base: str = "/events") -> str:
    """The leading categories as an asymmetric composition: one large tile, up to three smaller ones. The name is
    set over the photo; a category without an approved image gets an ink or accent poster tile."""
    items = [(n, k) for n, k in items if n][:4]
    if not items:
        return ""
    out = []
    for i, (name, count) in enumerate(items):
        img = (images or {}).get(name)
        visual = media({"image": img, "category": name}, ratio="wide" if i == 0 else "landscape", label=name,
                       tone=TONES[i % len(TONES)])
        out.append(f'<li class="{"ed-featured-category--lead" if i == 0 else ""}"><a class="ed-featured-category" '
                   f'href="{e(_category_href(name, base))}">{visual}<span class="ed-featured-category-text ed-on-image">'
                   f'<span class="ed-category-name">{e(name)}</span><span class="ed-label">{int(count)} '
                   f'{"event" if int(count) == 1 else "events"}</span></span></a></li>')
    return f'<ul class="ed-featured-categories" data-component="featured_categories">{"".join(out)}</ul>'


def search_field(*, action: str = "/events", value: str = "", label: str = "Søg i events",
                 placeholder: str = "Kunstner, sted eller kategori", size: str = "large",
                 field_id: str = "ed-q") -> str:
    """GET search form for the existing listing search (?q=); works without JavaScript."""
    action = action if href_ok(action) else "/events"
    cls = "ed-search" + (" ed-search--inline" if size == "inline" else "")
    label_cls = "ed-sr-only" if size == "inline" else "ed-label"
    return (f'<form class="{cls}" action="{e(action)}" method="get" role="search" data-component="search">'
            f'<label class="{label_cls}" for="{e(field_id)}">{e(label)}</label><div class="ed-search-row">'
            f'<input class="ed-input" id="{e(field_id)}" type="search" name="q" value="{e(value)}" maxlength="100" '
            f'placeholder="{e(placeholder)}">{submit_button("Søg")}</div></form>')


def date_selection(active: str = "all", *, base: str = "/events", params: Mapping[str, str] | None = None) -> str:
    """Period links for the existing listing windows (?when=today|weekend|week|month)."""
    keep = {k: v for k, v in (params or {}).items() if k in ("q", "category", "sort") and v}
    links = []
    for key, text in data.WHEN.items():
        query = urlencode({**keep, **({"when": key} if key != "all" else {})})
        href = base + (f"?{query}" if query else "")
        links.append(f'<li><a class="ed-tag" href="{e(href)}"{" aria-current=page" if key == active else ""}>'
                     f"{e(text)}</a></li>")
    return (f'<nav class="ed-date-select" aria-label="Vælg periode" data-component="date_selection"><ul>'
            f'{"".join(links)}</ul></nav>')


def event_filters(*, categories: Sequence[tuple[str, int]] = (), category: str = "", q: str = "", when: str = "all",
                  sort: str = "date", action: str = "/events", search: bool = True, show_when: bool = True,
                  field_prefix: str = "ef", collapsed: bool = False, summary: str = "Flere filtre",
                  periods: bool = False) -> str:
    """The listing's filter form (search, category, period, sort) using the existing GET parameters and labels.
    ``collapsed`` (D2.1) folds it into a <details> element behind a button (works without JavaScript; opens by
    itself and shows a count when a filter or a sort order is active). ``periods`` puts the existing periods
    (``?when=``) first as chips and carries the chosen period in the form instead of a second period field."""
    p = e(field_prefix)
    fields = []
    if search:
        fields.append(f'<div class="ed-field ed-field--grow"><label class="ed-label" for="{p}-q">Søg</label>'
                      f'<input class="ed-input" id="{p}-q" type="search" name="q" value="{e(q)}" maxlength="100" '
                      'placeholder="Kunstner, sted eller kategori"></div>')
    if categories:
        options = "".join(f'<option value="{e(n)}"{" selected" if n == category else ""}>{e(n)} ({int(k)})</option>'
                          for n, k in categories if n)
        fields.append(f'<div class="ed-field"><label class="ed-label" for="{p}-c">Kategori</label><select '
                      f'class="ed-input" id="{p}-c" name="category"><option value="">Alle kategorier</option>{options}'
                      "</select></div>")
    if show_when and not periods:
        options = "".join(f'<option value="{k}"{" selected" if k == when else ""}>{e(v)}</option>'
                          for k, v in data.WHEN.items())
        fields.append(f'<div class="ed-field"><label class="ed-label" for="{p}-w">Hvornår</label><select '
                      f'class="ed-input" id="{p}-w" name="when">{options}</select></div>')
    options = "".join(f'<option value="{k}"{" selected" if k == sort else ""}>{e(v)}</option>'
                      for k, v in data.SORTS.items())
    fields.append(f'<div class="ed-field"><label class="ed-label" for="{p}-s">Sortér</label><select class="ed-input" '
                  f'id="{p}-s" name="sort">{options}</select></div>')
    # with period chips the chosen period travels with the form instead of a second period control
    keep = (f'<input type="hidden" name="when" value="{e(when)}">'
            if periods and when in data.WHEN and when != "all" else "")
    action = action if href_ok(action) else "/events"
    form = (f'<form class="ed-filters" action="{e(action)}" method="get" data-component="filters">{"".join(fields)}'
            f'{keep}<div class="ed-filters-actions">{submit_button("Vis events")}{link("Nulstil", action)}</div></form>')
    keep_params = {"q": q, "category": category, "sort": sort if sort != "date" else ""}
    chips = date_selection(when, base=action, params=keep_params) if periods else ""
    body = f'<div class="ed-filters-panel">{chips}{form}</div>' if periods else form
    if not collapsed:
        return body
    count = sum((bool(q), bool(category), bool(when and when != "all"), bool(sort and sort != "date")))
    badge = (f' <span class="ed-filters-count">{count}<span class="ed-sr-only"> aktive</span></span>' if count else "")
    return (f'<details class="ed-filters-more"{" open" if count else ""}><summary>{e(summary)}{badge}</summary>{body}'
            "</details>")


def location_info(event: Mapping[str, Any], *, city: str = "") -> str:
    """Practical location facts: venue, verified address or town, distance from the site's centre."""
    rows = [("Sted", e(event.get("venue") or ""))]
    if event.get("address"):
        town = f"{event.get('postal_code') or ''} {event.get('city') or ''}".strip()
        rows.append(("Adresse", e(", ".join(x for x in (event["address"], town) if x))))
    elif event.get("city"):
        rows.append(("By", e(event["city"])))
    km = event.get("distance_km")
    if isinstance(km, (int, float)) and city:
        rows.append(("Afstand", f'{"under 1" if km < 1 else f"{km:.0f}"} km fra {e(city)}'))
    body = facts(rows)
    return f'<div class="ed-location" data-component="location">{body}</div>' if body else ""


def _by_day(events: Sequence[Mapping[str, Any]]) -> list[tuple[date, list[Mapping[str, Any]]]]:
    groups: dict[date, list[Mapping[str, Any]]] = {}
    for ev in events:
        d = _day(_stamp(ev))
        if d:
            groups.setdefault(d, []).append(ev)
    return sorted(groups.items())


def day_name(d: date, today: date | None = None) -> str:
    """"I dag" and "I morgen" relative to ``today``, otherwise the weekday."""
    if today is not None and d == today:
        return "I dag"
    if today is not None and d == today + timedelta(days=1):
        return "I morgen"
    return c.WEEKDAYS[d.weekday()].capitalize()


def collection(title: str, events: Sequence[Mapping[str, Any]], *, kicker: str = "", intro_text: str = "",
               layout: str = "grid", more_link: tuple[str, str] | None = None, city: str = "", anchor: str = "",
               empty_text: str = "", level: str = "h2", card: str = "", size: str = "default",
               today: date | None = None, inserts: Sequence[str] = (), insert_every: int = 3) -> str:
    """A named group of events: grid (three standard cards per row), rail (horizontal scroll, no JavaScript),
    rows (calendar list), mosaic (one feature and compact cards) and, from D2.1, spotlight (a large landscape
    poster, one tall poster beside it and up to four briefs below), agenda (rows with the start time under day
    headings that stick on desktop, for long listings) and days (a column per day with a large day name, for
    weekends; stacked on phones, columns that scroll sideways from breakpoint.sm). ``card`` chooses the card of a
    grid or rail (e.g. poster), ``size`` the section heading's size, ``today`` names today and tomorrow in day
    headings. ``inserts`` (agenda; escaped HTML such as ad slots) are placed one at a time after every
    ``insert_every`` days, never after the last day. Empty: an empty state or nothing."""
    layout = layout if layout in COLLECTION_LAYOUTS else "grid"
    lv = _heading(level, "h2")
    card_level = _next(lv)
    anchor = anchor or "ed-col-" + re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40]
    if not events:
        if not empty_text:
            return ""
        body = empty_state(empty_text)
    elif layout == "rail":
        variant = card if card in EVENT_VARIANTS else "portrait"
        cards = "".join(f"<li>{event_card(ev, variant, city=city, level=card_level)}</li>" for ev in events)
        body = (f'<div class="ed-rail{" ed-rail--posters" if variant == "poster" else ""}" role="region" '
                f'aria-label="{e(title)}" tabindex="0"><ul>{cards}</ul></div>')
    elif layout == "rows":
        body = f'<div class="ed-rows">{"".join(event_card(ev, "row", city=city, level=card_level) for ev in events)}</div>'
    elif layout == "mosaic":
        side = "".join(event_card(ev, "compact", level=card_level) for ev in events[1:5])
        body = (f'<div class="ed-grid ed-split"><div class="ed-split-main">'
                f'{event_card(events[0], "feature", city=city, level=card_level)}</div>'
                + (f'<div class="ed-split-aside ed-stack">{side}</div>' if side else "") + "</div>")
    elif layout == "spotlight":
        side = event_card(events[1], "poster", city=city, level=card_level) if len(events) > 1 else ""
        rest = "".join(f"<li>{event_card(ev, 'brief', city=city, level=card_level)}</li>" for ev in events[2:6])
        body = (f'<div class="ed-spotlight{"" if side else " ed-spotlight--single"}"><div class="ed-spotlight-lead">'
                f'{event_card(events[0], "poster", city=city, level=card_level, eager=True)}</div>'
                + (f'<div class="ed-spotlight-side">{side}</div>' if side else "")
                + (f'<ul class="ed-spotlight-more" role="list">{rest}</ul>' if rest else "") + "</div>")
    elif layout in ("agenda", "days"):
        days = []
        for d, group in _by_day(events):
            ident = f"{anchor}-{d.isoformat()}"
            rows = "".join(event_card(ev, "row", city=city, level=_next(card_level), column="time") for ev in group)
            count = f'{len(group)} {"event" if len(group) == 1 else "events"}'
            month = c.MONTHS[d.month - 1]
            if layout == "agenda":
                # Text order reads "Fredag 20. november"; the CSS sets the day numeral large beside the weekday.
                days.append(f'<section class="ed-agenda-day" aria-labelledby="{e(ident)}"><div class="ed-agenda-head">'
                            f'<{card_level} class="ed-agenda-date" id="{e(ident)}"><span class="ed-agenda-weekday">'
                            f'{e(day_name(d, today))}</span> <span class="ed-agenda-num">{d.day}.</span> '
                            f'<span class="ed-agenda-full">{e(month)}</span></{card_level}><p class="ed-label">{count}'
                            f'</p></div><div class="ed-rows">{rows}</div></section>')
            else:
                days.append(f'<section class="ed-day" aria-labelledby="{e(ident)}"><{card_level} class="ed-day-head" '
                            f'id="{e(ident)}"><span class="ed-day-name">{e(day_name(d, today))}</span> <span '
                            f'class="ed-label">{d.day}. {e(month[:3])}. · {count}</span></{card_level}>'
                            f'<div class="ed-rows">{rows}</div></section>')
        if layout == "agenda" and inserts and insert_every > 0:
            pending = [x for x in inserts if x]
            mixed = []
            for i, day_html in enumerate(days, 1):
                mixed.append(day_html)
                if pending and i % insert_every == 0 and i < len(days):
                    mixed.append(f'<div class="ed-agenda-insert">{pending.pop(0)}</div>')
            days = mixed
        body = (f'<div class="ed-agenda">{"".join(days)}</div>' if layout == "agenda" else
                f'<div class="ed-days" role="region" aria-label="{e(title)}" tabindex="0">{"".join(days)}</div>')
    else:
        variant = card if card in EVENT_VARIANTS else "standard"
        body = (f'<div class="ed-grid ed-cards">'
                f'{"".join(event_card(ev, variant, city=city, level=card_level) for ev in events)}</div>')
    return (f'<section class="ed-collection ed-collection--{layout}" aria-labelledby="{e(anchor)}" '
            f'data-component="collection">'
            f'{section_head(title, kicker=kicker, intro=intro_text, more_link=more_link, anchor=anchor, level=lv, size=size)}'
            f"{body}</section>")
