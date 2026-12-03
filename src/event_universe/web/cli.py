"""`python -m event_universe web ...`: run the Control Center and manage its local users."""
from __future__ import annotations

import argparse
import getpass
import os
import sqlite3
import sys
from typing import Any

from .. import operations, wintask
from ..config import Settings
from .auth import ROLES, Auth


def add_parsers(commands: argparse._SubParsersAction) -> None:
    web = commands.add_parser("web", help="Control Center web interface").add_subparsers(dest="web_command",
                                                                                         required=True)
    serve = web.add_parser("serve", help="serve the Control Center on the loopback interface")
    serve.add_argument("--host", default="127.0.0.1", help="loopback address only (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8765)
    user = web.add_parser("user", help="manage Control Center users").add_subparsers(dest="user_command",
                                                                                     required=True)
    add = user.add_parser("add", help="create a user; the password is read from the terminal (or stdin)")
    add.add_argument("username")
    add.add_argument("--role", choices=ROLES, default="viewer")
    add.add_argument("--display-name", default="")
    user.add_parser("list")
    for name in ("passwd", "disable", "enable"):
        user.add_parser(name).add_argument("username")
    site = web.add_parser("site", help="who may raise site exceptions").add_subparsers(dest="site_command",
                                                                                   required=True)
    member = site.add_parser("member-add", help="let an editor raise exceptions for one site")
    member.add_argument("username")
    member.add_argument("site", help="site id or domain")
    site.add_parser("members", help="list site memberships")
    token = site.add_parser("token-issue", help="issue a service token bound to one site (shown once)")
    token.add_argument("site", help="site id or domain")
    token.add_argument("--label", required=True)
    site.add_parser("tokens", help="list service tokens (never the secret)")
    site.add_parser("token-revoke", help="revoke a service token by id").add_argument("token_id", type=int)
    providers = web.add_parser("providers", help="AI provider profiles, OpenAI connectivity, usage and budget")
    pcmd = providers.add_subparsers(dest="providers_command")
    pcmd.add_parser("status", help="provider states and routing (read-only, no network)")
    openai_cmd = pcmd.add_parser("openai", help="OpenAI API provider").add_subparsers(dest="openai_command",
                                                                                     required=True)
    test = openai_cmd.add_parser("test", help="one minimal paid connectivity test (structured Danish reply)")
    test.add_argument("--again", action="store_true", help="run although a test already succeeded (spends again)")
    openai_cmd.add_parser("activate", help="mark the provider available (needs a successful test; routes untouched)")
    openai_cmd.add_parser("disable", help="mark the provider disabled")
    usage = pcmd.add_parser("usage", help="recent AI requests, tokens and costs (read-only)")
    usage.add_argument("--limit", type=int, default=20)
    budget = pcmd.add_parser("budget", help="show AI budget ceilings; --lower can only reduce one")
    budget.add_argument("--lower", nargs=2, metavar=("KEY", "USD"),
                        help="phase7_total_usd | phase71_test_usd | per_request_usd")
    reconcile = pcmd.add_parser("reconcile", help="record the dashboard cost of a request whose cost is unknown")
    reconcile.add_argument("request_id")
    reconcile.add_argument("--cost", type=float, required=True, help="USD observed in the OpenAI usage dashboard")
    reconcile.add_argument("--note", required=True, help="where the figure came from")
    legacy = web.add_parser("legacy-holds", help="explain pre-Phase-6 holds from stored evidence (dry run by default)")
    legacy.add_argument("--apply", action="store_true", help="record the result (never changes the draft status)")


def _read_password(prompt: str = "Password: ") -> str:
    if sys.stdin.isatty():
        first = getpass.getpass(prompt)
        if getpass.getpass("Repeat: ") != first:
            raise ValueError("passwords do not match")
        return first
    return sys.stdin.readline().rstrip("\r\n")


def _providers(args: argparse.Namespace, conn: sqlite3.Connection, env=None) -> Any:
    """Provider commands. Output never contains a credential: only whether the variable is present."""
    from .. import ai_budget
    from ..agents import openai_provider as oa
    from ..agents.provider_registry import ROLE_OF_AGENT, ProviderRegistry

    env = os.environ if env is None else env
    registry = ProviderRegistry(conn, env=env)
    command = getattr(args, "providers_command", None) or "status"
    if command == "status":
        out = {"profiles": [{"profile": a["profile"].profile_id, "kind": a["profile"].kind,
                             "active": a["profile"].active, "available": a["available"], "reason": a["reason"],
                             "roles": a["roles"], "calls": a["calls"]} for a in registry.availability()],
               "agents": {agent: registry.resolve(agent)[1] for agent in ROLE_OF_AGENT}}
        profile = next((pr for pr in registry.profiles() if pr.kind == oa.KIND), None)
        if profile is not None:
            state, why = oa.provider_state(conn, profile, env)
            out["openai"] = {"state": state, "explanation": why, "model": profile.model,
                             "credential": f"{profile.auth_ref} " + ("present" if (env.get(profile.auth_ref or "")
                                                                                  or "").strip() else "missing"),
                             "agent_calls_authorized": ai_budget.agent_calls_authorized(conn),
                             "note": "connectivity is not agent activation; no role routes to OpenAI"}
        return out
    if command == "usage":
        return {"summary": ai_budget.summary(conn),
                "requests": [{k: r[k] for k in ("request_id", "purpose", "model", "status", "cost_status",
                                                "reserved_usd", "actual_usd", "input_tokens", "output_tokens",
                                                "provider_request_id", "error_class", "error_message", "created_at")}
                             for r in ai_budget.recent(conn, max(1, min(args.limit, 200)))]}
    if command == "budget":
        if args.lower:
            ai_budget.lower_limit(conn, args.lower[0], float(args.lower[1]), actor="cli")
        return ai_budget.summary(conn)
    if command == "reconcile":
        ai_budget.reconcile(conn, args.request_id, actual_usd=args.cost, note=args.note, actor="cli")
        return {"reconciled": args.request_id, "budget": ai_budget.summary(conn)}
    profile = registry.profile("openai")
    if args.openai_command == "activate":
        oa.set_active(conn, profile.profile_id, True, actor="cli")
        return {"active": True, "routes": registry.routes(), "note": "no role routes to OpenAI"}
    if args.openai_command == "disable":
        oa.set_active(conn, profile.profile_id, False, actor="cli")
        return {"active": False}
    provider = oa.OpenAIProvider(conn, profile, env=env)
    if not provider.credential_present():
        raise ValueError(f"{profile.auth_ref} is not set. Set it as a user environment variable (Windows: 'Edit "
                         f"environment variables for your account'), then open a new terminal. Nothing was sent.")
    return oa.run_smoke_test(conn, provider, actor="cli", again=args.again)


def run(args: argparse.Namespace, conn: sqlite3.Connection, settings: Settings, project_root) -> Any:
    if args.command != "web":
        return NotImplemented
    if args.web_command == "serve":
        from .app import create_app
        from .http import serve

        problems = settings.problems() if settings.environment != "local" else []
        if problems:
            raise ValueError("refusing to start the Control Center: " + "; ".join(problems))
        operations.configure_logging(settings.logs)
        windows = os.name == "nt"
        app = create_app(settings, project_root=project_root, task_query=wintask.query if windows else None,
                         task_run=wintask.run_now if windows else None)
        print(f"Event Universe Control Center on http://{args.host}:{args.port}/  (Ctrl+C to stop)", flush=True)
        try:
            serve(app, args.host, args.port)
        except KeyboardInterrupt:
            pass
        return {"stopped": True}
    if args.web_command == "providers":
        return _providers(args, conn)
    if args.web_command == "legacy-holds":
        from ..agents.settings import AgentSettings
        from ..editorial_governance import reconstruct_legacy_holds

        return {"applied": args.apply, "holds": reconstruct_legacy_holds(
            conn, actor="cli", max_revisions=int(AgentSettings(conn).get("max_revisions")), apply=args.apply)}
    if args.web_command == "site":
        from ..site_exceptions import SiteExceptions

        service = SiteExceptions(conn)
        command = args.site_command
        if command == "members":
            return [dict(r) for r in conn.execute("SELECT m.username, s.domain, m.added_at FROM site_members m JOIN "
                                                  "sites s ON s.site_id = m.site_id ORDER BY 1, 2")]
        if command == "tokens":
            return [dict(r) for r in conn.execute("SELECT t.token_id, s.domain, t.label, t.created_at, t.revoked_at "
                                                  "FROM site_service_tokens t JOIN sites s ON s.site_id = t.site_id "
                                                  "ORDER BY t.token_id")]
        if command == "token-revoke":
            service.revoke_token(args.token_id, actor="cli")
            return {"revoked": args.token_id}
        row = conn.execute("SELECT site_id FROM sites WHERE site_id = ? OR domain = ?", (args.site, args.site)).fetchone()
        if row is None:
            raise ValueError(f"unknown site {args.site}")
        if command == "member-add":
            service.add_member(args.username.lower(), row["site_id"], actor="cli")
            return {"member": args.username.lower(), "site": row["site_id"]}
        token = service.issue_token(row["site_id"], args.label, actor="cli")
        return {"site": row["site_id"], "token": token,
                "note": "shown once; only its SHA-256 digest is stored. Send as 'Authorization: Bearer <token>'."}
    auth = Auth(conn)
    command = args.user_command
    if command == "list":
        return auth.users()
    if command == "add":
        user = auth.add_user(args.username, _read_password(), role=args.role, display_name=args.display_name,
                             actor="cli")
        return {"created": user.username, "role": user.role}
    if command == "passwd":
        auth.set_password(args.username, _read_password("New password: "), actor="cli")
        return {"password_changed": args.username.lower()}
    auth.set_disabled(args.username, command == "disable", actor="cli")
    return {"username": args.username.lower(), "disabled": command == "disable"}
