from __future__ import annotations

import json
import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..events import SourceEvent
from .base import (AccessPolicy, Discovery, EventSource, FetchError, Fetcher, ParseError, SourceInfo,
                   SourceIssue, local_start)
from .html import parse_page

# Ported from the legacy EventCPH archive (Documents/Eventcph) automation/src/eventcph_nightly/teater_hund.py.

LIST_URL = "https://www.teaterhund.dk/"
MAX_DETAIL_PAGES = 10
MONTHS = {"januar": 1, "februar": 2, "marts": 3, "april": 4, "maj": 5, "juni": 6, "juli": 7,
          "august": 8, "september": 9, "oktober": 10, "november": 11, "december": 12}
_MONTH = "|".join(MONTHS)
DATE_RANGE = re.compile(
    rf"\b(\d{{1,2}})\.\s*(?:({_MONTH})\s*(\d{{4}})?\s*)?[-–—]\s*(\d{{1,2}})\.\s*({_MONTH})\s+(\d{{4}})\b", re.I)
POLICY = AccessPolicy("www.teaterhund.dk", frozenset({"/"}), r"/forestilling/[a-z0-9-]+/",
                      max_requests=MAX_DETAIL_PAGES + 3)


class _PerformancePage(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, set[str]]] = []
        self.heading: list[str] = []
        self.audience: list[str] = []
        self.lines: list[str] = []
        self.parts: list[str] = []
        self.has_content = False

    def _inside(self, marker: str) -> bool:
        return any(marker in classes for _, classes in self.stack)

    def flush(self) -> None:
        if self.parts:
            self.lines.append(" ".join(self.parts))
            self.parts = []

    def handle_starttag(self, tag, attrs) -> None:
        classes = set((dict(attrs).get("class") or "").split())
        if "single-content-text" in classes:
            self.has_content = True
        if tag in {"p", "br"} and self._inside("single-content-text"):
            self.flush()
        if tag not in {"br", "img", "meta", "link", "input", "hr", "source", "wbr", "use"}:
            self.stack.append((tag, classes))

    def handle_endtag(self, tag) -> None:
        if tag == "p" or (tag == "div" and self.stack and "single-content-text" in self.stack[-1][1]):
            self.flush()
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data) -> None:
        if any(tag in {"script", "style", "noscript", "iframe"} for tag, _ in self.stack):
            return
        value = " ".join(data.split())
        if not value:
            return
        if any(tag == "h1" for tag, _ in self.stack):
            self.heading.append(value)
        if self._inside("content-subsubheading"):
            self.audience.append(value)
        if self._inside("single-content-text"):
            self.parts.append(value)


def parse_listing(html: str) -> list[str]:
    page = parse_page(html)
    urls: list[str] = []
    for href in page.anchors:
        url = urljoin(LIST_URL, href)
        if url != LIST_URL and POLICY.allows(url) and url not in urls:
            urls.append(url)
    if not urls and not any("teater hund" in part.casefold() for part in page.text):
        raise ParseError("listing lacks identifiable source content")
    return urls[:MAX_DETAIL_PAGES]


def _date_range(text: str) -> tuple[str, str] | None:
    match = DATE_RANGE.search(text)
    if match:
        first, first_month, first_year, last, last_month, last_year = match.groups()
        try:
            start = date(int(first_year or last_year), MONTHS[(first_month or last_month).casefold()], int(first))
            end = date(int(last_year), MONTHS[last_month.casefold()], int(last))
        except ValueError:
            raise ParseError("announcement has an invalid date") from None
        if end < start:
            raise ParseError("announcement has a reversed date range")
        return start.isoformat(), end.isoformat()
    match = re.search(rf"\b(\d{{1,2}})\.\s*({_MONTH})\s+(\d{{4}})\b", text, re.I)
    if match:
        try:
            value = date(int(match[3]), MONTHS[match[2].casefold()], int(match[1])).isoformat()
        except ValueError:
            raise ParseError("announcement has an invalid date") from None
        return value, value
    return None


def parse_event_page(url: str, html: str) -> SourceEvent:
    POLICY.check(url)
    if url == LIST_URL:
        raise ParseError("an event requires a performance detail page")
    parser = _PerformancePage()
    parser.feed(html)
    parser.flush()
    title = " ".join(parser.heading).strip()
    if not title or not parser.has_content:
        raise ParseError("page lacks the visible performance heading/content")
    cancelled = bool(re.match(r"aflyst\b", title, re.I) or any(
        re.match(r"^(?:aflyst[.!]?|forestillingen er aflyst\b)", line, re.I) for line in parser.lines))
    title = re.sub(r"^aflyst\s*[:–—-]?\s*", "", title, flags=re.I)
    audience = " ".join(parser.audience)
    period = _date_range(parser.lines[0]) if parser.lines else None
    venue_match = re.search(r"\bpå\s+(.+)$", parser.lines[0], re.I) if parser.lines else None
    venue = venue_match[1].strip() if venue_match else None
    # Only explicit performance lines override the announcement period; credits are never scanned.
    schedule: dict[str, list[str]] = {}
    in_schedule = False
    for line in parser.lines:
        if re.match(r"Spilletider\s*:", line, re.I):
            in_schedule = True
            line = re.sub(r"^Spilletider\s*:\s*", "", line, flags=re.I)
        elif in_schedule and re.match(r"(?:Varighed|De teatervoksne|På scenen)\b", line, re.I):
            in_schedule = False
        if not in_schedule or not line:
            continue
        match = re.search(r"\bd\.\s*(\d{1,2})\.(\d{1,2})\.", line)
        if match is None or period is None:
            raise ParseError("play schedule lacks a dated, year-bound performance")
        years = range(int(period[0][:4]), int(period[1][:4]) + 1)
        try:
            dates = [date(year, int(match[2]), int(match[1])).isoformat() for year in years]
        except ValueError:
            raise ParseError("play schedule has an invalid date") from None
        dates = [value for value in dates if period[0] <= value <= period[1]]
        if len(dates) != 1:
            raise ParseError("play schedule date is outside or ambiguous within the announcement")
        times = []
        time_text = line.split("(", 1)[0]
        if re.search(r"\bkl\b", time_text, re.I):
            time_text = re.split(r"\bkl\.?\s*", time_text, flags=re.I, maxsplit=1)[1]
            for token in re.split(r"\s+og\s+|\s*,\s*", time_text.strip(), flags=re.I):
                time_match = re.fullmatch(r"([01]?\d|2[0-3])[.:]([0-5]\d)", token.strip())
                if time_match is None:
                    raise ParseError("play schedule has an invalid start time")
                times.append(f"{int(time_match[1]):02d}:{time_match[2]}")
        schedule.setdefault(dates[0], []).extend(times)
    if schedule:
        period = min(schedule), max(schedule)
    elif period:
        for line in parser.lines:
            if line.startswith("Afsluttende forestilling:"):
                performance = _date_range(line)
                if performance is None:
                    abbreviated = re.search(
                        rf"(\d{{1,2}})\.\s*({_MONTH})\s*[-–—]\s*(\d{{1,2}})\.\s*({_MONTH})", line, re.I)
                    if abbreviated and period[0][:4] == period[1][:4]:
                        performance = _date_range(abbreviated[0] + " " + period[1][:4])
                if performance is None:
                    raise ParseError("workshop announcement lacks a parseable final performance period")
                period = performance
    if period is None:
        raise ParseError("performance has no parseable date")
    clock = None
    if schedule and schedule[period[0]]:
        clock = min(schedule[period[0]])
    elif parser.lines and period[0] == period[1]:
        explicit = re.search(r"\bkl\.?\s*([01]?\d|2[0-3])[.:]([0-5]\d)\b", parser.lines[0], re.I)
        if explicit:
            clock = f"{int(explicit[1]):02d}:{explicit[2]}"
    restricted = bool(re.search(r"\b(?:klasser|skoleklasser)\b", audience, re.I) or any(
        re.match(r"Vil du have en invitation\b", line, re.I) for line in parser.lines))
    family = bool(re.search(r"\b(?:måneder|årige|år)\b.*\bvoksne\b", audience, re.I)) and not restricted
    raw = {"page": "detail", "audience": audience, "restricted": restricted}
    if schedule:
        raw["performance_schedule"] = json.dumps(
            {day: sorted(set(times)) for day, times in sorted(schedule.items())}, sort_keys=True)
    return SourceEvent(
        source_id="teater-hund", external_id=urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1], title=title,
        start_datetime=local_start(date.fromisoformat(period[0]), clock),
        end_datetime=period[1] if period[1] != period[0] else None,
        venue_name=venue, city="København Ø" if venue and "Krudttønden" in venue else None,
        official_event_url=url, source_url=url, organizer_name="Teater Hund & Co.",
        category="teater", subcategory="familie" if family else None,
        status="cancelled" if cancelled else "scheduled", raw=raw)


class TeaterHundSource(EventSource):
    info = SourceInfo("teater-hund", "Teater Hund & Co.", "organizer", LIST_URL, trust_rank=80)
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
