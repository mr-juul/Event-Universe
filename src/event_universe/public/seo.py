"""SEO and GEO metadata: titles, descriptions, canonical and Open Graph tags, Schema.org JSON-LD, sitemap and
robots.txt. Canonical URLs are always built from the site's registered domain, never from the request's Host
header. Structured data contains only verified fields (see data.py)."""
from __future__ import annotations

import json
from typing import Any, Iterable, Mapping
from xml.sax.saxutils import escape as xml_escape

from .components import e


def base_url(domain: str) -> str:
    return f"https://{domain}"


def clip(text: str, limit: int = 158) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def json_ld(data: Mapping[str, Any]) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    raw = raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f'<script type="application/ld+json">{raw}</script>'


def absolute(domain: str, url: str) -> str:
    """Locally served media (/media/...) becomes an absolute URL on the site's own domain."""
    return base_url(domain) + url if url.startswith("/") else url


def head(*, title: str, description: str, canonical: str, site_name: str, og_type: str = "website",
         image: str | None = None, noindex: bool, stylesheets: Iterable[str], icon: str, theme_color: str,
         structured: Iterable[Mapping[str, Any]] = (), robots: str | None = None, twitter_site: str = "") -> str:
    """``noindex`` (Shadow Mode, preview, staging) wins; otherwise ``robots`` is the site's own directive from SEO &
    Metadata (None = index, follow, no tag)."""
    parts = ['<meta charset="utf-8">', '<meta name="viewport" content="width=device-width, initial-scale=1">',
             f"<title>{e(title)}</title>", f'<meta name="description" content="{e(clip(description))}">',
             f'<link rel="canonical" href="{e(canonical)}">',
             f'<meta property="og:title" content="{e(title)}">',
             f'<meta property="og:description" content="{e(clip(description, 200))}">',
             f'<meta property="og:url" content="{e(canonical)}">', f'<meta property="og:type" content="{e(og_type)}">',
             f'<meta property="og:site_name" content="{e(site_name)}">', '<meta property="og:locale" content="da_DK">',
             '<meta name="twitter:card" content="summary_large_image">',
             f'<meta name="theme-color" content="{e(theme_color)}">', f'<link rel="icon" href="{e(icon)}">']
    if twitter_site:
        parts.append(f'<meta name="twitter:site" content="{e(twitter_site)}">')
    if image:
        parts.append(f'<meta property="og:image" content="{e(image)}">')
    if noindex:
        parts.append('<meta name="robots" content="noindex, nofollow">')
    elif robots:
        parts.append(f'<meta name="robots" content="{e(robots)}">')
    parts += [f'<link rel="stylesheet" href="{e(href)}">' for href in stylesheets]
    parts += [json_ld(item) for item in structured]
    return "".join(parts)


def website_schema(site, *, search: bool) -> dict:
    data: dict[str, Any] = {"@context": "https://schema.org", "@type": "WebSite", "name": site.name or site.domain,
                            "url": base_url(site.domain) + "/", "inLanguage": "da-DK"}
    if search:
        data["potentialAction"] = {"@type": "SearchAction",
                                   "target": base_url(site.domain) + "/events?q={search_term_string}",
                                   "query-input": "required name=search_term_string"}
    return data


def event_schema(event: Mapping[str, Any], site) -> dict:
    """Only verified fields: no price, availability or offers; a time only if confirmed; an address only if
    verified; an image only with approved rights."""
    place: dict[str, Any] = {"@type": "Place", "name": event["venue"] or event["city"] or site.city}
    if event["address"]:
        place["address"] = {"@type": "PostalAddress", "streetAddress": event["address"],
                            "addressLocality": event["city"], "addressCountry": "DK"}
        if event["postal_code"]:
            place["address"]["postalCode"] = event["postal_code"]
    data: dict[str, Any] = {
        "@context": "https://schema.org", "@type": "Event", "name": event["title"],
        "startDate": event["start"] if event["time_known"] else event["start_date"],
        "eventStatus": "https://schema.org/EventCancelled" if event["cancelled"] else
        "https://schema.org/EventScheduled",
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode", "location": place,
        "url": base_url(site.domain) + event["url"]}
    if event["end"]:
        data["endDate"] = event["end"]
    if event["description"]:
        data["description"] = clip(event["description"], 300)
    if event["image"]:
        data["image"] = [absolute(site.domain, event["image"]["url"])]
    if event["official_url"]:
        data["sameAs"] = event["official_url"]
    return data


def article_schema(article: Mapping[str, Any], site) -> dict:
    data: dict[str, Any] = {
        "@context": "https://schema.org", "@type": "Article", "headline": article["headline"][:110],
        "description": clip(article["description"], 300), "inLanguage": "da-DK",
        "mainEntityOfPage": base_url(site.domain) + article["url"],
        "publisher": {"@type": "Organization", "name": site.name or site.domain, "url": base_url(site.domain) + "/"}}
    if article["approved_at"]:
        data["datePublished"] = article["approved_at"]
    if article["modified_at"]:
        data["dateModified"] = article["modified_at"]
    if article["image"]:
        data["image"] = [absolute(site.domain, article["image"]["url"])]
    return data


def organization_schema(site, *, description: str = "", email: str = "", same_as: Iterable[str] = (),
                        logo: str = "") -> dict:
    """The publisher behind the site, from Brand & Identity (only values that are set; nothing inferred)."""
    data: dict[str, Any] = {"@context": "https://schema.org", "@type": "Organization", "name": site.name or site.domain,
                            "url": base_url(site.domain) + "/"}
    if description:
        data["description"] = clip(description, 300)
    if email:
        data["email"] = email
    if logo:
        data["logo"] = logo
    links = [u for u in same_as if u.startswith("https://")]
    if links:
        data["sameAs"] = links
    return data


def breadcrumb_schema(site, items: Iterable[tuple[str, str]]) -> dict:
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": name, "item": base_url(site.domain) + href}
        for i, (name, href) in enumerate(items)]}


def sitemap(domain: str, entries: Iterable[tuple[str, str | None]]) -> str:
    """Only paths of this site; the domain is the site's registered domain."""
    rows = []
    for path, lastmod in entries:
        if not path.startswith("/") or path.startswith("//"):
            continue
        rows.append(f"<url><loc>{xml_escape(base_url(domain) + path)}</loc>"
                    + (f"<lastmod>{xml_escape(lastmod[:10])}</lastmod>" if lastmod else "") + "</url>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(rows) + "</urlset>\n")


def robots(domain: str, *, indexable: bool) -> str:
    """The engine's original file (kept for callers); the engine now builds robots.txt from the central rules in
    ``site_management.public_files.robots_txt``, which gives the same output with the default rules."""
    rules = "Allow: /\n" if indexable else "# Shadow Mode: nothing is published yet, so nothing may be indexed.\nDisallow: /\n"
    return f"User-agent: *\n{rules}Disallow: /_preview\nSitemap: {base_url(domain)}/sitemap.xml\n"
