from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..events import SourceEvent
from .base import (AccessPolicy, Discovery, EventSource, FetchError, Fetcher, ParseError, SourceInfo,
                   SourceIssue, local_start)

# Ported from the legacy EventCPH archive (Documents/Eventcph) automation/src/eventcph_nightly/huset.py.

LIST_URL = "https://huset.kk.dk/events"
MAX_DETAIL_PAGES = 10
MONTHS = {"jan": 1, "januar": 1, "feb": 2, "februar": 2, "mar": 3, "marts": 3, "apr": 4, "april": 4,
          "maj": 5, "jun": 6, "juni": 6, "jul": 7, "juli": 7, "aug": 8, "august": 8, "sep": 9,
          "september": 9, "okt": 10, "oktober": 10, "nov": 11, "november": 11, "dec": 12, "december": 12}
DATE_PATTERN = re.compile(
    r"\b(?:(?:man(?:dag)?|tir(?:sdag)?|ons(?:dag)?|tor(?:sdag)?|fre(?:dag)?|lør(?:dag)?|søn(?:dag)?)\.?\s*)?"
    r"(\d{1,2})\.\s*([a-zæøå]+)\.?\s*(\d{4})\b", re.I)
POLICY = AccessPolicy("huset.kk.dk", frozenset({"/events"}), r"/events/[a-z0-9-]+",
                      max_requests=MAX_DETAIL_PAGES + 3)
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
         "track", "wbr"}


class _HusetPage(HTMLParser):
    """Visible text inside <main>; hidden and aria-hidden content is ignored."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.main_depth = 0
        self.ignored: list[str] = []
        self.headings: list[list[str]] = []
        self.current_heading: list[str] | None = None
        self.text: list[str] = []
        self.anchors: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        values = {key.lower(): value or "" for key, value in attrs}
        classes = set(values.get("class", "").split())
        if tag == "main":
            self.main_depth += 1
        if self.ignored:
            if tag not in _VOID:
                self.ignored.append(tag)
            return
        if (tag in {"script", "style", "noscript", "svg", "iframe"} or "hidden" in values
                or values.get("aria-hidden", "").casefold() == "true"
                or classes & {"visually-hidden", "visually-hidden--focusable"}):
            if tag not in _VOID:
                self.ignored.append(tag)
            return
        if self.main_depth and tag == "a" and values.get("href"):
            self.anchors.append(values["href"])
        if self.main_depth and tag in {"h1", "h2", "h3"}:
            self.current_heading = []
            self.headings.append(self.current_heading)

    def handle_endtag(self, tag) -> None:
        if self.ignored:
            for index in range(len(self.ignored) - 1, -1, -1):
                if self.ignored[index] == tag:
                    del self.ignored[index:]
                    break
        elif tag in {"h1", "h2", "h3"}:
            self.current_heading = None
        if tag == "main" and self.main_depth:
            self.main_depth -= 1

    def handle_data(self, data) -> None:
        value = " ".join(data.split())
        if not value or self.ignored or not self.main_depth:
            return
        self.text.append(value)
        if self.current_heading is not None:
            self.current_heading.append(value)


def _parse(html: str) -> _HusetPage:
    parser = _HusetPage()
    parser.feed(html)
    return parser


def parse_listing(html: str) -> list[str]:
    page = _parse(html)
    if not any("events" in " ".join(parts).casefold() for parts in page.headings):
        raise ParseError("listing lacks its visible Events heading")
    urls: list[str] = []
    for href in page.anchors:
        url = urljoin(LIST_URL, href)
        if url != LIST_URL and POLICY.allows(url) and url not in urls:
            urls.append(url)
    if not urls and "kommende events" not in " ".join(page.text).casefold():
        raise ParseError("page lacks identifiable visible event-list content")
    return urls[:MAX_DETAIL_PAGES]


def _date_and_time(text: str) -> tuple[date | None, str | None]:
    label = re.search(r"\b(?:Dato\s*(?:&|og)\s*tid|Date\s*(?:&|and)\s*time)\b", text, re.I)
    if label is None:
        return None, None
    section = text[label.end():]
    stop = re.search(r"\b(?:Køb billetter|Buy tickets|Pris|Price|Sted|Venue)\b", section, re.I)
    if stop:
        section = section[:stop.start()]
    match = DATE_PATTERN.search(section)
    if match is None:
        return None, None
    try:
        day = date(int(match[3]), MONTHS[match[2].casefold().rstrip(".")], int(match[1]))
    except (KeyError, ValueError):
        raise ParseError("event displays an invalid date") from None
    clock = re.search(r"\bKl\.?\s*(\d{1,2})(?:[.:](\d{2}))?", section[match.end():], re.I)
    if clock is None:
        return day, None
    hour, minute = int(clock[1]), int(clock[2] or 0)
    if hour > 23 or minute > 59:
        raise ParseError("event displays an invalid start time")
    return day, f"{hour:02d}:{minute:02d}"


def _venue(text: str) -> str | None:
    match = re.search(r"\bSted\b\s*(?:\(\s*Se adresse\s*\))?\s*(.+?)"
                      r"(?=\s+\b(?:Pris|Dato\s*(?:&|og)\s*tid|Entré|Info|Køb billetter)\b|$)", text, re.I)
    return " ".join(match[1].split()).strip(" ,;:") if match else None


def parse_event_page(url: str, html: str) -> SourceEvent:
    POLICY.check(url)
    if url == LIST_URL:
        raise ParseError("an event requires a detail page")
    page = _parse(html)
    title = next((" ".join(parts).strip() for parts in page.headings if "".join(parts).strip()), "")
    if not title or not page.text:
        raise ParseError("event page lacks visible title/content")
    cancelled = bool(re.match(r"aflyst\b", title, re.I))
    title = re.sub(r"^aflyst\s*[:–—-]?\s*", "", title, flags=re.I)
    text = " ".join(page.text)
    day, clock = _date_and_time(text)
    if day is None:
        raise ParseError("event page shows no parseable date")
    return SourceEvent(
        source_id="huset", external_id=urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1], title=title,
        start_datetime=local_start(day, clock), venue_name=_venue(text), city="København K",
        official_event_url=url, source_url=url, organizer_name="HUSET", category="kultur",
        status="cancelled" if cancelled else "scheduled", raw={"page": "detail"})


class HusetSource(EventSource):
    info = SourceInfo("huset", "HUSET", "venue", LIST_URL, trust_rank=80)
    policy = POLICY

    def discover(self, fetcher: Fetcher) -> Discovery:
        result = Discovery()
        try:
            links = parse_listing(fetcher.get(LIST_URL).text)
        except (FetchError, ParseError) as exc:
            result.issues.append(SourceIssue(LIST_URL, str(exc)))
            return result
        for url in links:
            try:
                result.events.append(parse_event_page(url, fetcher.get(url).text))
            except (FetchError, ParseError) as exc:
                result.issues.append(SourceIssue(url, str(exc)))
        return result
