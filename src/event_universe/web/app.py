"""WSGI application: routing, authentication, CSRF and role checks around the page handlers."""
from __future__ import annotations

import logging
import secrets
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import ui, views_agents as agents, views_editorial as editorial, views_intel as intel, views_ops as ops
from . import views_tickets as tickets, views_venues as venues, views_governance as governance
from . import views_platform as platform, views_website as website, views_media as media_studio
from . import views_management as management, views_lite as lite, views_golive as golive
from . import views_orchestration as orchestration
from . import views_autonomy as autonomy
from . import views_studio as studio, views_operations as operations_view
from .auth import Auth, AuthError, csrf_ok, has_role
from .http import HTTPError, Request, Response, Router, is_loopback, parse_request, serve_static, to_wsgi
from .services import ControlCenter
from .. import health
from ..config import Settings
from ..db import connect, utc_now

LOGGER = logging.getLogger("event_universe.web")
SESSION_COOKIE = "eu_session"
LOGIN_COOKIE = "eu_login"
ORBITS = ('<svg class="orbits" viewBox="0 0 200 200" aria-hidden="true"><circle cx="100" cy="100" r="12"/>'
          '<ellipse cx="100" cy="100" rx="90" ry="36"/><ellipse cx="100" cy="100" rx="90" ry="36" '
          'transform="rotate(60 100 100)"/><ellipse cx="100" cy="100" rx="90" ry="36" transform="rotate(-60 100 100)"/>'
          '<circle cx="100" cy="100" r="60" stroke-dasharray="2 6"/></svg>')


def build_router() -> Router:
    r = Router()
    r.add("GET", "/login", login_page, role=None)
    r.add("POST", "/login", login_submit, role=None)
    r.add("POST", "/logout", logout, role="viewer")
    r.add("GET", "/healthz", healthz, role=None)
    r.add("GET", "/", lite.lite_dashboard)
    r.add("GET", "/advanced", intel.dashboard)
    r.add("GET", "/events", intel.events)
    r.add("GET", "/events/{event_id}", intel.event_detail)
    r.add("POST", "/events/{event_id}/{action}", intel.event_post, role="editor")
    r.add("GET", "/venues", intel.venues)
    r.add("GET", "/venues/{venue_id}", venues.venue_detail)
    r.add("POST", "/venues/proposals/{proposal_id}/decide", venues.proposal_post, role="editor")
    r.add("POST", "/venues/{venue_id}/{action}", venues.venue_post, role="editor")
    r.add("GET", "/sources", intel.sources)
    r.add("GET", "/tickets", tickets.tickets)
    r.add("GET", "/tickets/{event_id}/{key}", tickets.ticket_detail)
    r.add("POST", "/tickets/{event_id}/{key}/{action}", tickets.ticket_post, role="editor")
    r.add("GET", "/sources/{source_id}", intel.source_detail)
    r.add("POST", "/sources/{source_id}/{action}", intel.source_post, role="admin")
    r.add("GET", "/coverage", intel.coverage)
    r.add("GET", "/quality", intel.quality)
    r.add("POST", "/quality/scan", intel.quality_scan, role="editor")
    r.add("POST", "/agents/pause", agents.agents_pause, role="admin")
    r.add("POST", "/agents/resume", agents.agents_pause, role="admin")
    r.add("GET", "/agents", agents.agents)
    r.add("GET", "/orchestration", orchestration.orchestration)
    r.add("POST", "/orchestration/run", orchestration.orchestration_run, role="admin")
    r.add("POST", "/orchestration/autopilot", orchestration.orchestration_autopilot, role="admin")
    r.add("GET", "/orchestration/state", orchestration.orchestration_state)
    r.add("POST", "/orchestration/layout", orchestration.orchestration_layout, role="admin")
    r.add("POST", "/orchestration/{target}", orchestration.orchestration_post, role="admin")
    r.add("GET", "/settings/ai", autonomy.ai_settings)
    r.add("POST", "/settings/ai", autonomy.ai_post, role="admin")
    r.add("GET", "/websources", autonomy.websources)
    r.add("GET", "/featured", autonomy.featured_admin)
    r.add("POST", "/featured/{action}", autonomy.featured_post, role="editor")
    r.add("POST", "/websources/{action}", autonomy.websources_post, role="admin")
    r.add("GET", "/agents/{agent_id}", agents.agent_detail)
    r.add("GET", "/agents/{agent_id}/versions/{version}", agents.agent_version)
    r.add("POST", "/agents/{agent_id}/{action}", agents.agent_post, role="admin")
    r.add("GET", "/tasks", agents.tasks)
    r.add("GET", "/tasks/{task_id}", agents.task_detail)
    r.add("POST", "/tasks/{task_id}/{action}", agents.task_post, role="admin")
    r.add("GET", "/workflows", agents.workflows)
    r.add("GET", "/workflows/{workflow_id}", agents.workflow_detail)
    r.add("GET", "/research", agents.research)
    r.add("GET", "/research/{research_id}", agents.research_detail)
    r.add("GET", "/activity", agents.activity)
    r.add("GET", "/editorial", editorial.editorial)
    r.add("GET", "/studio", studio.dashboard)
    r.add("GET", "/studio/article/{content_id}", studio.article)
    r.add("POST", "/studio/article/{content_id}/comment", studio.comment_post, role="editor")
    r.add("POST", "/studio/article/{content_id}/variant", studio.variant_post, role="editor")
    r.add("GET", "/studio/dossiers", studio.dossiers)
    r.add("POST", "/studio/dossiers/refresh", studio.dossiers_refresh, role="editor")
    r.add("GET", "/studio/dossier/{event_id}", studio.dossier)
    r.add("POST", "/studio/dossier/{event_id}/refresh", studio.dossier_refresh, role="editor")
    r.add("GET", "/studio/discovery", studio.discovery_page)
    r.add("GET", "/studio/trends", studio.trends)
    r.add("POST", "/studio/trends/scan", studio.trends_scan, role="editor")
    r.add("GET", "/studio/plan", studio.plan)
    r.add("POST", "/studio/plan/run", studio.plan_run, role="editor")
    r.add("GET", "/studio/brief/{brief_id}", studio.brief)
    r.add("POST", "/studio/brief/{brief_id}/commission", studio.brief_commission, role="editor")
    r.add("POST", "/studio/brief/{brief_id}/reject", studio.brief_reject, role="editor")
    r.add("GET", "/studio/images", studio.images)
    r.add("POST", "/studio/images/needs", studio.images_needs, role="editor")
    r.add("GET", "/studio/images/{request_id}", studio.image_request)
    r.add("POST", "/studio/images/{request_id}/candidate", studio.image_candidate, role="editor")
    r.add("POST", "/studio/images/{request_id}/review", studio.image_review, role="editor")
    r.add("POST", "/studio/images/{request_id}/decide", studio.image_decide, role="editor")
    r.add("GET", "/studio/distribution", studio.distribution_page)
    r.add("POST", "/studio/distribution/run", studio.distribution_run, role="editor")
    r.add("GET", "/studio/exceptions", studio.exceptions)
    r.add("GET", "/studio/ai", studio.ai_readiness)
    r.add("GET", "/editorial/calendar", editorial.calendar)
    r.add("GET", "/drafts", editorial.drafts)
    r.add("GET", "/drafts/{content_id}", editorial.draft_detail)
    r.add("POST", "/drafts/{content_id}/decide", editorial.draft_post, role="editor")
    r.add("POST", "/drafts/{content_id}/exception", governance.draft_exception_post, role="editor")
    r.add("GET", "/exceptions", governance.exceptions)
    r.add("GET", "/exceptions/{exception_id}", governance.exception_detail)
    r.add("POST", "/exceptions/{exception_id}/act", governance.exception_post, role="editor")
    r.add("POST", "/api/site-exceptions", governance.exception_api, role=None)
    r.add("GET", "/editorial/monitoring", governance.monitoring)
    r.add("GET", "/settings/providers", governance.providers)
    r.add("GET", "/settings/providers/openai", governance.openai_provider)
    r.add("GET", "/review", editorial.review)
    r.add("POST", "/review/decide", editorial.review_post, role="editor")
    r.add("GET", "/review/item", editorial.review_item)
    r.add("GET", "/review/health", editorial.review_health)
    r.add("POST", "/review/{action}", editorial.review_action, role="editor")
    r.add("GET", "/published", editorial.published)
    r.add("GET", "/media", editorial.media)
    r.add("GET", "/media/rights", editorial.rights)
    r.add("GET", "/media/{image_id}", editorial.media_detail)
    r.add("POST", "/media/{image_id}/rights", editorial.media_post, role="editor")
    r.add("GET", "/media-studio", media_studio.overview)
    r.add("GET", "/media-studio/library", media_studio.library)
    r.add("GET", "/media-studio/review", media_studio.review)
    r.add("GET", "/media-studio/events", media_studio.events)
    r.add("GET", "/media-studio/media/{media_id}", media_studio.detail)
    r.add("GET", "/media-studio/file/{media_id}/{name}", media_studio.file)
    r.add("POST", "/media-studio/upload", media_studio.upload, role="editor")
    r.add("POST", "/media-studio/media/{media_id}/rights", media_studio.rights_post, role="editor")
    r.add("POST", "/media-studio/media/{media_id}/metadata", media_studio.metadata_post, role="editor")
    r.add("POST", "/media-studio/media/{media_id}/link", media_studio.link_post, role="editor")
    r.add("POST", "/media-studio/media/{media_id}/unlink", media_studio.unlink_post, role="editor")
    r.add("POST", "/media-studio/suggestions/{suggestion_id}/{action}", media_studio.suggestion_post, role="editor")
    r.add("GET", "/scheduler", ops.scheduler)
    r.add("GET", "/operations", operations_view.operations)
    r.add("POST", "/operations/recovery/{task_id}", operations_view.recovery_post, role="editor")
    r.add("POST", "/operations/alerts/{alert_key}/ack", operations_view.alert_ack, role="editor")
    r.add("POST", "/scheduler/{action}", ops.scheduler_post, role="admin")
    r.add("GET", "/health", ops.health)
    r.add("GET", "/logs", ops.logs)
    r.add("GET", "/backups", ops.backups)
    r.add("POST", "/backups/create", ops.backups_post, role="admin")
    r.add("GET", "/sites", platform.sites_overview)
    r.add("POST", "/sites/{action}", platform.sites_post, role="admin")
    r.add("GET", "/sites/new", platform.site_new, role="admin")
    r.add("POST", "/sites/new/preview", platform.site_new_preview, role="admin")
    r.add("POST", "/sites/{site_id}/hints", platform.site_hints_post, role="admin")
    r.add("POST", "/sites/{site_id}/publish", platform.site_publish_post, role="admin")
    r.add("GET", "/sites/{site_id}", platform.site_detail)
    r.add("GET", "/sites/{site_id}/preview", platform.site_preview)
    r.add("GET", "/sites/{site_id}/theme.css", platform.site_theme)
    r.add("GET", "/geography", platform.geography_page)
    r.add("GET", "/website-preview", website.website_preview_page)
    r.add("POST", "/website-preview/token", website.preview_token, role="admin")
    r.add("POST", "/website-preview/revoke", website.revoke_tokens, role="admin")
    r.add("GET", "/geography/preview", platform.geography_preview)
    r.add("GET", "/geography/api/preview", platform.geography_api_preview)
    r.add("POST", "/geography/apply", platform.geography_apply, role="admin")
    r.add("POST", "/geography/rollback", platform.geography_rollback, role="admin")
    r.add("GET", "/platform/config", platform.config_page)
    r.add("POST", "/platform/config/draft", platform.config_draft, role="admin")
    r.add("GET", "/platform/config/revisions/{revision_id}", platform.revision_detail)
    r.add("POST", "/platform/config/revisions/{revision_id}/{action}", platform.revision_action, role="admin")
    r.add("POST", "/platform/groups/{action}", platform.groups_post, role="admin")
    # Site Management M1: central administration of what every website shares
    r.add("GET", "/management", management.overview)
    r.add("GET", "/management/legal", management.legal_page)
    r.add("GET", "/management/legal/preview", management.legal_preview)
    r.add("POST", "/management/legal/draft", management.legal_draft, role="admin")
    r.add("GET", "/management/advertising", management.advertising_page)
    r.add("POST", "/management/advertising/draft", management.advertising_draft, role="admin")
    r.add("GET", "/management/files", management.files_page)
    r.add("POST", "/management/files/draft", management.files_draft, role="admin")
    r.add("GET", "/management/seo", management.seo_page)
    r.add("POST", "/management/seo/draft", management.seo_draft, role="admin")
    r.add("GET", "/management/identity", management.identity_page)
    r.add("POST", "/management/identity/draft", management.identity_draft, role="admin")
    r.add("GET", "/management/changes", management.changes_page)
    r.add("GET", "/golive", golive.golive)
    r.add("POST", "/golive/{action}", golive.golive_post, role="admin")
    r.add("GET", "/inbox", golive.inbox, role="editor")
    r.add("POST", "/inbox/{message_id}/{action}", golive.inbox_post, role="editor")
    r.add("GET", "/settings", ops.settings)
    r.add("GET", "/settings/agents", ops.settings_agents)
    r.add("GET", "/settings/system", ops.settings_system)
    r.add("GET", "/settings/hosting", ops.settings_hosting)
    r.add("GET", "/settings/updates", ops.settings_updates)
    r.add("GET", "/settings/social", autonomy.social_settings)
    r.add("POST", "/settings/{target}", ops.settings_post, role="admin")  # also /settings/updates
    return r


# -- login ---------------------------------------------------------------------------------------------------------

def _safe_next(target: str) -> str:
    return target if target.startswith("/") and not target.startswith("//") and "\\" not in target else "/"


def _login_html(error: str = "", username: str = "", next_url: str = "/", token: str = "", online: bool = False) -> str:
    alert = f'<div class="notice err" role="alert">{ui.icon("alert")}<span>{ui.h(error)}</span></div>' if error else ""
    intro = ("Restricted access. Shadow Mode is on: nothing is published from here." if online
             else "Running locally in Shadow Mode.")
    scope = ("Restricted access · nothing is published from here" if online
             else "Local access only · nothing is published from here")
    return ui.bare_page("Sign in", f"""<div class="login">
<section class="visual">{ORBITS}
<div class="brand"><svg class="brand-mark" aria-hidden="true"><use href="{ui.SPRITE}#logo"></use></svg>
<span><span class="brand-word">EVENT UNIVERSE</span><span class="brand-sub">CONTROL CENTER</span></span></div>
<div><h1>Every event, verified before it reaches a reader.</h1>
<p>The command center for event intelligence, agent operations and editorial decisions. {intro}</p></div>
<p class="small">{scope}</p></section>
<section class="panel"><form method="post" action="/login" autocomplete="on">
<h2>Sign in</h2><p class="muted">Use the account created with <code>web user add</code>.</p>{alert}
<input type="hidden" name="login_token" value="{ui.h(token)}"><input type="hidden" name="next" value="{ui.h(next_url)}">
<div class="field"><label for="username">Username</label><input id="username" name="username" type="text" required
 autocomplete="username" autofocus value="{ui.h(username)}" maxlength="40"></div>
<div class="field"><label for="password">Password</label><input id="password" name="password" type="password" required
 autocomplete="current-password" maxlength="200"></div>
<button class="btn primary" type="submit">Sign in</button></form></section></div>""")


def _cookie(req: Request, value: str) -> tuple[str, str]:
    remote = bool(req.headers.get("cf-connecting-ip"))  # reached through the Cloudflare tunnel (always https)
    secure = "; Secure" if req.services.settings.cookie_secure or remote else ""
    return ("Set-Cookie", f"{value}; HttpOnly; SameSite=Strict{secure}")


def _login_response(req: Request, status: int = 200, **kwargs: str) -> Response:
    token = secrets.token_urlsafe(24)
    online = req.services.settings.environment != "local"
    return Response(_login_html(token=token, online=online, **kwargs), status,
                    [_cookie(req, f"{LOGIN_COOKIE}={token}; Path=/login; Max-Age=1800")])


def login_page(req: Request) -> Response:
    if req.session:
        return Response.redirect("/")
    return _login_response(req, next_url=_safe_next(req.arg("next", "/")))


def login_submit(req: Request) -> Response:
    username = req.field("username", limit=40)
    next_url = _safe_next(req.field("next", "/"))
    expected = req.cookies.get(LOGIN_COOKIE, "")
    if not expected or not secrets.compare_digest(expected, req.field("login_token")):
        return _login_response(req, 400, error="The sign-in form expired; try again.", username=username,
                               next_url=next_url)
    try:
        token, _ = req.auth.login(username, req.field("password", limit=200), req.remote_addr)
    except AuthError as exc:
        return _login_response(req, 401, error=str(exc), username=username, next_url=next_url)
    return Response(b"", 303, [("Location", next_url), _cookie(req, f"{SESSION_COOKIE}={token}; Path=/"),
                               _cookie(req, f"{LOGIN_COOKIE}=; Path=/login; Max-Age=0")])


def logout(req: Request) -> Response:
    req.auth.logout(req.cookies.get(SESSION_COOKIE))
    return Response(b"", 303, [("Location", "/login"), _cookie(req, f"{SESSION_COOKIE}=; Path=/; Max-Age=0")])


def healthz(req: Request) -> Response:
    """Unauthenticated liveness probe for a reverse proxy or uptime monitor. Reveals nothing but up/down."""
    ok = health.liveness(req.services.conn)
    return Response.json({"status": "ok" if ok else "unavailable"}, 200 if ok else 503)


# -- errors ----------------------------------------------------------------------------------------------------------

def error_page(status: int, message: str) -> Response:
    titles = {400: "Bad request", 403: "Not allowed", 404: "Not found", 405: "Method not allowed",
              413: "Too large", 415: "Unsupported form", 500: "Something went wrong"}
    title = titles.get(status, "Error")
    body = (f'<div class="planned-page">{ui.icon("alert")}<h1>{ui.h(title)}</h1><p class="muted">{ui.h(message)}</p>'
            '<a class="btn" href="/">Back to the dashboard</a></div>')
    return Response(ui.bare_page(title, f'<main class="content">{body}</main>'), status)


def _same_origin(req: Request) -> bool:
    host = req.headers.get("host", "")
    for header in ("origin", "referer"):
        value = req.headers.get(header)
        if value:
            parts = urlsplit(value)
            return parts.scheme in ("http", "https") and parts.netloc == host
    return True  # same-site cookie + CSRF token still apply; some local tools omit both headers


# -- application -------------------------------------------------------------------------------------------------

def create_app(settings: Settings, *, project_root: Path, clock: Callable[[], datetime] = utc_now,
               env: dict | None = None, task_query: Callable[[], dict] | None = None,
               task_run: Callable[[], str] | None = None,
               page_reader_factory: Callable | None = None) -> Callable:
    router = build_router()

    def handle(req: Request, conn) -> Response:
        auth = Auth(conn, clock)
        req.auth = auth
        session = auth.session(req.cookies.get(SESSION_COOKIE))
        req.session, req.user = session, session.user if session else None
        route, params = router.match(req.method, req.path)
        req.params = params
        if req.method == "POST" and not _same_origin(req):
            raise HTTPError(403, "cross-origin form submissions are refused")
        services = ControlCenter(conn, settings, project_root=project_root, clock=clock, env=env)
        services.task_query, services.task_run = task_query, task_run
        services.page_reader_factory = page_reader_factory
        req.services = services
        if route.role is None:
            return route.handler(req)
        if session is None:
            if req.method == "GET":
                return Response.redirect("/login?next=" + _safe_next(req.path))
            raise HTTPError(403, "your session has expired; sign in again")
        if req.method == "POST" and not csrf_ok(session, req.field("csrf")):
            raise HTTPError(403, "the form expired or did not come from the Control Center; reload and try again")
        if not has_role(session.user.role, route.role):
            raise HTTPError(403, f"this action needs the {route.role} role")
        return route.handler(req)

    def app(environ: dict, start_response: Callable):
        try:
            req = parse_request(environ)
            tunnel_ip = req.headers.get("cf-connecting-ip", "").strip()
            if tunnel_ip and is_loopback(req.remote_addr):
                # Through the Cloudflare tunnel (cloudflared connects from this PC). Remote use is only allowed
                # behind Cloudflare Access, which signs every request it lets through; without that header the
                # address is not protected (Access removed or misconfigured) and nothing is served.
                if not req.headers.get("cf-access-jwt-assertion"):
                    raise HTTPError(403, "Control Center er kun tilgængeligt udefra bag Cloudflare Access. Opsæt det "
                                         "under Hosting → Control Center online.")
                req.remote_addr = tunnel_ip[:64]
            elif settings.trust_proxy and is_loopback(req.remote_addr):
                # Only the local reverse proxy is trusted; it appends the real client as the last entry.
                forwarded = req.headers.get("x-forwarded-for", "").split(",")[-1].strip()
                if forwarded:
                    req.remote_addr = forwarded[:64]
            if req.path.startswith("/static/"):
                if req.method != "GET":
                    raise HTTPError(405)
                return to_wsgi(serve_static(req.path), start_response)
        except HTTPError as exc:
            return to_wsgi(error_page(exc.status, exc.message), start_response)
        # Web requests never create a database: a missing file means a misconfigured or unprepared installation.
        if str(settings.database_path) != ":memory:" and not Path(settings.database_path).exists():
            return to_wsgi(error_page(503, "The database file does not exist. Create it with the migrate command "
                                           "before starting the web server."), start_response)
        conn = connect(settings.database_path)
        try:
            response = handle(req, conn)
        except HTTPError as exc:
            response = error_page(exc.status, exc.message)
        except Exception:  # never leak tracebacks to the browser
            LOGGER.exception("unhandled error on %s %s", req.method, req.path)
            response = error_page(500, "The error was logged. Database changes are transactional and were rolled "
                                       "back if the action did not finish.")
        finally:
            conn.close()
        return to_wsgi(response, start_response)

    return app
