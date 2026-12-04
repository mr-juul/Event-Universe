"""Shared helpers for page handlers."""
from __future__ import annotations

from typing import Callable

from . import ui
from .auth import has_role
from .http import HTTPError, Request, Response
from .services import ControlCenter, ServiceError

OPTIONAL_REVIEW_KINDS = ("venue", "low_confidence", "ticket")


def cc(req: Request) -> ControlCenter:
    return req.services


def can(req: Request, role: str) -> bool:
    return req.user is not None and has_role(req.user.role, role)


def actor(req: Request) -> str:
    return f"user:{req.user.username}"


def render(req: Request, title: str, body: str, crumbs: tuple = ()) -> Response:
    services = cc(req)
    # The menu counts what needs a person; optional quality work (venue coordinates, facts an agent could not
    # confirm, ticket links found by agents) never keeps an event off a site and is not counted.
    counts = {"reviews": sum(1 for i in services.review_queue() if i["kind"] not in OPTIONAL_REVIEW_KINDS),
              "exceptions": services.scalar("SELECT COUNT(*) FROM site_exceptions WHERE status IN ('requested', "
                                            "'awaiting_review', 'under_review', 'escalated')"),
              "inbox": services.scalar("SELECT COUNT(*) FROM contact_messages WHERE status = 'new'")}
    live = services.scalar("SELECT COUNT(*) FROM config_revisions WHERE kind = 'settings' AND status = 'active' AND "
                           "scope LIKE 'site:%' AND json_extract(data_json, '$.public_status') = 'live'")
    return Response(ui.layout(req, title, body, crumbs=crumbs, counts=counts,
                              shadow_mode=services.settings.shadow_mode, live_sites=live or 0))


def filters(req: Request, *names: str) -> dict[str, str]:
    return {name: req.arg(name) for name in names if req.arg(name)}


def found(fn: Callable, *args):
    try:
        return fn(*args)
    except (ServiceError, ValueError):
        raise HTTPError(404) from None


def act(back: str, fn: Callable[[], str]) -> Response:
    """Run a command; report its outcome on the page we came from."""
    try:
        return Response.redirect(back, notice=fn())
    except ValueError as exc:  # ServiceError and validated domain errors carry user-safe messages
        return Response.redirect(back, error=str(exc))
