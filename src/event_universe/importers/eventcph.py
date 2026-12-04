"""Import of the current EventCPH website (https://eventcph.dk) into Event Universe.

Reads only public pages (calendar, sitemap, articles, the about, contact and privacy pages, ads.txt and the ad
setup) and moves them into the platform:

- calendar entries become events from the source ``eventcph-site`` (placed on sites by town like any other event);
- articles become approved articles linked to their events, with their sources and, when the credit names a
  Creative Commons licence, their image (stored locally with licence and attribution);
- the published legal texts become *drafts* of the site's legal configuration, word for word. Nothing legal is
  activated here: the owner reads and approves them in the go-live guide;
- the contact e-mail is set in the site settings and the AdSense setup is drafted (approval needed as well).

The import is idempotent (``import_links`` remembers what came from where) and refuses to run against a website
that is already served by Event Universe, so it can never import its own pages after the domain has moved."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any, Callable, Iterable
from urllib.parse import urljoin, urlparse

from .. import audit
from ..db import iso, transaction, utc_now
from ..events import EventError, EventStore, SourceEvent
from ..sources.base import local_start

BASE_URL = "https://eventcph.dk"
IMPORTER = "eventcph-site"
SOURCE_ID = "eventcph-site"
ACTOR = "import:eventcph"
USER_AGENT = "EventUniverse-Import/1.0 (website owner's own migration)"
MAX_BYTES = 3_000_000
MAX_ARTICLES = 400
MAX_EVENT_LINKS = 12

LEGAL_PAGES = {"privacy": "/privatliv.html", "about": "/om.html", "contact": "/kontakt.html"}
INTRO_HEADINGS = {"privacy": "Dataansvarlig og kontakt", "about": "Om os", "contact": "Kontakt"}
# The cookie page reuses the privacy policy's own sections about cookies and consent, word for word.
COOKIE_SECTIONS = ("cookies", "samtykke")
# Old addresses of the static site and where they live now.
STATIC_REDIRECTS = {"/index.html": "/", "/kalender.html": "/events", "/nyheder.html": "/articles",
                    "/privatliv.html": "/privatlivspolitik", "/om.html": "/om-os", "/kontakt.html": "/kontakt"}
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,150}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PUBLISHER = re.compile(r"\bpub-(\d{16})\b")


class EventCPHImportError(ValueError):
    pass


# -- a small, forgiving HTML tree (stdlib only) ------------------------------------------------------------------------

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None, parent: "Node | None" = None):
        self.tag, self.attrs, self.children, self.parent = tag, attrs or {}, [], parent

    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def iter(self) -> Iterable["Node"]:
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.iter()

    def find_all(self, tag: str | None = None, cls: str | None = None, **attrs: str) -> list["Node"]:
        return [n for n in self.iter() if (tag is None or n.tag == tag) and (cls is None or cls in n.classes())
                and all(n.attrs.get(k.replace("_", "-")) == v for k, v in attrs.items())]

    def find(self, tag: str | None = None, cls: str | None = None, **attrs: str) -> "Node | None":
        found = self.find_all(tag, cls, **attrs)
        return found[0] if found else None

    def elements(self) -> list["Node"]:
        return [c for c in self.children if isinstance(c, Node)]


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.current = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: v or "" for k, v in attrs}, self.current)
        self.current.children.append(node)
        if tag not in _VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.current.children.append(Node(tag, {k: v or "" for k, v in attrs}, self.current))

    def handle_endtag(self, tag):
        node = self.current
        while node is not None and node.tag != tag:
            node = node.parent
        if node is not None and node.parent is not None:
            self.current = node.parent

    def handle_data(self, data):
        if self.current.tag not in ("script", "style"):
            self.current.children.append(data)


def parse_html(html: str) -> Node:
    builder = _Builder()
    builder.feed(html)
    builder.close()
    return builder.root


def decode_cf_email(hexstr: str) -> str:
    """Cloudflare's e-mail obfuscation: the first byte is the XOR key for the rest."""
    try:
        raw = bytes.fromhex(hexstr)
    except ValueError:
        return ""
    if len(raw) < 2:
        return ""
    return bytes(b ^ raw[0] for b in raw[1:]).decode("utf-8", "replace")


def _is_external(href: str) -> bool:
    return href.startswith(("https://", "http://"))


def inline_text(node: Node | str, *, links: bool = False) -> str:
    """Visible text of an inline fragment. ``links`` keeps the address of external links as "text (https://...)"
    so a link in a legal text is not lost; protected e-mail addresses are decoded."""
    if isinstance(node, str):
        return node
    if node.tag == "br":
        return "\n"
    if "__cf_email__" in node.classes():
        return decode_cf_email(node.attrs.get("data-cfemail", ""))
    if node.tag in ("script", "style", "button", "noscript"):
        return ""
    inner = "".join(inline_text(c, links=links) for c in node.children)
    href = node.attrs.get("href", "")
    if links and node.tag == "a" and _is_external(href):
        label = " ".join(inner.split())
        return f"{label} ({href})" if label and href not in label else href
    return inner


def clean(value: str) -> str:
    return " ".join((value or "").split())


def block_text(node: Node) -> str:
    """A paragraph or list as plain text in the legal editor format: lines starting with "- " form a list."""
    if node.tag in ("ul", "ol"):
        return "\n".join("- " + _tidy(inline_text(li, links=True)) for li in node.find_all("li")
                         if _tidy(inline_text(li, links=True)))
    return _tidy(inline_text(node, links=True))


def _tidy(value: str) -> str:
    """Whitespace collapsed; the old site's "opens in a new tab" hints and arrow glyphs left out."""
    return clean(value.replace("(åbner i ny fane)", "").replace("↗", ""))


def blocks(node: Node) -> Iterable[Node]:
    """The content blocks of a text column: wrappers (section, article, div) are opened, hidden markers skipped."""
    for el in node.elements():
        if "hidden" in el.attrs or el.tag in ("script", "style", "button", "noscript"):
            continue
        if el.tag in ("section", "article", "div"):
            yield from blocks(el)
        else:
            yield el


def heading_text(node: Node) -> str:
    return clean(inline_text(node).replace("\n", " "))


# -- fetching ----------------------------------------------------------------------------------------------------------

Fetch = Callable[[str], bytes]


def http_fetcher(base_url: str = BASE_URL, *, delay: float = 0.3, timeout: float = 20.0) -> Fetch:
    """GET a path of the website politely (one request at a time, a short pause, a size cap)."""
    base = base_url.rstrip("/")

    def fetch(path: str) -> bytes:
        url = path if _is_external(path) else base + path
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https host
                data = response.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise EventCPHImportError(f"{url}: HTTP {exc.code}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise EventCPHImportError(f"{url}: {exc}") from None
        if len(data) > MAX_BYTES:
            raise EventCPHImportError(f"{url}: larger than {MAX_BYTES} bytes")
        if delay:
            time.sleep(delay)
        return data

    return fetch


# -- parsing -----------------------------------------------------------------------------------------------------------

@dataclass
class CalendarEntry:
    slug: str
    title: str
    start: str
    end: str
    venue: str
    city: str
    category: str
    href: str


@dataclass
class Article:
    slug: str
    path: str
    headline: str
    kicker: str
    description: str
    lead: str
    sections: list[dict]
    sources: list[dict]
    linked_slugs: list[str]
    image: dict | None
    canonical: str
    sha256: str


@dataclass
class LegalPage:
    page: str
    sections: list[dict]
    updated: str
    variables: dict[str, str]
    emails: list[str]
    sha256: str


def is_universe_page(html: str) -> bool:
    """Pages rendered by Event Universe carry design-system markers that the static EventCPH site never had."""
    return 'data-component="' in html and 'data-design="' in html


_TOP_PAGES = {"index", "kalender", "nyheder", "om", "kontakt", "privatliv"}


def _slug_from_href(href: str) -> str | None:
    """The article slug of a link to an article page ("artikler/x.html", "/artikler/x.html" or, from another
    article, "x.html"); None for the site's top pages and anything else."""
    if _is_external(href) and urlparse(href).hostname not in ("eventcph.dk", "www.eventcph.dk"):
        return None
    path = urlparse(href).path
    folder, _, name = path.rpartition("/")
    if not name.endswith(".html") or folder.strip("./") not in ("", "artikler"):
        return None
    slug = name[:-5]
    return slug if _SLUG.match(slug) and slug not in _TOP_PAGES else None


def split_venue(text: str) -> tuple[str, str]:
    """"Venue, City" → (venue, city); the city is the last comma part."""
    parts = [p.strip() for p in clean(text).split(",") if p.strip()]
    if len(parts) >= 2:
        return ", ".join(parts[:-1]), parts[-1]
    return (parts[0], "") if parts else ("", "")


def parse_calendar(html: str) -> list[CalendarEntry]:
    root = parse_html(html)
    out: list[CalendarEntry] = []
    for section in root.find_all("section", "calendar-category"):
        h2 = section.find("h2")
        category = heading_text(h2) if h2 else section.attrs.get("id", "")
        for li in section.find_all("li"):
            start, end = li.attrs.get("data-event-start", ""), li.attrs.get("data-event-end", "")
            if not _DATE.match(start):
                continue
            link = li.find("a")
            if link is None:
                continue
            slug = _slug_from_href(link.attrs.get("href", ""))
            title = heading_text(link)
            location = li.find("span", "calendar-location")
            venue_text = ""
            if location is not None:
                venue_text = clean("".join(inline_text(c) for c in location.children
                                           if not (isinstance(c, Node) and "calendar-location-label" in c.classes())))
            venue, city = split_venue(venue_text)
            if slug and title:
                out.append(CalendarEntry(slug, title, start, end if _DATE.match(end) else start, venue, city,
                                         category, link.attrs.get("href", "")))
    return out


def parse_sitemap(xml: str) -> list[str]:
    """Paths of the article pages listed in sitemap.xml."""
    paths = []
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        path = urlparse(loc).path
        if path.startswith("/artikler/") and path.endswith(".html") and _slug_from_href(path):
            paths.append(path)
    return list(dict.fromkeys(paths))


def _meta(root: Node, name: str) -> str:
    for meta in root.find_all("meta"):
        if meta.attrs.get("name") == name or meta.attrs.get("property") == name:
            return clean(meta.attrs.get("content", ""))
    return ""


def _figure(fig: Node, page_url: str) -> dict | None:
    img = fig.find("img")
    if img is None or not img.attrs.get("src"):
        return None
    credit = fig.find("span", "article-figure__credit")
    caption_node = fig.find("figcaption")
    caption = ""
    if caption_node is not None:
        caption = clean("".join(inline_text(c) for c in caption_node.children
                                if not (isinstance(c, Node) and "article-figure__credit" in c.classes())))
    license_url = license_name = evidence = ""
    for a in (credit.find_all("a") if credit else []):
        href = a.attrs.get("href", "")
        if "creativecommons.org/" in href:
            license_url, license_name = href, heading_text(a)
        elif _is_external(href) and not evidence:
            evidence = href
    return {"url": urljoin(page_url, img.attrs["src"]), "alt": clean(img.attrs.get("alt", "")), "caption": caption,
            "credit": heading_text(credit) if credit else "", "license_url": license_url,
            "license_name": license_name, "evidence": evidence}


def parse_article(html: str, path: str, base_url: str = BASE_URL) -> Article | None:
    root = parse_html(html)
    main = root.find("main")
    if main is None:
        return None
    h1 = main.find("h1")
    prose = main.find("div", "prose")
    if h1 is None or prose is None:
        return None
    page_url = base_url.rstrip("/") + path
    eyebrow = main.find("p", "eyebrow")
    lead = ""
    image = None
    sections: list[dict] = []
    sources: list[dict] = []
    linked: list[str] = []
    current: dict | None = None
    in_sources = False
    for node in blocks(prose):
        for a in node.find_all("a") + ([node] if node.tag == "a" else []):
            slug = _slug_from_href(a.attrs.get("href", "")) if not _is_external(a.attrs.get("href", "")) else None
            if slug and slug not in linked:
                linked.append(slug)
        classes = node.classes()
        if "article-byline" in classes:
            continue
        if "lead" in classes and not lead:
            lead = clean(inline_text(node))
            continue
        if node.tag == "figure":
            if image is None:
                image = _figure(node, page_url)
            continue
        if node.tag in ("h2", "h3"):
            heading = heading_text(node)
            in_sources = heading.lower() in ("læs mere", "kilder")
            if not in_sources:
                current = {"heading": heading, "text": ""}
                sections.append(current)
            continue
        if node.tag not in ("p", "ul", "ol", "blockquote"):
            continue
        text = block_text(node)
        if text.startswith("Kommercielle forhold:"):
            sections.append({"heading": "Kommercielle forhold", "text": text.split(":", 1)[1].strip()})
            current, in_sources = None, False
            continue
        if in_sources:
            for a in node.find_all("a"):
                if _is_external(a.attrs.get("href", "")):
                    sources.append({"url": a.attrs["href"], "title": heading_text(a)})
            continue
        if not text:
            continue
        if current is None:
            current = {"heading": "", "text": ""}
            sections.append(current)
        current["text"] = (current["text"] + "\n\n" + text).strip()
    sections = [s for s in sections if s["text"]]
    headline = heading_text(h1)
    slug = path.rsplit("/", 1)[-1][:-5]
    digest = hashlib.sha256(json.dumps([headline, lead, sections, sources, image], sort_keys=True,
                                       ensure_ascii=False).encode()).hexdigest()
    return Article(slug=slug, path=path, headline=headline, kicker=clean(eyebrow and heading_text(eyebrow) or ""),
                   description=_meta(root, "description") or lead, lead=lead, sections=sections, sources=sources,
                   linked_slugs=[s for s in linked if s != slug], image=image,
                   canonical=_meta(root, "og:url") or page_url, sha256=digest)


def _section_id(heading: str, seen: set[str]) -> str:
    from ..site_management.legal import slugify
    base = slugify(heading)
    sid, n = base, 1
    while sid in seen:
        n += 1
        sid = f"{base}-{n}"[:40]
    seen.add(sid)
    return sid


def parse_legal(html: str, page: str) -> LegalPage | None:
    """A legal or information page as template sections (heading + text), word for word. The text before the
    first heading becomes an introductory section; the variables found on the privacy page (controller, CVR,
    e-mail) are returned so the owner does not have to type them again."""
    root = parse_html(html)
    main = root.find("main")
    prose = main.find("div", "prose") if main else None
    if prose is None:
        return None
    parts: list[tuple[str, str]] = []  # ("h", heading) or ("t", text)
    for node in blocks(prose):
        if node.tag in ("h2", "h3"):
            parts.append(("h", heading_text(node)))
        elif node.tag in ("p", "ul", "ol") and block_text(node) and node.attrs.get("role") != "status":
            parts.append(("t", block_text(node)))
    sections: list[dict] = []
    seen: set[str] = set()
    current = None
    for kind, value in parts:
        if kind == "h":
            current = {"id": _section_id(value, seen), "heading": value[:120], "text": ""}
            sections.append(current)
            continue
        if current is None:
            heading = INTRO_HEADINGS.get(page, "Om siden")
            current = {"id": _section_id(heading, seen), "heading": heading, "text": ""}
            sections.append(current)
        current["text"] = (current["text"] + "\n\n" + value).strip()
    sections = [s for s in sections if s["text"]]
    emails = []
    for span in prose.find_all("span", "__cf_email__"):
        address = decode_cf_email(span.attrs.get("data-cfemail", ""))
        if address and address not in emails:
            emails.append(address)
    text_all = "\n".join(s["text"] for s in sections)
    variables: dict[str, str] = {}
    match = re.search(r"Dataansvarlig:\s*([^,\n.]+(?:\.[a-z]{2,})?)", text_all)
    if match:
        variables["company_name"] = variables["controller_name"] = clean(match.group(1))
    match = re.search(r"CVR:?\s*(\d{8})", text_all)
    if match:
        variables["company_cvr"] = match.group(1)
    if emails and page == "privacy":
        variables["controller_email"] = emails[0]
    updated = ""
    stamp = prose.find("time")
    if stamp is not None and _DATE.match(stamp.attrs.get("datetime", "")):
        updated = stamp.attrs["datetime"]
    digest = hashlib.sha256(json.dumps(sections, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return LegalPage(page, sections, updated, variables, emails, digest)


def cookie_sections(privacy: LegalPage) -> list[dict]:
    return [s for s in privacy.sections if any(word in s["heading"].lower() for word in COOKIE_SECTIONS)]


def parse_ads(ads_txt: str, ads_js: str) -> dict:
    """The AdSense account and slots the site uses (public identifiers only)."""
    publisher = ""
    for line in ads_txt.splitlines():
        parts = [p.strip() for p in line.split("#", 1)[0].split(",")]
        if len(parts) >= 3 and parts[0].lower() == "google.com" and _PUBLISHER.search(parts[1]):
            publisher = "pub-" + _PUBLISHER.search(parts[1]).group(1)
            break
    if not publisher:
        match = _PUBLISHER.search(ads_js)
        publisher = "pub-" + match.group(1) if match else ""
    slots = {}
    for key, name in (("inArticleSlot", "slot_inline"), ("displaySlot", "slot_display")):
        match = re.search(key + r"\s*[:=]\s*[\"'](\d{6,12})[\"']", ads_js)
        if match:
            slots[name] = match.group(1)
    return {"publisher_id": publisher, "identifiers": slots}


# -- the import --------------------------------------------------------------------------------------------------------

@dataclass
class ImportReport:
    events: dict[str, int] = field(default_factory=dict)
    articles: dict[str, int] = field(default_factory=dict)
    images: dict[str, int] = field(default_factory=dict)
    legal_pages: list[str] = field(default_factory=list)
    drafts: list[int] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    placement: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    not_shown: list[str] = field(default_factory=list)

    def count(self, bucket: dict[str, int], key: str) -> None:
        bucket[key] = bucket.get(key, 0) + 1

    def as_dict(self) -> dict:
        return {"events": self.events, "articles": self.articles, "images": self.images,
                "legal_pages": self.legal_pages, "drafts": self.drafts, "settings": self.settings,
                "placement": self.placement, "problems": self.problems[:50], "not_shown": self.not_shown[:100]}


class EventCPHImporter:
    def __init__(self, conn: sqlite3.Connection, site_id: str, *, fetch: Fetch, base_url: str = BASE_URL,
                 media_store=None, clock: Callable[[], datetime] = utc_now):
        self.conn, self.site_id, self.fetch, self.clock = conn, site_id, fetch, clock
        self.base_url = base_url.rstrip("/")
        self.media_store = media_store
        self.store = EventStore(conn)
        if conn.execute("SELECT 1 FROM sites WHERE site_id = ?", (site_id,)).fetchone() is None:
            raise EventCPHImportError(f"unknown site {site_id}")

    def _text(self, path: str) -> str:
        return self.fetch(path).decode("utf-8", "replace")

    def run(self, *, articles: bool = True, legal: bool = True, images: bool = True) -> ImportReport:
        report = ImportReport()
        calendar_html = self._text("/kalender.html")
        if is_universe_page(calendar_html):
            raise EventCPHImportError(
                "the website already runs on Event Universe; there is nothing left to import from it")
        entries = parse_calendar(calendar_html)
        if not entries:
            raise EventCPHImportError("no events found in the calendar; the page layout may have changed")
        self._pages: dict[str, Article | None | EventCPHImportError] = {}
        official = self._official_pages(entries) if articles else {}
        events_by_slug = self._import_events(entries, report, official)
        self._place(report)
        if articles:
            self._import_articles(events_by_slug, report, images=images)
        if legal:
            self._import_legal_and_settings(report)
        audit.record(self.conn, ACTOR, "import.eventcph", "site", self.site_id, report.as_dict(), self.clock())
        self.conn.commit()
        return report

    # -- events ----------------------------------------------------------------------------------------------------
    def _article(self, path: str) -> Article | None:
        """An article page, fetched once per import. Raises EventCPHImportError when it cannot be fetched."""
        if path not in self._pages:
            try:
                self._pages[path] = parse_article(self._text(path), path, self.base_url)
            except EventCPHImportError as exc:
                self._pages[path] = exc
        hit = self._pages[path]
        if isinstance(hit, EventCPHImportError):
            raise hit
        return hit

    def _official_pages(self, entries: list[CalendarEntry]) -> dict[str, str]:
        """The organiser's page for every calendar entry that has its own article: the first source under "Læs mere"
        that is not eventcph.dk itself. The research agent reads it to verify title and date on its own; articles
        that cover several events (weekend round-ups) give no single official page."""
        per_slug: dict[str, int] = {}
        for e in {(e.slug, e.start, e.end) for e in entries}:
            per_slug[e[0]] = per_slug.get(e[0], 0) + 1
        out = {}
        for slug, count in per_slug.items():
            if count != 1:
                continue
            try:
                art = self._article(f"/artikler/{slug}.html")
            except EventCPHImportError:
                continue
            for src in (art.sources if art else []):
                host = (urlparse(src["url"]).hostname or "").lower()
                if src["url"].startswith("https://") and host and not host.endswith("eventcph.dk"):
                    out[slug] = src["url"]
                    break
        return out

    def _import_events(self, entries: list[CalendarEntry], report: ImportReport,
                       official: dict[str, str] | None = None) -> dict[str, list[str]]:
        official = official or {}
        now = self.clock()
        self.store.register_source(SOURCE_ID, "EventCPH (eventcph.dk)", "news", base_url=self.base_url + "/",
                                   trust_rank=70, now=now)
        by_slug: dict[str, list[str]] = {}
        counts: dict[str, int] = {}
        from ..geography import find_town
        site_city = self.conn.execute("SELECT city FROM sites WHERE site_id = ?", (self.site_id,)).fetchone()[0]
        seen: set[tuple[str, str, str]] = set()
        for entry in entries:
            if (entry.slug, entry.start, entry.end) in seen:  # listed under two categories: one event
                continue
            seen.add((entry.slug, entry.start, entry.end))
            counts[entry.slug] = counts.get(entry.slug, 0) + 1
            key = entry.slug if counts[entry.slug] == 1 else f"{entry.slug}@{entry.start}"
            article_url = urljoin(self.base_url + "/kalender.html", entry.href)
            venue, city, assumed = entry.venue, entry.city, False
            if not city or find_town(city) is None:
                # "Opera, Det Kongelige Teater" or "Haven, Tivoli": the last part is a place, not a town. The old
                # calendar only lists events in its own city, so the site's town is used and marked as assumed.
                venue = ", ".join(p for p in (entry.venue, entry.city) if p)
                city, assumed = site_city or None, True
            try:
                item = SourceEvent(
                    source_id=SOURCE_ID, external_id=key, title=entry.title,
                    start_datetime=local_start(date.fromisoformat(entry.start), None),
                    end_datetime=entry.end if entry.end and entry.end != entry.start else None,
                    category=entry.category or None, venue_name=venue or None, city=city or None,
                    official_event_url=official.get(entry.slug), source_url=article_url,
                    raw={"calendar_category": entry.category, "venue_text": f"{entry.venue}, {entry.city}",
                         "city_assumed": assumed})
                result = self.store.ingest(item, actor=ACTOR, now=now)
            except (EventError, ValueError) as exc:
                report.count(report.events, "rejected")
                report.problems.append(f"event {entry.slug}: {exc}")
                continue
            report.count(report.events, result.outcome)
            by_slug.setdefault(entry.slug, []).append(result.event_id)
            self._remember(key, "event", result.event_id, "", None)
        return by_slug

    def _place(self, report: ImportReport) -> None:
        from .. import placement
        from ..distribution import Distributor
        report.placement = {"coordinates": Distributor(self.conn).for_all(self.clock()).as_dict(),
                            "towns": placement.place_by_town(self.conn, now=self.clock())}

    # -- articles --------------------------------------------------------------------------------------------------
    def _import_articles(self, events_by_slug: dict[str, list[str]], report: ImportReport, *, images: bool) -> None:
        try:
            paths = parse_sitemap(self._text("/sitemap.xml"))
        except EventCPHImportError as exc:
            report.problems.append(f"sitemap: {exc}")
            paths = []
        known = {f"/artikler/{slug}.html" for slug in events_by_slug}
        paths = list(dict.fromkeys(paths + sorted(known)))[:MAX_ARTICLES]
        from ..placement import in_area
        on_site = {e for ids in events_by_slug.values() for e in ids if in_area(self.conn, self.site_id, e)}
        for path in paths:
            try:
                art = self._article(path)
            except EventCPHImportError as exc:
                report.count(report.articles, "unreachable")
                report.problems.append(f"article {path}: {exc}")
                continue
            if art is None or not art.sections:
                report.count(report.articles, "unreadable")
                continue
            event_ids: list[str] = []
            for slug in [art.slug, *art.linked_slugs]:
                for event_id in events_by_slug.get(slug, []):
                    if event_id not in event_ids and event_id in on_site:
                        event_ids.append(event_id)
            event_ids = event_ids[:MAX_EVENT_LINKS]
            content_id, outcome = self._store_article(art, event_ids, "event_article" if art.slug in events_by_slug
                                                      else "local_news")
            report.count(report.articles, outcome)
            if not event_ids:
                report.not_shown.append(f"{art.headline} (archive page: no current event on the site)")
            if images and art.image and self.media_store is not None:
                report.count(report.images, self._image(content_id, art))

    def _link(self, key: str, target_type: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM import_links WHERE importer = ? AND site_id = ? AND external_key = ? "
                                 "AND target_type = ?", (IMPORTER, self.site_id, key, target_type)).fetchone()

    def _remember(self, key: str, target_type: str, target_id: str, sha: str, old_path: str | None) -> None:
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO import_links(importer, site_id, external_key, target_type, target_id, content_sha256, "
                "old_path, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(importer, site_id, external_key, "
                "target_type) DO UPDATE SET target_id = excluded.target_id, content_sha256 = excluded.content_sha256, "
                "old_path = COALESCE(excluded.old_path, import_links.old_path), updated_at = excluded.updated_at",
                (IMPORTER, self.site_id, key, target_type, target_id, sha, old_path, iso(self.clock())))

    def _store_article(self, art: Article, event_ids: list[str], content_type: str) -> tuple[str, str]:
        link = self._link(art.slug, "article")
        signature = hashlib.sha256((art.sha256 + json.dumps(event_ids)).encode()).hexdigest()
        if link is not None and link["content_sha256"] == signature:
            return link["target_id"], "unchanged"
        now = iso(self.clock())
        content_id = link["target_id"] if link else str(uuid.uuid4())
        sections = [{"heading": s["heading"], "text": s["text"]} for s in art.sections]
        body = "\n\n".join((f"## {s['heading']}\n" if s["heading"] else "") + s["text"] for s in sections)
        seo = {"slug": art.slug, "meta_description": art.description[:300], "kicker": art.kicker,
               "canonical_origin": art.canonical}
        with transaction(self.conn):
            refs = self._sources(content_id, art, event_ids, now)
            if link is None:
                self.conn.execute(
                    "INSERT INTO content_items(content_id, content_type, status, current_revision, language, "
                    "created_at, updated_at, approved_at, approved_by) VALUES (?, ?, 'approved', 0, 'da', ?, ?, ?, ?)",
                    (content_id, content_type, now, now, now, "owner (published on eventcph.dk)"))
            revision = self.conn.execute("SELECT current_revision FROM content_items WHERE content_id = ?",
                                         (content_id,)).fetchone()[0] + 1
            self.conn.execute(
                "INSERT INTO content_revisions(content_id, revision, task_id, headline, introduction, body, "
                "sections_json, event_ids_json, venue_ids_json, research_refs_json, source_refs_json, claims_json, "
                "image_refs_json, seo_json, geo_json, generation, author_agent, change_note, created_at) VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, '[]', '[]', ?, '{}', 'deterministic', ?, ?, ?)",
                (content_id, revision, f"import:eventcph:{content_id}:{revision}", art.headline[:300], art.lead,
                 body, json.dumps(sections, ensure_ascii=False), json.dumps(event_ids),
                 json.dumps([f"import:{content_id}"]), json.dumps(refs), json.dumps(seo, ensure_ascii=False),
                 ACTOR, f"imported from {self.base_url}{art.path}", now))
            self.conn.execute("UPDATE content_items SET current_revision = ?, status = 'approved', updated_at = ? "
                              "WHERE content_id = ?", (revision, now, content_id))
        self._remember(art.slug, "article", content_id, signature, art.path)
        return content_id, "updated" if link else "created"

    def _sources(self, content_id: str, art: Article, event_ids: list[str], now: str) -> list[str]:
        research_id = f"import:{content_id}"
        self.conn.execute(
            "INSERT INTO research(research_id, subject_key, subject, related_event_ids_json, confidence, agent_id, "
            "status, created_at, review_after) VALUES (?, ?, ?, ?, 1.0, ?, 'current', ?, ?) ON CONFLICT(research_id) "
            "DO UPDATE SET related_event_ids_json = excluded.related_event_ids_json",
            (research_id, f"eventcph:{art.slug}", art.headline[:300], json.dumps(event_ids), ACTOR, now, now))
        refs = []
        for i, src in enumerate(art.sources[:20], 1):
            ref = f"{research_id}:{i}"
            host = urlparse(src["url"]).hostname or ""
            self.conn.execute(
                "INSERT INTO research_sources(source_ref, research_id, url, title, publisher, kind, observed_at) "
                "VALUES (?, ?, ?, ?, ?, 'secondary', ?) ON CONFLICT(source_ref) DO UPDATE SET url = excluded.url, "
                "title = excluded.title, publisher = excluded.publisher",
                (ref, research_id, src["url"][:500], src["title"][:300], host.removeprefix("www."), now))
            refs.append(ref)
        return refs

    def _image(self, content_id: str, art: Article) -> str:
        from ..media.registry import MediaError, MediaRegistry
        img = art.image or {}
        if not (img.get("license_url") and img.get("credit") and img.get("evidence")):
            return "no_licence"  # only images with a stated Creative Commons licence are taken over
        link = self._link(img["url"], "media")
        registry = MediaRegistry(self.conn, self.media_store, clock=self.clock)
        try:
            if link is None:
                data = self.fetch(img["url"])
                media_id, _ = registry.register_file(
                    data, actor=ACTOR, title=img.get("alt") or art.headline, filename=img["url"].rsplit("/", 1)[-1],
                    source_name="eventcph.dk", source_url=self.base_url + art.path, original_url=img["evidence"],
                    alt_text=img.get("alt", ""), provenance={"imported_from": img["url"]})
                row = registry.get(media_id)
                if row["rights_status"] != "approved":
                    registry.set_rights(media_id, "approved", actor=ACTOR, license_type="creative_commons",
                                        license_name=img.get("license_name") or "Creative Commons",
                                        license_url=img["license_url"], evidence=img["evidence"],
                                        attribution=img["credit"][:300],
                                        note="licence and credit as published on eventcph.dk")
                self._remember(img["url"], "media", media_id, "", None)
            else:
                media_id = link["target_id"]
            registry.link(media_id, "article", content_id, actor=ACTOR, role="primary", caption=img.get("caption", ""))
            return "linked"
        except (MediaError, EventCPHImportError, ValueError) as exc:
            return f"skipped: {str(exc)[:60]}"

    def _seo(self) -> dict:
        """The old front page's own title and description (search engines know the site by them)."""
        try:
            root = parse_html(self._text("/"))
        except EventCPHImportError:
            return {}
        out = {}
        description = _meta(root, "description")
        if description:
            out["default_description"] = description[:300]
        title = root.find("title")
        if title is not None and 0 < len(heading_text(title)) <= 70:
            out["home_title"] = heading_text(title)
        return out

    # -- legal pages, settings and advertising ---------------------------------------------------------------------
    def _import_legal_and_settings(self, report: ImportReport) -> None:
        from ..site_config import ConfigStore, ConfigError
        store = ConfigStore(self.conn, clock=self.clock)
        scope = f"site:{self.site_id}"
        pages: dict[str, LegalPage] = {}
        for page, path in LEGAL_PAGES.items():
            try:
                parsed = parse_legal(self._text(path), page)
            except EventCPHImportError as exc:
                report.problems.append(f"{path}: {exc}")
                continue
            if parsed and parsed.sections:
                pages[page] = parsed
        privacy = pages.get("privacy")
        emails = [e for p in pages.values() for e in p.emails]
        contact_email = (privacy.variables.get("controller_email") if privacy else "") or (emails[0] if emails else "")
        templates, page_cfg = {}, {}
        for page, parsed in pages.items():
            version = (parsed.updated or "import") + "-" + parsed.sha256[:6]
            templates[page] = {"version": version, "sections": parsed.sections}
            page_cfg[page] = {"enabled": True}
            report.legal_pages.append(page)
        cookies = cookie_sections(privacy) if privacy else []
        if cookies:
            digest = hashlib.sha256(json.dumps(cookies, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            templates["cookies"] = {"version": (privacy.updated or "import") + "-" + digest[:6], "sections": cookies}
            page_cfg["cookies"] = {"enabled": True}
            report.legal_pages.append("cookies")
        variables = dict(privacy.variables) if privacy else {}
        ads = {}
        try:
            ads = parse_ads(self._text("/ads.txt"), self._text("/assets/ads.js"))
        except EventCPHImportError as exc:
            report.problems.append(f"ads: {exc}")
        legal_patch: dict[str, Any] = {"variables": variables, "templates": templates, "pages": page_cfg}
        if ads.get("publisher_id") and privacy and "samtykkemeddelelse" in json.dumps(privacy.sections,
                                                                                    ensure_ascii=False):
            legal_patch["consent"] = {"solution": "Googles europæiske samtykkemeddelelse (Privacy & messaging)",
                                      "tcf_v2_2": True, "google_certified": True,
                                      "documentation": "https://support.google.com/adsense/answer/10961068"}
        try:
            drafts = []
            seo = self._seo()
            if seo:
                drafts.append(draft_merged(store, scope, "seo", seo, actor=ACTOR,
                                           note="imported from eventcph.dk: front page title and description"))
            if templates:
                drafts.append(draft_merged(store, scope, "legal", legal_patch, actor=ACTOR,
                                           note="imported from eventcph.dk: published texts, word for word"))
            if ads.get("publisher_id"):
                drafts.append(draft_merged(store, scope, "ads", adsense_config(ads), actor=ACTOR,
                                           note="imported from eventcph.dk: AdSense account and slots"))
            report.drafts = [d for d in drafts if d]
            if contact_email:
                settings_patch = {"contact_email": contact_email}
                rev = draft_merged(store, scope, "settings", settings_patch, actor=ACTOR,
                                   note="imported from eventcph.dk")
                if rev:
                    store.activate(rev, actor=ACTOR)
                report.settings = settings_patch
        except ConfigError as exc:
            report.problems.append(f"configuration: {exc}")


def adsense_config(ads: dict) -> dict:
    """Site-level advertising configuration for the AdSense account the old site used: the partner, its assignment
    with the public slot ids, and placements matching the old site (in articles, between calendar sections)."""
    from ..site_management.advertising import PRESETS
    return {
        "partners": {"adsense": {**PRESETS["adsense"], "status": "approved"}},
        "assignments": {"adsense": {"enabled": True, "publisher_id": ads["publisher_id"], "ads_txt": True,
                                    "identifiers": ads.get("identifiers", {})}},
        "placements": {
            # one unit per screenful where readers already stop: never above the content, always labelled
            "home-after-spotlight": {"page_type": "home", "position": "after_spotlight", "format": "billboard",
                                     "partner": "adsense", "active": True},
            "home-after-articles": {"page_type": "home", "position": "after_articles", "format": "billboard",
                                    "partner": "adsense", "active": True},
            "event-after-body": {"page_type": "event", "position": "after_body", "format": "inline",
                                 "partner": "adsense", "active": True},
            "event-before-related": {"page_type": "event", "position": "before_related", "format": "billboard",
                                     "partner": "adsense", "active": True},
            "article-in-body": {"page_type": "article", "position": "in_body", "format": "inline",
                                "partner": "adsense", "active": True},
            "listing-in-agenda": {"page_type": "listing", "position": "in_agenda", "format": "inline",
                                  "partner": "adsense", "active": True},
            # added later at the owner's request for more ad income: still one unit per screenful, never above the
            # content and never next to the sticky practical box on event pages
            **EXTRA_PLACEMENTS,
        },
    }


EXTRA_PLACEMENTS = {
    "home-in-agenda": {"page_type": "home", "position": "in_agenda", "format": "inline", "partner": "adsense",
                       "active": True},
    "listing-after-picks": {"page_type": "listing", "position": "after_picks", "format": "billboard",
                            "partner": "adsense", "active": True},
    "article-end": {"page_type": "article", "position": "before_gallery", "format": "billboard",
                    "partner": "adsense", "active": True},
    # event pages are the most visited pages: a rectangle under the practical box (which then stops being sticky)
    "event-aside": {"page_type": "event", "position": "aside", "format": "rectangle", "partner": "adsense",
                    "active": True},
    # wide units, at the owner's request: one after the event text, one full-width band before "Mere i …"
    "event-after-body": {"page_type": "event", "position": "after_body", "format": "inline", "partner": "adsense",
                         "active": True},
    "event-before-related": {"page_type": "event", "position": "before_related", "format": "billboard",
                             "partner": "adsense", "active": True},
}


def extend_placements(conn: sqlite3.Connection, *, actor: str = "installer") -> list[str]:
    """Add the newer standard placements to every site whose approved ad setup already runs AdSense units, so an
    update brings the extra ad slots without a new round in the Gå live guide. Placements the owner removed or
    changed are left alone (only missing ids are added). Returns the domains that were changed."""
    from .. import site_config as sc
    store = sc.ConfigStore(conn)
    changed = []
    for site in conn.execute("SELECT site_id, domain FROM sites").fetchall():
        scope = f"site:{site['site_id']}"
        active = store.active(scope, "ads")
        if active is None:
            continue
        data = json.loads(active["data_json"])
        placements = data.get("placements") or {}
        if not any(p.get("partner") == "adsense" for p in placements.values() if isinstance(p, dict)):
            continue
        added_before = set()
        for (detail,) in conn.execute("SELECT detail_json FROM audit_log WHERE action = 'ads.placements_extended' AND "
                                      "entity_id = ?", (site["site_id"],)):
            added_before |= set(json.loads(detail or "{}").get("added", []))
        # Each standard placement is added once; one the owner later removed stays removed.
        missing = {k: v for k, v in EXTRA_PLACEMENTS.items() if k not in placements and k not in added_before}
        if not missing:
            continue
        if any(r["scope"] == scope and r["kind"] == "ads" for r in store.pending()):
            continue  # the owner is editing the ad setup; do not interfere
        new = {**data, "placements": {**placements, **missing}}
        revision = store.draft(scope, "ads", new, actor=actor,
                               note="Flere annoncepladser: " + ", ".join(sorted(missing)))
        try:
            store.approve(revision, actor=actor, statement="Ejerens instruks: flere annoncepladser på de godkendte "
                                                            "AdSense-placeringer (samme partner og samme regler).")
            store.activate(revision, actor=actor)
        except sc.ConfigError:
            store.discard(revision, actor=actor)
            continue
        with transaction(conn):
            audit.record(conn, actor, "ads.placements_extended", "site", site["site_id"], {"added": sorted(missing)})
        changed.append(site["domain"])
    return changed


def _merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        out = dict(base)
        for key, value in patch.items():
            out[key] = _merge(base.get(key), value) if key in base else value
        return out
    return patch


def draft_merged(store, scope: str, kind: str, patch: dict, *, actor: str, note: str = "") -> int | None:
    """A new draft = the newest open draft (or the active data) of this scope and kind with ``patch`` merged in.
    Older open drafts of the same scope and kind are discarded so exactly one proposal waits for approval. Nothing
    is drafted when the result equals the open draft (its id is returned) or the active data (None)."""
    pending = [r for r in store.pending() if r["scope"] == scope and r["kind"] == kind]
    active = store.active(scope, kind)
    active_data = json.loads(active["data_json"]) if active else {}
    base = json.loads(pending[0]["data_json"]) if pending else active_data
    data = _merge(base, patch)
    if pending and data == base:
        return pending[0]["revision_id"]
    if not pending and data == active_data:
        return None
    for r in pending:
        store.discard(r["revision_id"], actor=actor)
    return store.draft(scope, kind, data, actor=actor, note=note)


def run_for_domain(conn: sqlite3.Connection, settings, domain: str, *, base_url: str = BASE_URL,
                   images: bool = True, fetch: Fetch | None = None) -> ImportReport:
    """The import as the CLI and the go-live guide run it: into the site registered for ``domain``."""
    from ..media.store import LocalMediaStore
    from ..normalize import normalize_domain
    row = conn.execute("SELECT site_id FROM sites WHERE domain = ?", (normalize_domain(domain),)).fetchone()
    if row is None:
        raise EventCPHImportError(f"no site {domain} is registered; create it under Sites first")
    importer = EventCPHImporter(conn, row[0], fetch=fetch or http_fetcher(base_url), base_url=base_url,
                                media_store=LocalMediaStore(settings.media) if images else None)
    return importer.run(images=images)


def old_path_target(conn: sqlite3.Connection, site_id: str, path: str) -> str | None:
    """Where an address of the old static site lives now (None: not an old address)."""
    if path in STATIC_REDIRECTS:
        return STATIC_REDIRECTS[path]
    if not (path.startswith("/artikler/") and path.endswith(".html")):
        return None
    row = conn.execute("SELECT target_id FROM import_links WHERE site_id = ? AND old_path = ? AND "
                       "target_type = 'article'", (site_id, path)).fetchone()
    return f"/articles/{row[0]}" if row else "/articles"
