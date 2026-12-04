"""Event source for any website that publishes structured event data.

Most venues, libraries and culture houses publish schema.org Event JSON-LD (it is what search engines need for
event results) or an iCal feed. One configurable source reads both, so the Source Scout agent can add new
sources without anyone writing a scraper. Only facts the publisher states in its own structured data are used.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin, urlsplit

from ..events import SourceEvent
from ..timezones import TimezoneError, _eu_offset, localize
from .base import AccessPolicy, Discovery, EventSource, FetchError, Fetcher, ParseError, SourceInfo, SourceIssue

ZONE = "Europe/Copenhagen"
MAX_DETAIL_PAGES = 12
MAX_EVENTS = 300
ICAL_TYPES = frozenset({"text/calendar", "text/plain", "application/octet-stream", "application/ics",
                        "text/x-vcalendar"})
EVENT_PATH = re.compile(
    r"/(events?|arrangement(er)?|kalender|calendar|program(met)?|koncert(er)?|forestilling(er)?|begivenhed(er)?|"
    r"whats-on|aktivitet(er)?|udstilling(er)?|shows?|teater|foredrag|oplevelser|det-sker|hvad-sker-der)(/|$|-)",
    re.I)
SKIP_PATH = re.compile(r"\.(jpe?g|png|gif|webp|svg|pdf|zip|mp[34]|css|js)$|/(wp-admin|wp-login|login|kurv|cart|"
                       r"checkout|tag|category|author|feed)(/|$)", re.I)
CATEGORIES = {"MusicEvent": "musik", "TheaterEvent": "teater", "ComedyEvent": "comedy", "SportsEvent": "sport",
              "ChildrensEvent": "børn", "ExhibitionEvent": "udstilling", "Festival": "festival",
              "FoodEvent": "mad", "DanceEvent": "dans", "ScreeningEvent": "film", "LiteraryEvent": "litteratur",
              "EducationEvent": "foredrag", "SocialEvent": "kultur", "VisualArtsEvent": "kunst"}
_TAGS = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class WebSourceConfig:
    source_id: str
    name: str
    start_url: str
    method: str = "jsonld"
    city: str | None = None
    kind: str = "venue"
    trust_rank: int = 70


def source_id_for(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    slug = re.sub(r"[^a-z0-9]+", "-", host).strip("-")
    return f"web-{slug}"[:64].rstrip("-")


def policy_for(start_url: str, max_requests: int = MAX_DETAIL_PAGES + 4) -> AccessPolicy:
    parts = urlsplit(start_url)
    if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
        raise ValueError("the start address must be a plain https:// address without ?query or #fragment")
    return AccessPolicy(parts.hostname, frozenset({parts.path or "/"}), r"/[^?#]*", max_requests=max_requests)


def _clean(value: Any, limit: int = 500) -> str | None:
    if isinstance(value, list):
        value = next((v for v in value if isinstance(v, str)), None)
    if not isinstance(value, str):
        return None
    value = " ".join(html.unescape(_TAGS.sub(" ", value)).split())
    return value[:limit] or None


def _https(value: Any, base: str) -> str | None:
    if isinstance(value, dict):
        value = value.get("url") or value.get("@id") or value.get("contentUrl")
    if isinstance(value, list):
        value = next((v for v in value if isinstance(v, (str, dict))), None)
        return _https(value, base) if value is not None else None
    if not isinstance(value, str) or not value.strip():
        return None
    url = urljoin(base, value.strip())
    return url if url.startswith("https://") and len(url) <= 2000 else None


def _to_local(moment: datetime) -> str:
    """UTC instants become Copenhagen local time, so the stored calendar date is the local one."""
    utc = moment.astimezone(timezone.utc).replace(tzinfo=None)
    local = utc + timedelta(hours=1)
    local = utc + _eu_offset(local)
    try:
        return localize(local, ZONE).isoformat()
    except TimezoneError:
        return moment.isoformat()


def parse_moment(value: Any) -> str | None:
    """schema.org/iCal date → the ISO form the event store accepts (date-only, or a time with UTC offset)."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z)?)?", value)
    if compact:
        y, m, d, hh, mm, _, z = compact.groups()
        try:
            if hh is None:
                return date(int(y), int(m), int(d)).isoformat()
            moment = datetime(int(y), int(m), int(d), int(hh), int(mm))
        except ValueError:
            return None
        return _to_local(moment.replace(tzinfo=timezone.utc)) if z else localize(moment, ZONE).isoformat()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        if moment.hour == 0 and moment.minute == 0 and "T00:00" in value and len(value) <= 19:
            return moment.date().isoformat()  # many CMSs write midnight when no time is known
        return localize(moment, ZONE).isoformat()
    return _to_local(moment) if moment.utcoffset() == timedelta(0) else moment.isoformat()


def _number(value: Any) -> float | None:
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def json_ld_nodes(raw_scripts: list[str]) -> list[dict]:
    found: list[dict] = []

    def walk(node: Any, depth: int) -> None:
        if depth > 8 or len(found) >= MAX_EVENTS * 2:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            found.append(node)
            for key in ("@graph", "itemListElement", "item", "subEvent", "event", "events", "mainEntity"):
                if key in node:
                    walk(node[key], depth + 1)

    for chunk in raw_scripts[:20]:
        try:
            walk(json.loads(chunk.strip().removesuffix(";")), 0)
        except ValueError:
            continue
    return found


def _types(node: dict) -> list[str]:
    kind = node.get("@type")
    return [k for k in (kind if isinstance(kind, list) else [kind]) if isinstance(k, str)]


def is_event(node: dict) -> bool:
    return any(k.endswith("Event") or k == "Festival" for k in _types(node))


def event_from_json_ld(node: dict, page_url: str, config: WebSourceConfig, host: str) -> SourceEvent | None:
    title = _clean(node.get("name"), 300)
    start = parse_moment(node.get("startDate"))
    if not title or not start:
        return None
    end = parse_moment(node.get("endDate"))
    if end and end[:10] < start[:10]:
        end = None
    if end and len(end) > 10 and len(start) > 10 and end < start:
        end = None
    if end == start:
        end = None
    location = node.get("location")
    if isinstance(location, list):
        location = next((l for l in location if isinstance(l, dict) and "Virtual" not in str(l.get("@type"))), None)
    attendance = str(node.get("eventAttendanceMode") or "")
    if "OnlineEventAttendanceMode" in attendance or (isinstance(location, dict) and
                                                      "VirtualLocation" in str(location.get("@type"))):
        return None
    venue = address = city = None
    lat = lon = None
    if isinstance(location, dict):
        venue = _clean(location.get("name"), 300)
        addr = location.get("address")
        if isinstance(addr, dict):
            street = _clean(addr.get("streetAddress"), 300)
            postal = _clean(addr.get("postalCode"), 20)
            city = _clean(addr.get("addressLocality"), 200)
            address = ", ".join(p for p in (street, " ".join(p for p in (postal, city) if p)) if p) or None
        else:
            address = _clean(addr, 500)
        geo = location.get("geo")
        if isinstance(geo, dict):
            lat, lon = _number(geo.get("latitude")), _number(geo.get("longitude"))
            if lat is None or lon is None or not (54 <= lat <= 58.5 and 7 <= lon <= 15.5):
                lat = lon = None
    elif isinstance(location, str):
        venue = _clean(location, 300)
    url = _https(node.get("url"), page_url) or page_url
    # Only an address of its own identifies the event: many sites point every event at the list or front page, and
    # a shared "official page" would make two concerts on the same day look like one.
    specific = urlsplit(url).hostname == host and urlsplit(url).path.strip("/") and \
        url.split("#")[0].rstrip("/") != page_url.rstrip("/")
    official = url if specific else None
    offers = node.get("offers")
    offers = offers if isinstance(offers, list) else [offers] if isinstance(offers, dict) else []
    ticket = price_min = price_max = currency = None
    for offer in offers:
        if not isinstance(offer, dict):
            continue
        ticket = ticket or _https(offer.get("url"), page_url)
        for key in ("price", "lowPrice"):
            value = _number(offer.get(key))
            if value is not None:
                price_min = value if price_min is None else min(price_min, value)
        high = _number(offer.get("highPrice") or offer.get("price"))
        if high is not None:
            price_max = high if price_max is None else max(price_max, high)
        cur = offer.get("priceCurrency")
        if isinstance(cur, str) and re.fullmatch(r"[A-Z]{3}", cur.strip()):
            currency = cur.strip()
    if price_min is not None and price_max is not None and price_min > price_max:
        price_min, price_max = price_max, price_min
    if (price_min is not None or price_max is not None) and currency is None:
        currency = "DKK"
    organizer = node.get("organizer")
    organizer = organizer[0] if isinstance(organizer, list) and organizer else organizer
    organizer_name = _clean(organizer.get("name"), 300) if isinstance(organizer, dict) else _clean(organizer, 300)
    organizer_url = _https(organizer.get("url"), page_url) if isinstance(organizer, dict) else None
    category = next((CATEGORIES[k] for k in _types(node) if k in CATEGORIES), None)
    status = "cancelled" if "Cancelled" in str(node.get("eventStatus") or "") else "scheduled"
    image = _https(node.get("image"), page_url)
    return SourceEvent(
        source_id=config.source_id, external_id=url if specific else f"{page_url}#{title}|{start}", title=title,
        start_datetime=start, end_datetime=end,
        description=_clean(node.get("description"), 2000), category=category, venue_name=venue, address=address,
        city=city or config.city, latitude=lat, longitude=lon if lat is not None else None,
        organizer_name=organizer_name or config.name, organizer_url=organizer_url, official_event_url=official,
        ticket_url=ticket if ticket != official else None, price_min=price_min, price_max=price_max,
        currency=currency, status=status, source_url=page_url,
        raw={"format": "json-ld", "type": _types(node), "image": image})


def _unescape_ical(value: str) -> str:
    return value.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def parse_ical(text: str, feed_url: str, config: WebSourceConfig, host: str) -> list[SourceEvent]:
    if "BEGIN:VCALENDAR" not in text[:2000].upper():
        raise ParseError("not an iCal feed")
    lines: list[str] = []
    for line in text.splitlines():
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    events: list[SourceEvent] = []
    current: dict[str, tuple[dict[str, str], str]] | None = None
    for line in lines:
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            current = {}
        elif upper == "END:VEVENT" and current is not None:
            item = _ical_event(current, feed_url, config, host)
            if item:
                events.append(item)
            current = None
            if len(events) >= MAX_EVENTS:
                break
        elif current is not None and ":" in line:
            head, value = line.split(":", 1)
            name, *params = head.split(";")
            current[name.upper()] = ({p.split("=", 1)[0].upper(): p.split("=", 1)[-1] for p in params}, value)
    return events


def _ical_event(props: dict, feed_url: str, config: WebSourceConfig, host: str) -> SourceEvent | None:
    def value(key: str) -> str | None:
        return _unescape_ical(props[key][1]).strip() if key in props else None

    title = _clean(value("SUMMARY"), 300)
    start = parse_moment(props.get("DTSTART", ({}, ""))[1].strip())
    if not title or not start:
        return None
    end = parse_moment(props.get("DTEND", ({}, ""))[1].strip())
    if end and len(start) == 10 and len(end) == 10:
        end = (date.fromisoformat(end) - timedelta(days=1)).isoformat()  # DTEND of all-day events is exclusive
    if end and (end[:10] < start[:10] or end == start or (len(end) > 10 and len(start) > 10 and end < start)):
        end = None
    url = _https(value("URL"), feed_url)
    official = url if url and urlsplit(url).hostname == host else None
    lat = lon = None
    if value("GEO") and ";" in value("GEO"):
        lat, lon = (_number(p) for p in value("GEO").split(";", 1))
        if lat is None or lon is None or not (54 <= lat <= 58.5 and 7 <= lon <= 15.5):
            lat = lon = None
    location = _clean(value("LOCATION"), 500)
    venue, _, address = (location or "").partition(",")
    uid = value("UID") or hashlib.sha256(f"{title}|{start}".encode()).hexdigest()[:24]
    return SourceEvent(
        source_id=config.source_id, external_id=f"{uid}|{start[:10]}"[:500], title=title, start_datetime=start,
        end_datetime=end, description=_clean(value("DESCRIPTION"), 2000), venue_name=venue.strip() or None,
        address=address.strip() or None, city=config.city, latitude=lat, longitude=lon if lat is not None else None,
        organizer_name=config.name, official_event_url=official, source_url=feed_url,
        status="cancelled" if (value("STATUS") or "").upper() == "CANCELLED" else "scheduled",
        raw={"format": "ical"})


_START_TAG = re.compile(r"<[^>]*\bitemprop\s*=\s*[\"']startDate[\"'][^>]*>", re.I)
_TIME_TAG = re.compile(r"<time\b[^>]*>", re.I)
_ATTR = re.compile(r"\b(content|datetime)\s*=\s*[\"']([^\"']+)[\"']", re.I)
_H1 = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.I | re.S)


def _attr_dates(tags: list[str]) -> list[str]:
    found = []
    for tag in tags:
        for _, value in _ATTR.findall(tag):
            value = value.strip()
            if re.match(r"\d{4}-\d{2}-\d{2}", value) and value not in found:
                found.append(value)
                break
    return found


def detail_page_event(body: str, page_url: str, meta: dict[str, str], config: WebSourceConfig, host: str,
                      today: date) -> list[SourceEvent]:
    """An event page without Event JSON-LD: the dates the page marks up itself (itemprop="startDate", else a single
    future <time datetime>) with the page's own title. Nothing is read from free text."""
    dates = _attr_dates(_START_TAG.findall(body))
    if not dates:
        future = [d for d in _attr_dates(_TIME_TAG.findall(body)) if d[:10] >= today.isoformat()]
        published = {meta.get("article:published_time", "")[:10], meta.get("article:modified_time", "")[:10]}
        dates = [d for d in future if d[:10] not in published]
        if len(dates) != 1:
            return []
    match = _H1.search(body)
    title = _clean(match.group(1), 300) if match else None
    if not title:
        title = _clean(re.split(r"\s+[|–—-]\s+", meta.get("og:title", ""))[0], 300)
    if not title:
        return []
    image = _https(meta.get("og:image"), page_url)
    events = []
    for value in dates[:10]:
        start = parse_moment(value.replace(" ", "T", 1) if re.match(r"\d{4}-\d{2}-\d{2} \d", value) else value)
        if start:
            events.append(SourceEvent(
                source_id=config.source_id, external_id=page_url, title=title, start_datetime=start,
                description=_clean(meta.get("og:description") or meta.get("description"), 2000),
                venue_name=config.name, city=config.city, organizer_name=config.name, official_event_url=page_url,
                source_url=page_url, raw={"format": "page-markup", "image": image}))
    return events


def page_events(body: str, page_url: str, config: WebSourceConfig, host: str, *, detail: bool = False,
                today: date | None = None) -> tuple[list[SourceEvent], list[str], list[str]]:
    """Events in one HTML page's JSON-LD, plus same-host links that look like event pages and any iCal links."""
    from ..agents.web import _Parser
    parser = _Parser(page_url)
    parser.feed(body)
    events = [e for e in (event_from_json_ld(n, page_url, config, host)
                          for n in json_ld_nodes(parser.json_ld_raw) if is_event(n)) if e]
    if not events and detail:
        events = detail_page_event(body, page_url, parser.meta, config, host, today or datetime.now().date())
    links, feeds = [], []
    for _, href in parser.links:
        parts = urlsplit(href)
        if href.lower().endswith(".ics") or href.startswith("webcal:"):
            feeds.append(href.replace("webcal://", "https://", 1))
            continue
        if parts.scheme != "https" or parts.hostname != host or parts.query or SKIP_PATH.search(parts.path):
            continue
        clean = f"https://{host}{parts.path}"
        if (EVENT_PATH.search(parts.path) and clean.rstrip("/") != page_url.rstrip("/")
                and clean.rstrip("/") not in {l.rstrip("/") for l in links}):
            links.append(clean)
    # Event pages (deeper paths) before list pages such as /program
    links.sort(key=lambda l: urlsplit(l).path.strip("/").count("/") == 0)
    return events, links, feeds


def _future(events: list[SourceEvent], today: date) -> list[SourceEvent]:
    return [e for e in events if (e.end_datetime or e.start_datetime)[:10] >= today.isoformat()]


def _dedupe(events: list[SourceEvent]) -> list[SourceEvent]:
    """Repeated performances share a URL: they keep it but get the date in their identity."""
    counts: dict[str, int] = {}
    for e in events:
        counts[e.external_id] = counts.get(e.external_id, 0) + 1
    seen, unique = set(), []
    for e in events:
        key = e.external_id if counts[e.external_id] == 1 else f"{e.external_id}|{e.start_datetime}"
        if key in seen:
            continue
        seen.add(key)
        unique.append(replace(e, external_id=key[:500]))
    return unique


class GenericWebSource(EventSource):
    def __init__(self, config: WebSourceConfig, *, today: date | None = None):
        self.config = config
        self.info = SourceInfo(config.source_id, config.name, config.kind, config.start_url, config.trust_rank)
        self.policy = policy_for(config.start_url)
        self.accept_types = ICAL_TYPES if config.method == "ical" else None
        self.today = today

    def discover(self, fetcher: Fetcher) -> Discovery:
        result = Discovery()
        today = self.today or datetime.now().date()
        host = self.policy.host
        try:
            page = fetcher.get(self.config.start_url)
        except FetchError as exc:
            result.issues.append(SourceIssue(self.config.start_url, str(exc)))
            return result
        if self.config.method == "ical":
            try:
                result.events = _dedupe(_future(parse_ical(page.text, self.config.start_url, self.config, host), today))
            except ParseError as exc:
                result.issues.append(SourceIssue(self.config.start_url, str(exc)))
            return result
        events, links, _ = page_events(page.text, self.config.start_url, self.config, host)
        if len(events) < 3:
            for url in links[:MAX_DETAIL_PAGES]:
                try:
                    found, _, _ = page_events(fetcher.get(url).text, url, self.config, host, detail=True, today=today)
                except FetchError as exc:
                    if "budget" in str(exc):
                        break
                    result.issues.append(SourceIssue(url, str(exc)))
                    continue
                events.extend(found)
        result.events = _dedupe(_future(events, today))[:MAX_EVENTS]
        return result
