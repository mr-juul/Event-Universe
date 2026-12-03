"""Local server for the public website engine: threaded, loopback only (as the Control Center). Access logs omit
query strings so preview tokens and searches never reach the log file. Production serving is described in
docs/PUBLIC_WEBSITE_ENGINE.md (hardened WSGI server behind a TLS proxy)."""
from __future__ import annotations

import logging
from typing import Any, Callable
from wsgiref.simple_server import WSGIRequestHandler, make_server

from ..web.http import _ThreadingServer, is_loopback

LOGGER = logging.getLogger("event_universe.public")


class _Handler(WSGIRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        LOGGER.info("%s %s %s", self.command, self.path.split("?", 1)[0][:200], args[1] if len(args) > 1 else "")


def serve(app: Callable, host: str = "127.0.0.1", port: int = 8800) -> None:
    if not is_loopback(host):
        raise ValueError("the local website server only binds to the loopback interface")
    with make_server(host, port, app, server_class=_ThreadingServer, handler_class=_Handler) as server:
        server.serve_forever()
