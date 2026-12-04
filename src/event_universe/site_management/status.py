"""Site Management status per website (Site Management M1). Read-only.

Every item has a state and the evidence it rests on. "Ready" needs concrete evidence: the active revisions that set
the value carry a recorded approval, the merged data is complete and valid, and for SEO a render check of the front
page passes. A pending draft is shown next to the current state. "Ready" never means "legally compliant"."""
from __future__ import annotations

import json
from datetime import date
from typing import Callable

from . import KIND_LABELS, advertising, identity, legal, public_files

READY, MISSING, ERROR, PENDING = "ready", "missing", "error", "pending"
CONFIGURED, NOT_CONFIGURED, LOCKED, BLOCKED = "configured", "not_configured", "locked", "blocked"
NOT_USED, WHEN_LIVE = "not_used", "when_live"
LABELS = {READY: "Ready", MISSING: "Missing", ERROR: "Validation error", PENDING: "Changes pending",
          CONFIGURED: "Configured", NOT_CONFIGURED: "Not configured", LOCKED: "Locked", BLOCKED: "Blocked",
          NOT_USED: "Not used", WHEN_LIVE: "Ready – starts when live"}
TONES = {READY: "ok", CONFIGURED: "ok", MISSING: "warn", NOT_CONFIGURED: "warn", ERROR: "bad", PENDING: "info",
         LOCKED: "", BLOCKED: "warn", NOT_USED: "", WHEN_LIVE: "ok"}
# Pages every public site needs; the cookie policy as well when ads are used. The others are optional.
REQUIRED_PAGES = ("privacy", "about", "contact")
NOT_LIVE = "the site is not live yet (ads load only on a live site)"


def _evidence(store, site_id: str, kind: str, sources: dict, prefixes: tuple[str, ...]) -> tuple[bool, list[str]]:
    """The active revisions that set the given keys, and whether each carries a valid approval."""
    scopes = sorted({scope for key, scope in sources.items() if key.startswith(prefixes)})
    notes, ok = [], bool(scopes)
    for scope in scopes:
        row = store.active(scope, kind)
        if row is None:
            ok = False
            continue
        approval = store.approval(row["revision_id"])
        if approval and approval["data_sha256"] == store.data_digest(row):
            notes.append(f"#{row['revision_id']} v{row['version']} ({scope.split(':')[0]}) approved by "
                         f"{approval['approved_by']} {approval['approved_at'][:10]}")
        else:
            ok = False
            notes.append(f"#{row['revision_id']} ({scope.split(':')[0]}) has no approval record")
    return ok, notes


def _item(key: str, label: str, state: str, detail: str, evidence: list[str] | None = None, *,
          pending: list[int] | None = None, group: str = "") -> dict:
    return {"key": key, "label": label, "status": state, "status_label": LABELS[state], "tone": TONES[state],
            "detail": detail, "evidence": evidence or [], "pending": pending or [], "group": group}


def site_status(store, site, *, today: date, render: Callable[[str], tuple[int, str]] | None = None,
                seo_check: Callable[[str, str], dict] | None = None, indexable: bool = False,
                noindex_reason: str = "Shadow Mode", live: bool = False) -> list[dict]:
    site_id = site.site_id
    eff = {kind: store.effective(site_id, kind) for kind in ("legal", "ads", "files", "seo", "settings", "brand")}
    data = {k: v["data"] for k, v in eff.items()}
    pending = {}
    for r in store.pending(site_id=site_id):
        pending.setdefault(r["kind"], []).append(r["revision_id"])
    items = []
    partners = advertising.active_partners(data["ads"])
    required = REQUIRED_PAGES + (("cookies",) if partners else ())
    for page, (path, title, _) in legal.PAGES.items():
        doc = legal.document(page, data["legal"], site=site, settings=data["settings"], ads=data["ads"])
        label = legal.PAGE_LABELS[page]
        if not doc["enabled"] and page not in required:
            state, detail, evidence = NOT_USED, "optional; not used on this site", []
        elif not doc["enabled"] or doc["problems"] == ["no template"]:
            state, detail, evidence = MISSING, "not enabled" if not doc["enabled"] else "enabled, but no template", []
        elif doc["problems"]:
            state, detail, evidence = ERROR, "; ".join(doc["problems"]), []
        else:
            approved, evidence = _evidence(store, site_id, "legal", eff["legal"]["sources"],
                                           (f"templates.{page}.", f"pages.{page}."))
            state = READY if approved else ERROR
            detail = (f"template v{doc['version']} at {path}; complete for this site" if approved
                      else "active without an approval record")
        items.append(_item(f"legal.{page}", label, state, detail, evidence, pending=pending.get("legal"),
                           group="Legal & Compliance"))
    consent = data["legal"].get("consent") or {}
    if consent.get("solution") and consent.get("documentation"):
        approved, evidence = _evidence(store, site_id, "legal", eff["legal"]["sources"], ("consent.",))
        items.append(_item("consent", "Consent solution", READY if approved else ERROR,
                           f"{consent['solution']}; TCF v2.2 {'yes' if consent.get('tcf_v2_2') else 'no'}, "
                           f"Google-certified {'yes' if consent.get('google_certified') else 'no'}",
                           evidence + [consent["documentation"]], pending=pending.get("legal"),
                           group="Legal & Compliance"))
    else:
        items.append(_item("consent", "Consent solution", NOT_CONFIGURED if partners else NOT_USED,
                           "no consent solution with documentation" if partners else
                           "not needed: no ads or tracking on this site",
                           pending=pending.get("legal"), group="Legal & Compliance"))
    if partners:
        _, evidence = _evidence(store, site_id, "ads", eff["ads"]["sources"], ("assignments.",))
        items.append(_item("partners", "Advertising partners", CONFIGURED, ", ".join(p["name"] for p in partners),
                           evidence, pending=pending.get("ads"), group="Advertising & Affiliates"))
    else:
        items.append(_item("partners", "Advertising partners", NOT_USED, "no advertising on this site",
                           pending=pending.get("ads"), group="Advertising & Affiliates"))
    runtime = advertising.runtime(data["ads"], consent, live=live)
    if not partners:
        state, detail, rest = NOT_USED, "no advertising on this site", []
    elif runtime["allowed"]:
        state, detail, rest = READY, "ads load on the live site", []
    elif runtime["reasons"] == [NOT_LIVE]:
        state, detail, rest = WHEN_LIVE, "everything is in place; ads start when the site goes live", []
    else:
        reasons = [r for r in runtime["reasons"] if r != NOT_LIVE]
        state, detail, rest = BLOCKED, reasons[0], reasons[1:]
    items.append(_item("ads_runtime", "Ad loading", state, detail, rest, group="Advertising & Affiliates"))
    records, problems = advertising.ads_txt_records(data["ads"])
    body = public_files.ads_txt(site.domain, records, data["files"])
    if problems:
        state, detail = ERROR, "; ".join(problems)
    elif body:
        state, detail = READY, f"{len(records)} record(s) from approved partners"
    elif not partners:
        state, detail = NOT_USED, "no advertising partner, so no ads.txt"
    else:
        state, detail = MISSING, "no approved partner with ads.txt data"
    evidence = _evidence(store, site_id, "ads", eff["ads"]["sources"], ("assignments.", "partners."))[1] if body else []
    items.append(_item("ads_txt", "ads.txt", state, detail, evidence, pending=(pending.get("ads") or [])
                       + (pending.get("files") or []), group="Public Files"))
    sec = data["files"].get("security_txt") or {}
    sec_problems = [p["message"] for p in public_files.site_problems(data["files"], today=today)
                    if p["level"] == "error"]
    items.append(_item("security_txt", "security.txt", ERROR if sec_problems else READY if sec.get("contact") else
                       NOT_USED, "; ".join(sec_problems) or (f"expires {sec['expires']}" if sec.get("contact")
                                                             else "optional; not used"),
                       pending=pending.get("files"), group="Public Files"))
    only_not_live = not indexable and noindex_reason in ("Shadow Mode is on and the site is not live", "not live")
    items.append(_item("robots", "robots.txt", READY if indexable else WHEN_LIVE if only_not_live else BLOCKED,
                       "generated from central rules; " + ("indexing allowed" if indexable else
                                                           "indexing opens when the site goes live" if only_not_live
                                                           else f"everything disallowed: {noindex_reason}"),
                       [f"{len((data['files'].get('robots') or {}).get('rules') or {})} rule(s)"],
                       pending=pending.get("files"), group="Public Files"))
    if render is not None and seo_check is not None:
        try:
            status, html = render("/")
            report = seo_check(html, site.domain) if status == 200 else {"problems": [f"front page HTTP {status}"]}
        except Exception as exc:  # shown to signed-in staff only
            report = {"problems": [f"{type(exc).__name__}: {exc}"[:160]]}
        description = (data["seo"].get("default_description") or identity.of(data["brand"]).get("description"))
        missing = report["problems"] + ([] if description else ["no site description (SEO or Brand & Identity)"])
        items.append(_item("seo", "SEO", MISSING if missing else READY, "; ".join(missing) or
                           "front page passes the metadata check; site description set",
                           [f"title: {report.get('title')}", f"canonical: {report.get('canonical')}"]
                           if not missing else [], pending=pending.get("seo"), group="SEO & Metadata"))
    contact = data["settings"].get("contact_email") or ""
    items.append(_item("contact", "Contact details", READY if contact else MISSING,
                       contact or "no contact e-mail in Local settings",
                       [f"settings.contact_email set in {eff['settings']['sources'].get('contact_email', 'default')}"]
                       if contact else [], pending=pending.get("settings"), group="Brand & Identity"))
    for item in items:
        if item["pending"] and item["status"] not in (LOCKED,):
            item["detail"] += f" · {len(item['pending'])} change(s) pending"
    return items


def pending_summary(store) -> list[dict]:
    """Every open draft with its kind label, approval state and validation errors."""
    out = []
    for r in store.pending():
        problems = json.loads(r["validation_json"] or "[]")
        out.append({**r, "label": KIND_LABELS.get(r["kind"], r["kind"]),
                    "errors": [p["message"] for p in problems if p["level"] == "error"]})
    return out
