from __future__ import annotations

import hashlib
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener
from urllib.robotparser import RobotFileParser

from ..db import iso, transaction, utc_now
from .base import AccessPolicy, FetchError, Page

USER_AGENT = "EventUniverse/0.1"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
HTML_TYPES = {"text/html", "application/xhtml+xml"}


class _PolicyRedirect(HTTPRedirectHandler):
    def __init__(self, policy: AccessPolicy):
        super().__init__()
        self.policy = policy

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        self.policy.check(target, robots=target.endswith("/robots.txt"))
        return super().redirect_request(req, fp, code, msg, headers, target)


class HttpFetcher:
    """Polite, allowlisted HTTPS fetcher with robots.txt, throttling and conditional requests.

    Pages fetched within `fresh_for` are served from `fetch_cache` without a request; older pages
    are revalidated with ETag/Last-Modified so unchanged pages cost a 304, not a download.
    """

    def __init__(self, conn: sqlite3.Connection, source_id: str, policy: AccessPolicy, *,
                 min_interval: float = 2.0, timeout: float = 10.0, attempts: int = 2,
                 fresh_for: timedelta = timedelta(hours=6), opener: OpenerDirector | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], datetime] = utc_now,
                 accept_types: frozenset[str] = frozenset(HTML_TYPES), cache: bool = True):
        self.conn = conn
        self.accept_types = accept_types
        self.cache = cache
        self.source_id = source_id
        self.policy = policy
        self.min_interval = min_interval
        self.timeout = timeout
        self.attempts = attempts
        self.fresh_for = fresh_for
        self.opener = opener or build_opener(_PolicyRedirect(policy))
        self.sleep = sleep
        self.clock = clock
        self.requests = 0
        self.not_modified = 0
        self._robots: RobotFileParser | None = None
        self._last_request: float | None = None

    def get(self, url: str) -> Page:
        self.policy.check(url)
        now = self.clock()
        if not self.cache:
            self._check_robots(url)
            _, content_type, body, _ = self._request(url, {"Accept": ", ".join(sorted(self.accept_types))})
            if content_type not in self.accept_types:
                raise FetchError(f"{url} returned {content_type}, not {'/'.join(sorted(self.accept_types))}")
            return Page(url, body.decode("utf-8", "replace"), now)
        cached = self.conn.execute("SELECT * FROM fetch_cache WHERE url = ?", (url,)).fetchone()
        if cached is not None and now - datetime.fromisoformat(cached["checked_at"]) < self.fresh_for:
            self.not_modified += 1
            return Page(url, bytes(cached["body"]).decode("utf-8", "replace"),
                        datetime.fromisoformat(cached["fetched_at"]), not_modified=True)
        self._check_robots(url)
        headers = {"Accept": "text/html" if self.accept_types == HTML_TYPES else ", ".join(sorted(self.accept_types))}
        if cached is not None and cached["etag"]:
            headers["If-None-Match"] = cached["etag"]
        if cached is not None and cached["last_modified"]:
            headers["If-Modified-Since"] = cached["last_modified"]
        status, content_type, body, response_headers = self._request(url, headers)
        now_s = iso(self.clock())
        if status == 304 and cached is not None:
            with transaction(self.conn):
                self.conn.execute("UPDATE fetch_cache SET checked_at = ? WHERE url = ?", (now_s, url))
            self.not_modified += 1
            return Page(url, bytes(cached["body"]).decode("utf-8", "replace"),
                        datetime.fromisoformat(cached["fetched_at"]), not_modified=True)
        if content_type not in self.accept_types:
            raise FetchError(f"{url} did not return HTML ({content_type})" if self.accept_types == HTML_TYPES
                             else f"{url} returned {content_type}")
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO fetch_cache(url, source_id, status, content_type, etag, last_modified, "
                "content_hash, body, fetched_at, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(url) DO UPDATE SET status = excluded.status, content_type = excluded.content_type, "
                "etag = excluded.etag, last_modified = excluded.last_modified, "
                "content_hash = excluded.content_hash, body = excluded.body, "
                "fetched_at = excluded.fetched_at, checked_at = excluded.checked_at",
                (url, self.source_id, status, content_type, response_headers.get("ETag"),
                 response_headers.get("Last-Modified"), hashlib.sha256(body).hexdigest(), body, now_s, now_s))
        return Page(url, body.decode("utf-8", "replace"), datetime.fromisoformat(now_s))

    def _check_robots(self, url: str) -> None:
        if self._robots is None:
            robots_url = f"https://{self.policy.host}/robots.txt"
            self.policy.check(robots_url, robots=True)
            parser = RobotFileParser(robots_url)
            try:
                status, _, body, _ = self._request(robots_url, {"Accept": "text/plain"})
            except FetchError as exc:
                if "HTTP 4" in str(exc):
                    parser.parse([])  # no robots.txt: everything allowed
                else:
                    raise
            else:
                parser.parse(body.decode("utf-8", "replace").splitlines() if status == 200 else [])
            self._robots = parser
        if not self._robots.can_fetch(USER_AGENT, url):
            raise FetchError(f"robots.txt disallows {url}")

    def _throttle(self) -> None:
        if self._last_request is not None:
            wait = self.min_interval - (time.monotonic() - self._last_request)
            if wait > 0:
                self.sleep(wait)
        self._last_request = time.monotonic()

    def _request(self, url: str, headers: dict[str, str]) -> tuple[int, str, bytes, dict[str, str]]:
        last_error: Exception | None = None
        for attempt in range(self.attempts):
            if self.requests >= self.policy.max_requests:
                raise FetchError(f"request budget of {self.policy.max_requests} exhausted")
            self._throttle()
            self.requests += 1
            request = Request(url, headers={"User-Agent": USER_AGENT, **headers})
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    self.policy.check(response.geturl(), robots=url.endswith("/robots.txt"))
                    body = response.read(MAX_RESPONSE_BYTES + 1)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise FetchError(f"{url} exceeded {MAX_RESPONSE_BYTES} bytes")
                    return (response.status, response.headers.get_content_type(), body,
                            dict(response.headers.items()))
            except HTTPError as exc:
                if exc.code == 304:
                    return 304, "", b"", {}
                last_error = exc
                if exc.code not in RETRYABLE_STATUS or attempt + 1 == self.attempts:
                    raise FetchError(f"{url} returned HTTP {exc.code}") from None
            except (URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt + 1 == self.attempts:
                    raise FetchError(f"{url} request failed: {exc}") from None
        raise FetchError(f"{url} failed after retries: {last_error}")
