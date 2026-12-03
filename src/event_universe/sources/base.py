from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol
from urllib.parse import urlsplit

from ..events import SourceEvent
from ..timezones import localize


class FetchError(RuntimeError):
    pass


class ParseError(ValueError):
    pass


@dataclass(frozen=True)
class SourceInfo:
    source_id: str
    name: str
    kind: str
    base_url: str
    trust_rank: int


@dataclass(frozen=True)
class AccessPolicy:
    """HTTPS host and path allowlist for one source."""
    host: str
    listing_paths: frozenset[str]
    detail_pattern: str
    max_requests: int = 25

    def check(self, url: str, *, robots: bool = False) -> None:
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as exc:
            raise FetchError(f"malformed URL: {url!r}") from exc
        if (parts.scheme != "https" or parts.hostname != self.host or parts.username or parts.password
                or port is not None or parts.query or parts.fragment):
            raise FetchError(f"URL is outside the {self.host} allowlist: {url}")
        if robots:
            allowed = parts.path == "/robots.txt"
        else:
            allowed = parts.path in self.listing_paths or re.fullmatch(self.detail_pattern, parts.path)
        if not allowed:
            raise FetchError(f"URL path is outside the {self.host} allowlist: {url}")

    def allows(self, url: str) -> bool:
        try:
            self.check(url)
        except FetchError:
            return False
        return True


@dataclass(frozen=True)
class Page:
    url: str
    text: str
    fetched_at: datetime
    not_modified: bool = False


class Fetcher(Protocol):
    requests: int
    not_modified: int

    def get(self, url: str) -> Page: ...


@dataclass(frozen=True)
class SourceIssue:
    url: str
    error: str


@dataclass
class Discovery:
    events: list[SourceEvent] = field(default_factory=list)
    issues: list[SourceIssue] = field(default_factory=list)


class EventSource(ABC):
    """Discovers events from one publisher. Knows nothing about sites or publication."""
    info: SourceInfo
    policy: AccessPolicy

    @abstractmethod
    def discover(self, fetcher: Fetcher) -> Discovery: ...


def local_start(day: date, clock: str | None, zone: str = "Europe/Copenhagen") -> str:
    """ISO start: date-only when no time is published, otherwise local time with UTC offset."""
    if not clock:
        return day.isoformat()
    hour, minute = (int(part) for part in clock.split(":"))
    return localize(datetime(day.year, day.month, day.day, hour, minute), zone).isoformat()
