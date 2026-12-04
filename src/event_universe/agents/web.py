"""Safe public web page reader for research agents.

Only public HTTPS hosts (every resolved address must be globally routable), robots.txt respected, per-host
throttling, redirect hops validated, size and time limits. Page content is untrusted data: it is parsed into
text and structured fields and never interpreted as instructions.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener
from urllib.robotparser import RobotFileParser

from ..db import utc_now

USER_AGENT = "EventUniverse/0.1 (research; +local)"
HTML_TYPES = {"text/html", "application/xhtml+xml"}
MAX_TEXT = 30_000


class WebError(RuntimeError):
    pass


@dataclass(frozen=True)
class WebPage:
    url: str
    final_url: str
    fetched_at: datetime
    content_hash: str
    title: str
    text: str
    meta: dict[str, str]
    links: list[tuple[str, str]]
    images: list[dict[str, str]]
    json_ld: list[dict]
    license_links: list[str] = field(default_factory=list)


class _Parser(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.text: list[str] = []
        self.title = ""
        self.meta: dict[str, str] = {}
        self.links: list[tuple[str, str]] = []
        self.images: list[dict[str, str]] = []
        self.json_ld_raw: list[str] = []
        self.license_links: list[str] = []
        self._skip = 0
        self._in_title = False
        self._in_ld = False
        self._anchor: list[str] | None = None
        self._href = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._in_ld = True
            self.json_ld_raw.append("")
            return
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content") and key not in self.meta:
                self.meta[key] = a["content"][:1000]
        elif tag in ("a", "link"):
            href = a.get("href", "")
            if "license" in a.get("rel", "").lower().split() and href:
                self.license_links.append(urljoin(self.base, href))
            if tag == "a" and href and not href.startswith(("javascript:", "mailto:", "#")):
                self._anchor, self._href = [], urljoin(self.base, href)
                if "creativecommons.org/licenses" in href or "creativecommons.org/publicdomain" in href:
                    self.license_links.append(href)
        elif tag == "img" and (a.get("src") or a.get("data-src")) and len(self.images) < 40:
            self.images.append({"url": urljoin(self.base, a.get("src") or a.get("data-src")), "alt": a.get("alt", "")[:300]})
        if tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr", "section", "article", "time"):
            self.text.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_ld:
            self._in_ld = False
        elif tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._anchor is not None:
            if len(self.links) < 150:
                self.links.append((" ".join("".join(self._anchor).split())[:200], self._href))
            self._anchor = None

    def handle_data(self, data: str) -> None:
        if self._in_ld:
            self.json_ld_raw[-1] += data
            return
        if self._skip:
            return
        if self._in_title:
            self.title += data
        self.text.append(data)
        if self._anchor is not None:
            self._anchor.append(data)


def _json_ld(raw: list[str]) -> list[dict]:
    found: list[dict] = []

    def walk(node: Any, depth: int) -> None:
        if depth > 6 or len(found) >= 20:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            found.append(node)
            for key in ("@graph", "subEvent", "event"):
                if key in node:
                    walk(node[key], depth + 1)

    for chunk in raw[:10]:
        try:
            walk(json.loads(chunk), 0)
        except ValueError:
            continue
    return found


def parse_html(url: str, body: str, fetched_at: datetime, content_hash: str = "") -> WebPage:
    parser = _Parser(url)
    parser.feed(body)
    text = "\n".join(" ".join(line.split()) for line in "".join(parser.text).splitlines())
    text = "\n".join(line for line in text.splitlines() if line)[:MAX_TEXT]
    return WebPage(url, url, fetched_at, content_hash or hashlib.sha256(body.encode("utf-8")).hexdigest(),
                   " ".join(parser.title.split())[:300], text, parser.meta, parser.links, parser.images,
                   _json_ld(parser.json_ld_raw), sorted(set(parser.license_links)))


Resolver = Callable[[str], list[str]]


def resolve_host(host: str) -> list[str]:
    return sorted({info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})


class PageReader:
    def __init__(self, *, opener: OpenerDirector | None = None, resolver: Resolver = resolve_host,
                 min_interval: float = 2.0, timeout: float = 12.0, max_bytes: int = 1_500_000,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], datetime] = utc_now):
        self.resolver = resolver
        self.opener = opener or build_opener(_CheckedRedirect(self))
        self.min_interval = min_interval
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.sleep = sleep
        self.clock = clock
        self.requests = 0
        self._robots: dict[str, RobotFileParser] = {}
        self._last: dict[str, float] = {}
        self._throttle_lock = threading.Lock()

    def check_url(self, url: str) -> str:
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            raise WebError(f"malformed URL {url!r}") from None
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
            raise WebError(f"only plain public HTTPS URLs are allowed: {url}")
        if "." not in host or host.endswith((".local", ".internal", ".localhost", ".lan")) or host == "localhost":
            raise WebError(f"host is not a public name: {host}")
        try:
            ipaddress.ip_address(host)
            raise WebError("IP-address URLs are not allowed")
        except ValueError:
            pass
        try:
            addresses = self.resolver(host)
        except OSError as exc:
            raise WebError(f"cannot resolve {host}: {exc}") from None
        if not addresses or any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
            raise WebError(f"{host} resolves to a non-public address")
        return host

    def _throttle(self, host: str) -> None:
        """At most one request per host every ``min_interval`` seconds, also when several agent workers share this
        reader: each caller reserves its own slot under the lock and waits outside it."""
        with self._throttle_lock:
            now = time.monotonic()
            slot = max(now, self._last[host] + self.min_interval) if host in self._last else now
            self._last[host] = slot
        wait = slot - time.monotonic()
        if wait > 0:
            self.sleep(wait)

    def _get(self, url: str, accept: str) -> tuple[int, str, bytes, str]:
        host = self.check_url(url)
        self._throttle(host)
        self.requests += 1
        request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                final = response.geturl()
                self.check_url(final)
                body = response.read(self.max_bytes + 1)
                if len(body) > self.max_bytes:
                    raise WebError(f"{url} exceeded {self.max_bytes} bytes")
                return response.status, response.headers.get_content_type(), body, final
        except HTTPError as exc:
            raise WebError(f"{url} returned HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise WebError(f"{url} request failed: {exc}") from None

    def _allowed(self, url: str) -> bool:
        host = urlsplit(url).hostname or ""
        if host not in self._robots:
            parser = RobotFileParser()
            try:
                _, _, body, _ = self._get(f"https://{host}/robots.txt", "text/plain")
                parser.parse(body.decode("utf-8", "replace").splitlines())
            except WebError as exc:
                if "HTTP 4" not in str(exc):
                    raise
                parser.parse([])
            self._robots[host] = parser
        return self._robots[host].can_fetch(USER_AGENT, url)

    def read(self, url: str) -> WebPage:
        self.check_url(url)
        if not self._allowed(url):
            raise WebError(f"robots.txt disallows {url}")
        _, content_type, body, final = self._get(url, "text/html")
        if content_type not in HTML_TYPES:
            raise WebError(f"{url} is not an HTML page ({content_type})")
        page = parse_html(final, body.decode("utf-8", "replace"), self.clock(), hashlib.sha256(body).hexdigest())
        return WebPage(url, final, page.fetched_at, page.content_hash, page.title, page.text, page.meta,
                       page.links, page.images, page.json_ld, page.license_links)


class _CheckedRedirect(HTTPRedirectHandler):
    max_redirections = 3

    def __init__(self, reader: PageReader):
        super().__init__()
        self.reader = reader

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        self.reader.check_url(target)
        return super().redirect_request(req, fp, code, msg, headers, target)
