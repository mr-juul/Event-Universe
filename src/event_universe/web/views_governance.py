"""Phase 6 editorial-governance presentation: central decision panel, decision log, per-site eligibility,
site exceptions on the draft page, governance labels, the Site Exceptions section and editorial monitoring."""
from __future__ import annotations

from . import ui
from .base import act, can, cc, found, render
from .http import HTTPError, Request, Response
from .ui import h
from ..editorial_governance import MANDATORY_CHECKS, PROVENANCE, reason_label
from ..eligibility import RESULTS
from ..site_exceptions import ACTION_LABELS, ACTIONS, OPEN, REASONS, SEVERITIES, STATUSES, RateLimited

RESULT_TONE = {"eligible": "ok", "blocked_central": "warn", "blocked_site": "", "blocked_exception": "bad",
               "blocked_requirements": "warn"}
EXCEPTION_TONE = {"requested": "warn", "awaiting_review": "warn", "under_review": "info", "resolved_allow": "ok",
                  "resolved_block": "bad", "escalated": "bad", "withdrawn": ""}
SEVERITY_TONE = {"low": "", "medium": "info", "high": "warn", "critical": "bad"}
GOVERNANCE_STATUSES = (("processing", "Processing"), ("approved", "Approved"), ("unresolved", "Held for human review"),
                       ("revision_requested", "Revision requested"), ("rejected", "Rejected"))


def governance_label(status: str, mode: str | None) -> str:
    if status in ("drafting", "in_review"):
        return ui.badge("processing", "info", text="Processing")
    if status == "approved":
        return ui.badge("approved", "ok", text="Automatically approved" if mode != "human" else "Approved by a person")
    if status == "unresolved":
        return ui.badge("unresolved", "warn", text="Held for human review")
    if status == "revision_requested":
        return ui.badge("revision_requested", "warn", text="Revision requested")
    return ui.badge(status)


def central_decision(req: Request, cid: str, item: dict, summary: dict | None, failed: list[str], review: dict | None,
                     editor: bool) -> str:
    status = item["status"]
    lock = ('<p class="small muted">' + ui.icon("lock", "sm") + " Editorial approval makes an article eligible for "
            "future distribution. It never publishes anything.</p>")
    when = (f'{ui.fmt_time(summary["decided_at"], seconds=True)} by {h(summary["actor"])}' if summary else "")
    reasons = "".join(f"<li>{h(r)}</li>" for r in (summary or {}).get("reason_labels", []))

    def human_form(buttons: str, help_text: str) -> str:
        return ui.post_form(req, f"/drafts/{cid}/decide",
                            ui.field("note", "Note", kind="textarea", placeholder=help_text)
                            + f'<div class="decision"><div class="row">{buttons}</div></div>', cls="")

    if status == "approved":
        automatic = bool(summary and summary["automatic"])
        body = (f'<div class="notice ok">{ui.icon("check")}<span><strong>'
                + ("Automatically approved by the central editorial engine" if automatic else "Approved by a person")
                + f"</strong><br>{when}</span></div>"
                + ("<p class=\"small\">All mandatory Editor-in-Chief checks passed. No human approval is needed.</p>"
                   if automatic else "") + lock)
        if editor:
            body += ('<details class="disclosure"><summary>Exception: reopen for central review</summary>'
                     + human_form(ui.button("Reopen for review", kind="ghost", icon_name="refresh", name="decision",
                                            value="reopen"),
                                  "Only for a genuine problem with the article itself. A note is required.")
                     + "</details>")
        return ui.card("Central editorial decision", body)
    if status == "unresolved":
        body = (f'<div class="notice warn">{ui.icon("alert")}<span><strong>Held for human review</strong><br>{when}'
                f"</span></div>" + (f'<p class="small">Why a person is needed:</p><ul class="small">{reasons}</ul>'
                                    if reasons else ""))
        if editor:
            buttons = (ui.button("Approve", kind="good", icon_name="check", name="decision", value="approve",
                                 disabled=bool(failed) or not review)
                       + ui.button("Request revision", icon_name="edit", name="decision", value="revise")
                       + ui.button("Reject", kind="danger", icon_name="x", name="decision", value="reject"))
            body += human_form(buttons, "Required for reject and revision requests; describe exactly what to change.")
            if failed:
                body += f'<p class="small">Approval stays blocked while checks fail: {h(", ".join(failed))}</p>'
        return ui.card("Human review required", body + lock)
    if status == "rejected":
        body = f'<p>{ui.badge("rejected")} {when}</p>' + (f'<ul class="small">{reasons}</ul>' if reasons else "")
        if editor:
            body += ('<details class="disclosure"><summary>Exception: reopen for central review</summary>'
                     + human_form(ui.button("Reopen for review", kind="ghost", icon_name="refresh", name="decision",
                                            value="reopen"), "Why should this be reconsidered?") + "</details>")
        return ui.card("Central editorial decision", body)
    text = {"drafting": "The journalist is writing the draft.",
            "in_review": "The draft is with SEO, GEO and the Editor-in-Chief. It is approved automatically if every "
                         "mandatory check passes.",
            "revision_requested": "The Editor-in-Chief asked for a revision; the journalist revises it automatically "
                                  "and the checks run again."}.get(status, "")
    return ui.card("Processing", f'<p>{governance_label(status, None)}</p><p class="small">{h(text)}</p>'
                                 + (f'<ul class="small">{reasons}</ul>' if reasons else "") + lock)


def decision_log(decisions: list[dict]) -> str:
    return ui.table(["When", "Decision", "Mode", "By", "Reasons"], (
        [ui.fmt_time(x["decided_at"]), ui.badge(x["status"]),
         ui.badge(x["mode"], "info" if x["mode"] == "automatic" else "accent")
         + (f'<div class="small muted">{h(PROVENANCE.get(x.get("provenance"), ""))}</div>'
            if x.get("provenance", "recorded") != "recorded" else ""), h(x["actor"]),
         f'<span class="small">{h("; ".join(reason_label(r["code"]) + (": " + r["detail"] if r.get("detail") else "") for r in x["reasons"]) or x["note"])}</span>']
        for x in decisions), empty_text="No central decision yet")


FACT_TONE = {"verified": "ok", "unverified": "warn", "conflict": "bad", "missing": ""}


def facts_table(facts: dict[str, list[dict]]) -> str:
    rows = []
    for event_facts in facts.values():
        for f in event_facts:
            source = f["source"] or {}
            where = ui.ext_link(source["url"], source.get("publisher") or source["url"]) if source.get("url") \
                else h(source.get("publisher") or source.get("ref") or "—")
            notes = [f'{len(f["conflict"])} conflicting report(s): ' + "; ".join(
                f'{x.get("value")} ({x.get("authority")})' for x in f["conflict"][:3])] if f["conflict"] else []
            if f["variants"]:
                notes.append(f'{len(f["variants"])} lower-authority variant(s)')
            rows.append([h(f["label"]) + (' <span class="tag">essential</span>' if f["essential"] else ""),
                         f'<span class="small">{h(str(f["claim"])[:90])}</span>',
                         ui.badge(f["status"], FACT_TONE[f["status"]]), h(f["authority"]), where,
                         ui.fmt_time(f["observed_at"]),
                         f'<span class="small">{h("; ".join(notes) or f["provenance"].get("basis", ""))}</span>'])
    return ui.table(["Fact", "Claim", "Status", "Authority", "Source", "Observed", "Conflicts / provenance"], rows,
                    empty_text="No facts")


def eligibility_table(rows: list[dict]) -> str:
    return ui.table(["Site", "Result", "Why"], (
        [h(r["domain"]), ui.badge(r["result"], RESULT_TONE[r["result"]], text=r["label"]),
         f'<span class="small">{h(r["explanation"])}</span>'] for r in rows), empty_text="No sites configured")


def exceptions_card(req: Request, cid: str, item: dict, exceptions: list[dict]) -> str:
    s = cc(req)
    rows = "".join(f'<li>{ui.badge(e["status"], EXCEPTION_TONE[e["status"]], text=STATUSES[e["status"]])} '
                   f'<a href="/exceptions/{e["exception_id"]}">#{e["exception_id"]} {h(e["domain"])}</a> '
                   f'<span class="small muted">{h(REASONS[e["reason"]])} · {h(e["severity"])}</span></li>'
                   for e in exceptions)
    form = ""
    sites = [] if not req.user else s.member_sites(req.user)
    if can(req, "editor") and sites and item["status"] == "approved":
        form = ('<details class="disclosure"><summary>Request a site exception</summary>'
                + ui.post_form(req, f"/drafts/{cid}/exception",
                               ui.select("site_id", "Destination site", [(x["site_id"], x["domain"]) for x in sites],
                                         blank=None)
                               + ui.select("reason", "Reason", list(REASONS.items()), blank=None)
                               + ui.select("severity", "Severity", [(x, x) for x in SEVERITIES], "medium", blank=None)
                               + ui.field("explanation", "Explanation", kind="textarea", required=True,
                                          help_text="At least 40 characters: what is the concern for this site?")
                               + ui.field("evidence", "Evidence (optional)", kind="textarea")
                               + ui.button("Request review for this site", icon_name="alert"), cls="")
                + '<p class="small muted">Blocks distribution to this site only. The central editorial status does '
                  "not change.</p></details>")
    return ui.card("Site exceptions", (f'<ul class="list">{rows}</ul>' if rows else
                                       '<p class="small muted">No site has raised a concern.</p>') + form)


# -- Site Exceptions section ---------------------------------------------------------------------------------------

def exceptions(req: Request) -> Response:
    s = cc(req)
    status = req.arg("status", "open")
    rows = s.exceptions(status if status != "all" else "")
    tabs = ui.tabs([(label, f"/exceptions?status={key}", status == key) for key, label in
                    (("open", "Open"), ("resolved_block", "Blocked"), ("resolved_allow", "Allowed"),
                     ("escalated", "Escalated"), ("withdrawn", "Withdrawn"), ("all", "All"))])
    table = ui.table(["Site", "Article", "Reason", "Severity", "Status", "Waiting", "Distribution now"], (
        [h(r["domain"]),
         f'<a href="/exceptions/{r["exception_id"]}">{h(r["headline"] or r["content_id"])}</a>'
         f'<div class="small muted">{h(r["explanation"][:140])}</div>',
         h(REASONS[r["reason"]]), ui.badge(r["severity"], SEVERITY_TONE[r["severity"]]),
         ui.badge(r["status"], EXCEPTION_TONE[r["status"]], text=STATUSES[r["status"]]),
         ui.ago(r["requested_at"], s.clock()),
         ui.badge(r["distribution_now"], RESULT_TONE[r["distribution_now"]], text=RESULTS[r["distribution_now"]])]
        for r in rows), empty_text="No site exceptions", empty_hint="Sites raise exceptions only for real concerns.")
    body = (ui.page_head("Site exceptions", eyebrow="EDITORIAL STUDIO",
                         text="Concerns raised by destination sites about one article for one site. An exception "
                              "blocks distribution to that site only and never changes the central editorial status.")
            + tabs + ui.card("", table, flush=True))
    return render(req, "Site exceptions", body, (("Site exceptions", ""),))


def exception_detail(req: Request) -> Response:
    s = cc(req)
    d = found(s.exception_detail, req.params["exception_id"])
    x = d["exception"]
    status = x["status"]
    info = ui.kv([
        ("Article", ui.link(f'/drafts/{x["content_id"]}', d["headline"] or x["content_id"])),
        ("Central editorial status", ui.badge(d["central"]["status"]) + ' <span class="small muted">independent of '
                                                                       "this exception</span>"),
        ("Site", h(x["domain"])), ("Reason", h(REASONS[x["reason"]])),
        ("Severity", ui.badge(x["severity"], SEVERITY_TONE[x["severity"]])),
        ("Explanation", h(x["explanation"])), ("Evidence", h(x["evidence"] or "—")),
        ("Requested", f'{ui.fmt_time(x["requested_at"])} by {h(x["requested_by"])} ({h(x["requested_via"])})'),
        ("Distribution when requested", h(RESULTS.get(x["distribution_at_request"], x["distribution_at_request"]))),
        ("Distribution now", ui.badge(d["eligibility"]["result"], RESULT_TONE[d["eligibility"]["result"]],
                                      text=d["eligibility"]["label"])
                             + f' <span class="small muted">{h(d["eligibility"]["explanation"])}</span>'),
        ("Status", ui.badge(status, EXCEPTION_TONE[status], text=STATUSES[status])),
        ("Resolution", h(x["resolution_note"] or "—")),
    ])
    history = ui.table(["When", "Action", "Status", "By", "Explanation"], (
        [ui.fmt_time(e["occurred_at"]), h(ACTION_LABELS.get(e["action"], e["action"])),
         f'{h(STATUSES.get(e["from_status"] or "", "—"))} → {h(STATUSES[e["to_status"]])}', h(e["actor"]),
         f'<span class="small">{h(e["note"])}</span>'] for e in d["events"]))
    panel = ""
    if can(req, "editor") and status in OPEN:
        available = [a for a, (allowed, _, side) in ACTIONS.items() if side == "reviewer" and status in allowed]
        requester = x["requested_by"] == f"user:{req.user.username}" or can(req, "admin")
        if requester:
            available += [a for a, (allowed, _, side) in ACTIONS.items() if side == "requester" and status in allowed]
        panel = ui.card("Decision", ui.post_form(
            req, f'/exceptions/{x["exception_id"]}/act',
            ui.select("action", "Action", [(a, ACTION_LABELS[a]) for a in available], blank=None)
            + ui.field("note", "Explanation", kind="textarea", required=True,
                       help_text="Required for every decision and recorded in the audit log.")
            + ui.button("Record decision", kind="primary", icon_name="check"), cls="")
            + '<p class="small muted">Escalating starts a separate central editorial review of the article.</p>')
    body = (ui.page_head(f'Exception #{x["exception_id"]} · {x["domain"]}', eyebrow="SITE EXCEPTION",
                         text=ui.badge(status, EXCEPTION_TONE[status], text=STATUSES[status]))
            + '<div class="split"><div class="stack">' + ui.card("Request", info)
            + ui.card("Review history", history, flush=True)
            + f'</div><div class="stack">{panel}</div></div>')
    return render(req, "Site exception", body, (("Site exceptions", "/exceptions"), (f'#{x["exception_id"]}', "")))


def exception_post(req: Request) -> Response:
    eid = req.params["exception_id"]
    return act(f"/exceptions/{eid}", lambda: cc(req).exception_act(eid, req.field("action"), req.field("note"),
                                                                    user=req.user))


def draft_exception_post(req: Request) -> Response:
    cid = req.params["content_id"]
    data = {k: req.field(k, limit=4000) for k in ("reason", "explanation", "severity", "evidence")}
    return act(f"/drafts/{cid}", lambda: cc(req).exception_request(cid, req.field("site_id"), data, user=req.user))


def exception_api(req: Request) -> Response:
    """Internal services: form-encoded POST with `Authorization: Bearer <site token>`. The site comes from the token."""
    settings = req.services.settings
    if settings.trust_proxy and any(req.headers.get(k) for k in ("x-forwarded-for", "cf-connecting-ip")):
        raise HTTPError(404)  # internal only: a request that came through the public tunnel is never served
    auth = req.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    data = {k: req.field(k, limit=4000) for k in ("content_id", "site_id", "reason", "explanation", "severity",
                                                   "evidence")}
    try:
        exception_id, site_id = cc(req).exception_from_service(token, data, req.remote_addr)
    except RateLimited as exc:
        response = Response.json({"error": str(exc)}, 429)
        response.headers.append(("Retry-After", str(exc.retry_after)))
        return response
    except ValueError as exc:
        message = str(exc)
        status = 403 if "another site" in message else 401 if "service token" in message else 400
        return Response.json({"error": message}, status)
    return Response.json({"exception_id": exception_id, "site_id": site_id, "status": "requested"}, 201)


# -- monitoring and providers ---------------------------------------------------------------------------------------

def monitoring(req: Request) -> Response:
    s = cc(req)
    m = s.monitoring()
    e, x, f = m["editorial"], m["exceptions"], m["figures"]
    metrics = "".join([
        ui.metric("Articles generated", e["generated"], "draft", hint=f'{e["revisions"]} revisions written'),
        ui.metric("Automatically approved", e["auto_approved"], "check", cls="accent",
                  hint="decisions by the Editor-in-Chief"),
        ui.metric("Held for review", e["held_automatic"], "pause", hint="automatic holds"),
        ui.metric("Rejected", e["rejected"], "x"),
        ui.metric("Revision requests", e["revision_requests"], "edit",
                  hint=f'average {e["avg_revision_cycles"]} cycles per article'),
        ui.metric("Hours to first decision", e["avg_hours_to_first_decision"] if e["avg_hours_to_first_decision"]
                  is not None else "—", "clock", hint="average, creation to approve/reject/hold"),
        ui.metric("Site exception requests", x["total"], "alert", hint=f'{x["open"]} open'),
        ui.metric("Hours to resolve exceptions", x["avg_hours_to_resolve"] if x["avg_hours_to_resolve"] is not None
                  else "—", "clock"),
    ])
    failed = ui.bar_list(list(e["failed_checks"].items()), tone="bad")
    holds = ui.bar_list([(reason_label(k), v) for k, v in e["hold_reasons"].items()])
    providers = ui.table(["Profile", "Kind", "Active", "Available", "Roles", ("Calls", "right"), ("Failures", "right"),
                          ("Tokens in/out", "right"), ("Estimated cost", "right")], (
        [h(a["profile"].profile_id), h(a["profile"].kind),
         ui.badge("active" if a["profile"].active else "inactive", "ok" if a["profile"].active else ""),
         ui.badge("yes" if a["available"] else "no", "ok" if a["available"] else "") +
         f'<div class="small muted">{h(a["reason"])}</div>', h(", ".join(a["roles"]) or "—"), ui.num(a["calls"]),
         ui.num(a["failures"]), f'{a["input_tokens"]} / {a["output_tokens"]}', f'{a["estimated_cost"]:.2f}']
        for a in m["providers"]))
    body = (ui.page_head("Editorial monitoring", eyebrow="EDITORIAL STUDIO",
                         text="Counts from the central decision log, content records, site exceptions and the provider "
                              f"call ledger. External actions recorded: {m['external_actions']}.")
            + f'<div class="grid metrics">{metrics}</div>'
            + '<div class="grid cols-2 section-gap">' + ui.card("Failed mandatory checks", failed,
                                                                  sub="all editorial reviews, all revisions")
            + ui.card("Why articles were held", holds, sub="automatic holds") + "</div>"
            + '<div class="section-gap">' + ui.card("AI providers", providers, flush=True,
                                                     sub="no agent role routes to a model provider; all agents run deterministically")
            + "</div>")
    return render(req, "Editorial monitoring", body, (("Editorial", "/editorial"), ("Monitoring", "")))


def providers(req: Request) -> Response:
    s = cc(req)
    d = s.providers_view()
    rows = ui.table(["Profile", "Kind", "Model", "Capabilities", "Credential reference", "Limits", "Status"], (
        [h(a["profile"].profile_id), h(a["profile"].kind), h(a["profile"].model or "—"),
         " ".join(ui.tag(c) for c in a["profile"].capabilities),
         f'<code>{h(a["profile"].auth_ref or "—")}</code>',
         f'<span class="small">timeout {a["profile"].timeout_seconds}s · retries {a["profile"].max_retries} · '
         f'{a["profile"].rate_limit_per_minute}/min · tokens {a["profile"].max_input_tokens}/'
         f'{a["profile"].max_output_tokens}</span>',
         ui.badge("active" if a["profile"].active else "inactive", "ok" if a["profile"].active else "")
         + f'<div class="small muted">{h(a["profile"].note)}</div>'] for a in d["availability"]))
    routes = ui.table(["Agent", "Resolution"], ([h(agent), h(why)] for agent, why in d["resolved"].items()))
    body = (ui.page_head("AI providers", eyebrow="PLATFORM",
                         text="Provider-neutral profiles and per-role routing. Credentials are referenced by variable "
                              "name only. No profile can be activated from the Control Center; activation needs an "
                              "explicit owner decision and approval (EVENT_UNIVERSE_AI_APPROVED).")
            + ui.card("Profiles", rows, flush=True)
            + '<div class="section-gap">' + ui.card("Role routing", routes, flush=True,
                                                     sub="what each agent would use right now") + "</div>"
            + '<p class="small"><a href="/settings/providers/openai">OpenAI API: connection, usage and budget</a>'
              "</p>")
    return render(req, "AI providers", body, (("AI providers", ""),))


STATE_TONE = {"not_configured": "", "credentials_missing": "warn", "configured": "info",
              "connection_verified": "ok", "active": "ok", "disabled": "", "budget_exhausted": "bad", "error": "bad"}
REQUEST_TONE = {"succeeded": "ok", "failed": "bad", "outcome_unknown": "bad", "reserved": "info", "sent": "info",
                "released": ""}


def _usd(value) -> str:
    return "—" if value is None else f"${value:.6f}"


def openai_provider(req: Request) -> Response:
    d = cc(req).openai_view()
    profile, b = d["profile"], d["budget"]
    if profile is None:
        body = ui.page_head("OpenAI API", eyebrow="AI PROVIDER") + ui.card("Status", "<p>Not configured.</p>")
        return render(req, "OpenAI API", body, (("AI providers", "/settings/providers"), ("OpenAI API", "")))
    pricing = profile.config.get("pricing", {})
    last = d["last_test"]
    status = ui.kv([
        ("State", ui.badge(d["state"], STATE_TONE.get(d["state"], ""), text=d["state"].replace("_", " "))
         + f' <span class="small muted">{h(d["explanation"])}</span>'),
        ("Model", f'<code>{h(profile.model)}</code>'),
        ("Credential", f'<code>{h(profile.auth_ref)}</code> '
                       + ui.badge("present" if d["credential_present"] else "missing",
                                  "ok" if d["credential_present"] else "warn")
                       + ' <span class="small muted">the value is never shown or stored</span>'),
        ("Last connection test", "—" if last is None else
         f'{ui.badge(last["status"], REQUEST_TONE.get(last["status"], ""))} {ui.fmt_time(last["created_at"])}'
         + (f' <span class="small muted">{h(last["error_class"] or "")}</span>' if last["error_class"] else "")),
        ("Pricing (per 1M tokens)", h(f'input ${pricing.get("input_per_1m")} · cached ${pricing.get("cached_input_per_1m")} '
                                      f'· output ${pricing.get("output_per_1m")} · checked {pricing.get("checked_at")}')),
        ("Request limits", h(f"timeout {profile.timeout_seconds}s · max input {profile.max_input_tokens} · "
                             f"max output {profile.max_output_tokens} tokens · concurrency 1 · no automatic retries")),
        ("Agent use", ui.badge("not authorized", "warn") if not d["agent_calls_authorized"]
         else ui.badge("authorized", "ok")),
        ("Roles routed here", h(", ".join(d["routed_roles"]) or "none — all roles stay deterministic")),
    ])
    lim = b["limits"]
    metrics = "".join([
        ui.metric("Requests", b["requests"], "agent", hint=f'{b["succeeded"]} succeeded · {b["failed"]} failed'),
        ui.metric("Tokens in / out", f'{b["input_tokens"]} / {b["output_tokens"]}', "draft"),
        ui.metric("Actual cost", _usd(b["spent_actual"]), "check", hint=f'{b["unknown_cost"]} with unknown cost'),
        ui.metric("Phase 7.1 test budget left", _usd(b["remaining_phase71_test"]), "clock",
                  hint=f'of ${lim.get("phase71_test_usd", 0):.2f}'),
        ui.metric("Phase 7 budget left", _usd(b["remaining_phase7"]), "clock",
                  hint=f'of ${lim.get("phase7_total_usd", 0):.2f} · ${lim.get("per_request_usd", 0):.2f} per request'),
    ])
    recent = ui.table(["When", "Purpose", "Status", "Cost", ("Tokens in/out", "right"), "Provider request id",
                       "Error"], (
        [ui.fmt_time(r["created_at"]), h(r["purpose"]), ui.badge(r["status"], REQUEST_TONE.get(r["status"], "")),
         f'{_usd(r["actual_usd"] if r["cost_status"] in ("actual", "zero") else r["reserved_usd"])} '
         f'<span class="small muted">{h(r["cost_status"])}</span>',
         f'{r["input_tokens"] if r["input_tokens"] is not None else "—"} / '
         f'{r["output_tokens"] if r["output_tokens"] is not None else "—"}',
         f'<code class="small">{h(r["provider_request_id"] or "—")}</code>',
         f'<span class="small">{h(((r["error_class"] or "") + " " + r["error_message"]).strip()[:160])}</span>']
        for r in d["recent"]), empty_text="No requests yet")
    notice = ('<div class="notice warn">' + ui.icon("lock") + "<span><strong>Connectivity is not agent activation."
              "</strong><br>A successful connection test only proves that the credential and model work. No agent "
              "role is routed to OpenAI, the scheduler never calls it, and nothing can be activated from the Control "
              "Center.</span></div>")
    body = (ui.page_head("OpenAI API", eyebrow="AI PROVIDER", text="Responses API connection, usage and hard budget. "
                         "Read-only; managed from the command line.") + notice
            + f'<div class="grid metrics section-gap">{metrics}</div>'
            + '<div class="section-gap">' + ui.card("Status", status) + "</div>"
            + '<div class="section-gap">' + ui.card("Recent requests", recent, flush=True,
                                                     sub="no prompts, outputs or credentials are stored") + "</div>")
    return render(req, "OpenAI API", body, (("AI providers", "/settings/providers"), ("OpenAI API", "")))


def mandatory_checks_card() -> str:
    return ui.card("The 11 mandatory Editor-in-Chief checks", '<ol class="small">' + "".join(
        f"<li><strong>{h(k.replace('_', ' '))}</strong>: {h(text)}</li>" for k, text in MANDATORY_CHECKS) + "</ol>",
        sub="all must pass for automatic approval")
