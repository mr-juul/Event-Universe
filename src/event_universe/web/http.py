"""Minimal, dependency-free WSGI core for the Control Center: routing, requests, responses, static files and
security headers. Served by a threaded wsgiref server bound to the loopback interface only."""
from __future__ import annotations

import ipaddress
import json
import logging
import mimetypes
import re
import socketserver
import traceback
from dataclasses import dataclass, field
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, urlencode
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

LOGGER = logging.getLogger("event_universe.web")
STATIC_DIR = Path(__file__).with_name("static")
MAX_BODY = 512 * 1024
MAX_UPLOAD = 16 * 1024 * 1024
UPLOAD_PATHS = frozenset({"/media-studio/upload"})  # the only endpoints that accept multipart/form-data
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' https: data:; "
       "font-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; "
       "object-src 'none'")


class HTTPError(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(message or HTTPStatus(status).phrase)
        self.status = status
        self.message = message or HTTPStatus(status).phrase


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, list[str]]
    form: dict[str, list[str]]
    cookies: dict[str, str]
    headers: dict[str, str]
    remote_addr: str
    params: dict[str, str] = field(default_factory=dict)
    user: Any = None
    session: Any = None
    services: Any = None
    auth: Any = None
    files: dict[str, tuple[str, bytes]] = field(default_factory=dict)  # field -> (client filename, bytes)

    def arg(self, name: str, default: str = "") -> str:
        values = self.query.get(name)
        return values[0].strip()[:500] if values else default

    def field(self, name: str, default: str = "", limit: int = 10000) -> str:
        values = self.form.get(name)
        return values[0][:limit] if values else default

    def int_arg(self, name: str, default: int, low: int = 1, high: int = 10_000) -> int:
        try:
            return max(low, min(high, int(self.arg(name, str(default)))))
        except ValueError:
            return default

    def url_with(self, **changes: Any) -> str:
        query = {k: v[0] for k, v in self.query.items() if v and k not in ("notice", "error")}
        query.update({k: v for k, v in changes.items() if v not in (None, "")})
        for key, value in changes.items():
            if value in (None, ""):
                query.pop(key, None)
        return self.path + ("?" + urlencode(query) if query else "")


@dataclass
class Response:
    body: bytes | str = b""
    status: int = 200
    headers: list[tuple[str, str]] = field(default_factory=list)
    content_type: str = "text/html; charset=utf-8"

    @classmethod
    def redirect(cls, location: str, **message: str) -> "Response":
        if message:
            location += ("&" if "?" in location else "?") + urlencode({k: v[:300] for k, v in message.items()})
        if not location.startswith("/") or location.startswith("//"):
            location = "/"  # never redirect off-site
        return cls(b"", 303, [("Location", location)])

    @classmethod
    def json(cls, data: Any, status: int = 200) -> "Response":
        return cls(json.dumps(data, default=str), status, content_type="application/json")


Handler = Callable[[Request], Response]


@dataclass
class Route:
    method: str
    pattern: re.Pattern
    handler: Handler
    role: str | None  # None: public; otherwise minimum role


class Router:
    def __init__(self) -> None:
        self.routes: list[Route] = []

    def add(self, method: str, path: str, handler: Handler, role: str | None = "viewer") -> None:
        regex = "^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[A-Za-z0-9_:.@-]{1,120})", path) + "$"
        self.routes.append(Route(method, re.compile(regex), handler, role))

    def match(self, method: str, path: str) -> tuple[Route, dict[str, str]]:
        allowed = False
        for route in self.routes:
            found = route.pattern.match(path)
            if found:
                if route.method == method:
                    return route, found.groupdict()
                allowed = True
        raise HTTPError(405 if allowed else 404)


def parse_request(environ: dict) -> Request:
    method = environ.get("REQUEST_METHOD", "GET").upper()
    query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    form: dict[str, list[str]] = {}
    files: dict[str, tuple[str, bytes]] = {}
    path = environ.get("PATH_INFO", "/") or "/"
    if method == "POST":
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            raise HTTPError(400) from None
        content_type = environ.get("CONTENT_TYPE", "")
        multipart = content_type.startswith("multipart/form-data") and path in UPLOAD_PATHS
        if length < 0 or length > (MAX_UPLOAD if multipart else MAX_BODY):
            raise HTTPError(413)
        if multipart:
            form, files = _parse_multipart(content_type, environ["wsgi.input"].read(length) if length else b"")
        elif not content_type.startswith("application/x-www-form-urlencoded"):
            raise HTTPError(415, "forms must be URL-encoded")
        else:
            body = environ["wsgi.input"].read(length).decode("utf-8", "replace") if length else ""
            form = parse_qs(body, keep_blank_values=True)
    cookie = SimpleCookie()
    try:
        cookie.load(environ.get("HTTP_COOKIE", ""))
    except Exception:  # malformed cookies are ignored
        cookie = SimpleCookie()
    headers = {k[5:].replace("_", "-").lower(): v for k, v in environ.items() if k.startswith("HTTP_")}
    return Request(method, path, query, form,
                   {k: m.value for k, m in cookie.items()}, headers, environ.get("REMOTE_ADDR", ""), files=files)


def _parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, list[str]], dict[str, tuple[str, bytes]]]:
    """Strict multipart parser (stdlib email): at most 20 parts, one file per field, text fields capped."""
    from email.parser import BytesParser
    from email.policy import HTTP

    message = BytesParser(policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1", "replace") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    if not message.is_multipart():
        raise HTTPError(400, "invalid multipart body")
    form: dict[str, list[str]] = {}
    files: dict[str, tuple[str, bytes]] = {}
    parts = list(message.iter_parts())
    if len(parts) > 20:
        raise HTTPError(400, "too many parts")
    for part in parts:
        if part.get_content_disposition() != "form-data":
            continue
        name = (part.get_param("name", header="content-disposition") or "")[:100]
        if not name:
            continue
        payload = part.get_payload(decode=True) or b""
        filename = part.get_filename()
        if filename is not None:
            if name in files:
                raise HTTPError(400, "one file per field")
            files[name] = (filename.replace("\\", "/").rsplit("/", 1)[-1][:200], payload)
        else:
            if len(payload) > 20000:
                raise HTTPError(413)
            form.setdefault(name, []).append(payload.decode("utf-8", "replace"))
    return form, files


def security_headers(response: Response) -> list[tuple[str, str]]:
    headers = [("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"),
               ("X-Frame-Options", "DENY"), ("Referrer-Policy", "same-origin"),
               ("Cross-Origin-Opener-Policy", "same-origin"),
               ("Permissions-Policy", "camera=(), microphone=(), geolocation=()")]
    if not any(k.lower() == "cache-control" for k, _ in response.headers):
        headers.append(("Cache-Control", "no-store"))
    return headers


def serve_static(path: str) -> Response:
    name = path[len("/static/"):]
    if not re.fullmatch(r"[a-z0-9_-]+\.(css|js|svg|ico|png)", name):
        raise HTTPError(404)
    file = STATIC_DIR / name
    if not file.is_file():
        raise HTTPError(404)
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if kind.startswith("text/") or kind in ("application/javascript", "image/svg+xml"):
        kind += "; charset=utf-8"
    return Response(file.read_bytes(), 200, [("Cache-Control", "private, max-age=300")], kind)


def to_wsgi(response: Response, start_response: Callable) -> Iterable[bytes]:
    body = response.body.encode("utf-8") if isinstance(response.body, str) else response.body
    status = f"{response.status} {HTTPStatus(response.status).phrase}"
    headers = [("Content-Type", response.content_type), ("Content-Length", str(len(body)))]
    headers += response.headers + security_headers(response)
    start_response(status, headers)
    return [body]


def format_exception() -> str:
    return "".join(traceback.format_exc(limit=8))


class _ThreadingServer(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        LOGGER.info("%s %s", self.address_string(), format % args)


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def serve(app: Callable, host: str = "127.0.0.1", port: int = 8765) -> None:
    if not is_loopback(host):
        raise ValueError("the Control Center only binds to the loopback interface (127.0.0.1); remote access "
                         "needs a separate security design")
    with make_server(host, port, app, server_class=_ThreadingServer, handler_class=_QuietHandler) as server:
        LOGGER.info("Control Center on http://%s:%s/", host, port)
        server.serve_forever()
