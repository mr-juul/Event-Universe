from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..events import SourceEvent
from .base import (AccessPolicy, Discovery, EventSource, FetchError, Fetcher, ParseError, SourceInfo,
                   SourceIssue, local_start)
from .html import parse_page

# Ported from EventCPH (authoritative Eventcph-main) automation/src/eventcph_nightly/scraping.py.

LIST_URL = "https://vega.dk/"
MAX_EVENTS = 20
_DETAIL = r"/event/[a-z0-9-]+"
_HALLS = r"(Store VEGA|Lille VEGA|Ideal Bar)"
_WEEKDAYS = {"", "fredag", "lørdag", "søndag", "mandag", "tirsdag", "onsdag", "torsdag"}


class _ListingParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cards: list[dict[str, list[str]]] = []
        self.card: dict[str, list[str]] | None = None
        self.depth = 0
        self.in_title = False
        self.in_bold = False
        self.bold: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {key.lower(): value or "" for key, value in attrs}
        if tag == "article":
            if self.card is None:
                self.card = {"text": [], "title": [], "links": []}
                self.depth = 1
            else:
                self.depth += 1
            return
        if self.card is None:
            return
        if tag == "h2":
            self.in_title = True
        elif tag == "a" and values.get("href"):
            self.card["links"].append(values["href"])

    def handle_endtag(self, tag: str) -> None:
        if self.card is None:
            return
        tag = tag.lower()
        if tag == "h2":
            self.in_title = False
        elif tag == "article":
            self.depth -= 1
            if self.depth == 0:
                self.cards.append(self.card)
                self.card = None

    def handle_data(self, data: str) -> None:
        if self.card is None:
            return
        value = " ".join(data.split())
        if value:
            self.card["text"].append(value)
            if self.in_title:
                self.card["title"].append(value)


def _event_url(href: str) -> str | None:
    absolute = urljoin(LIST_URL, href)
    try:
        parts = urlsplit(absolute)
    except ValueError:
        return None
    if parts.hostname == "vega.dk" and re.fullmatch(_DETAIL, parts.path):
        return f"https://vega.dk{parts.path}"
    return None


def _event(url: str, title: str, hall: str, start: str, end_day: str, status: str,
           category: str | None, page_kind: str) -> SourceEvent:
    return SourceEvent(
        source_id="vega", external_id=urlsplit(url).path.rsplit("/", 1)[-1], title=title,
        start_datetime=start, end_datetime=None if end_day == start[:10] else end_day,
        venue_name=hall, city="København", official_event_url=url, source_url=url,
        category=category, organizer_name="VEGA", status=status, raw={"page": page_kind})


def parse_listing_cards(html: str) -> tuple[list[SourceEvent], list[SourceIssue]]:
    parser = _ListingParser()
    parser.feed(html)
    events: list[SourceEvent] = []
    issues: list[SourceIssue] = []
    seen: set[str] = set()
    for index, card in enumerate(parser.cards, start=1):
        url = next((u for u in (_event_url(h) for h in card["links"]) if u), None)
        if url is None or url in seen:
            continue
        seen.add(url)
        title = " ".join(card["title"]).strip()
        text = [part.strip() for part in card["text"] if part.strip()]
        date_index = next((i for i, part in enumerate(text) if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", part)),
                          None)
        if not title or date_index is None:
            issues.append(SourceIssue(url, "listing card lacks a title or full date"))
            continue
        day_s, month_s, year_s = text[date_index].split(".")
        try:
            day = date(int(year_s), int(month_s), int(day_s))
        except ValueError:
            issues.append(SourceIssue(url, "listing card contains an invalid date"))
            continue
        hall = next((m[1] for m in (re.fullmatch(_HALLS, p, re.IGNORECASE) for p in reversed(text)) if m), None)
        if hall is None:
            issues.append(SourceIssue(url, "listing card lacks a recognized hall"))
            continue
        category = None
        for part in text[date_index + 1:]:
            if part.strip("/ ").casefold() in _WEEKDAYS:
                continue
            if re.fullmatch(_HALLS, part, re.IGNORECASE):
                break
            category = part.strip()
            break
        status = "cancelled" if any(p.casefold().strip(" .:") == "aflyst" for p in text) else "scheduled"
        events.append(_event(url, title, hall, day.isoformat(), day.isoformat(), status, category, "listing"))
        if len(events) == MAX_EVENTS:
            break
    return events, issues


def parse_listing_links(html: str) -> list[str]:
    links: list[str] = []
    for href in parse_page(html).anchors:
        url = _event_url(href)
        if url and url not in links:
            links.append(url)
            if len(links) == MAX_EVENTS:
                break
    return links


def parse_event_page(url: str, html: str) -> SourceEvent:
    page = parse_page(html)
    title_meta = page.meta.get("og:title", "") or " ".join(page.title_parts)
    description = page.meta.get("description", "")
    title_content = re.sub(r"^\s*(?:aflyst|cancelled|canceled)\s*[:\-—]\s*", "", title_meta, flags=re.I)
    title_match = re.search(r"(?:Oplev|Se)\s+(.+?)\s+i\s+(?:Store|Lille|Ideal Bar|VEGA)\b", title_content, re.I)
    if title_match is None:
        raise ParseError("event page did not expose a parseable title")
    hall_match = re.search(r"\b(Store VEGA|Lille VEGA|Ideal Bar|VEGA)\b", description, re.I)
    if hall_match is None:
        raise ParseError("event page did not expose a parseable hall")
    text = " ".join(page.text)
    date_match = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", text)
    if date_match is None:
        raise ParseError("event page did not expose a complete date")
    try:
        day = date(int(date_match[3]), int(date_match[2]), int(date_match[1]))
    except ValueError:
        raise ParseError("event page contains an invalid date") from None
    time_match = re.search(r"koncertstart\s*:?\s*([01]?\d|2[0-3])[.:]([0-5]\d)", text, re.I)
    clock = f"{int(time_match[1]):02d}:{time_match[2]}" if time_match else None
    cancelled = bool(
        re.match(r"\s*(aflyst|cancelled|canceled)\b", title_meta, re.I)
        or re.match(r"\s*(aflyst|cancelled|canceled|koncerten er aflyst|eventet er aflyst)\b", description, re.I)
        or any(p.casefold().strip(" .:") in {"aflyst", "cancelled", "canceled"} for p in page.pre_heading_text))
    title = " ".join(title_match[1].split()).strip(" .")
    return _event(url, title, hall_match[1], local_start(day, clock), day.isoformat(),
                  "cancelled" if cancelled else "scheduled", None, "detail")


class VegaSource(EventSource):
    info = SourceInfo("vega", "VEGA", "venue", LIST_URL, trust_rank=80)
    policy = AccessPolicy("vega.dk", frozenset({"/"}), _DETAIL, max_requests=MAX_EVENTS + 4)

    def discover(self, fetcher: Fetcher) -> Discovery:
        result = Discovery()
        try:
            listing = fetcher.get(LIST_URL)
        except FetchError as exc:
            result.issues.append(SourceIssue(LIST_URL, str(exc)))
            return result
        events, issues = parse_listing_cards(listing.text)
        result.events.extend(events)
        result.issues.extend(issues)
        # Cards without full data, or a listing without cards, fall back to detail pages.
        retry = [issue.url for issue in issues if issue.url != LIST_URL]
        detail_urls = retry if events else parse_listing_links(listing.text)
        result.issues = [issue for issue in result.issues if issue.url not in detail_urls]
        for url in detail_urls[: MAX_EVENTS - len(result.events)]:
            try:
                result.events.append(parse_event_page(url, fetcher.get(url).text))
            except (FetchError, ParseError) as exc:
                result.issues.append(SourceIssue(url, str(exc)))
        return result
