from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..events import SourceEvent
from .base import (AccessPolicy, Discovery, EventSource, FetchError, Fetcher, ParseError, SourceInfo,
                   SourceIssue, local_start)

# Ported from the legacy EventCPH archive (Documents/Eventcph) automation/src/eventcph_nightly/parken.py.

LIST_URL = "https://www.parkenstadion.dk/kalender"
MAX_CARDS = 20
_SPORT_WORDS = ("f.c.", "fck", "danmark-", "football", "landskamp", "superliga")


class _Cards(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cards: list[dict] = []
        self.card: dict | None = None
        self.depth = 0
        self.field = ""

    def handle_starttag(self, tag, attrs) -> None:
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if tag == "div":
            if self.card is None and "kalender-preview-wrap" in classes:
                self.card = {"title": [], "date": [], "url": ""}
                self.depth = 1
            elif self.card is not None:
                self.depth += 1
        if self.card is not None:
            if tag == "h6":
                self.field = "title"
            elif tag == "p" and "dato-begivenhed" in classes:
                self.field = "date"
            elif tag == "a" and values.get("href"):
                self.card["url"] = urljoin(LIST_URL, values["href"])

    def handle_endtag(self, tag) -> None:
        if tag in {"h6", "p"}:
            self.field = ""
        if tag == "div" and self.card is not None:
            self.depth -= 1
            if not self.depth:
                self.cards.append(self.card)
                self.card = None

    def handle_data(self, data) -> None:
        if self.card is not None and self.field:
            self.card[self.field].append(data)


def parse_listing(html: str, policy: AccessPolicy) -> tuple[list[SourceEvent], list[SourceIssue]]:
    parser = _Cards()
    parser.feed(html)
    if not parser.cards and "Parken Stadion" not in html:
        raise ParseError("listing lacks identifiable calendar markup")
    events: list[SourceEvent] = []
    issues: list[SourceIssue] = []
    seen: set[str] = set()
    for card in parser.cards[:MAX_CARDS]:
        url = card["url"]
        try:
            if not url or not policy.allows(url) or not urlsplit(url).path.startswith("/begivenheder/"):
                raise ParseError("card requires a detail URL")
            if url in seen:
                continue
            seen.add(url)
            title = " ".join("".join(card["title"]).split())
            date_text = " ".join("".join(card["date"]).split())
            match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+([01]?\d|2[0-3]):([0-5]\d))?", date_text)
            if not title or match is None:
                raise ParseError("card lacks a valid title/date/time")
            try:
                day = date(int(match[3]), int(match[2]), int(match[1]))
            except ValueError:
                raise ParseError("card date is invalid") from None
            clock = f"{int(match[4]):02d}:{match[5]}" if match[4] else None
            cancelled = bool(re.match(r"aflyst\b", title, re.I))
            title = re.sub(r"^aflyst\s*[:–—-]?\s*", "", title, flags=re.I)
            category = "sport" if any(word in title.casefold() for word in _SPORT_WORDS) else None
            events.append(SourceEvent(
                source_id="parken", external_id=urlsplit(url).path.rsplit("/", 1)[-1], title=title,
                start_datetime=local_start(day, clock), venue_name="Parken Stadion", city="København",
                official_event_url=url, source_url=url, category=category,
                status="cancelled" if cancelled else "scheduled", raw={"page": "listing"}))
        except ParseError as exc:
            issues.append(SourceIssue(url or LIST_URL, str(exc)))
    return events, issues


class ParkenSource(EventSource):
    info = SourceInfo("parken", "Parken Stadion", "venue", LIST_URL, trust_rank=80)
    policy = AccessPolicy("www.parkenstadion.dk", frozenset({"/kalender"}), r"/begivenheder/[a-z0-9-]+",
                          max_requests=4)

    def discover(self, fetcher: Fetcher) -> Discovery:
        result = Discovery()
        try:
            events, issues = parse_listing(fetcher.get(LIST_URL).text, self.policy)
        except (FetchError, ParseError) as exc:
            result.issues.append(SourceIssue(LIST_URL, str(exc)))
            return result
        result.events.extend(events)
        result.issues.extend(issues)
        return result
