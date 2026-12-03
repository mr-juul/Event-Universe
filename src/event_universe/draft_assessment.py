"""Deterministic, explainable editorial quality assessment of a draft. Ten dimensions, each with a status
(pass / attention / fail / not_applicable), the evidence it looked at and its reasoning. No numeric score is
produced; the assessment never changes the draft or its status."""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from urllib.parse import urlsplit

from .agents.editorial import ContentStore
from .agents.research import ResearchService
from .media_rights import MediaRights
from .ticket_links import NEGATIVE, TicketLinks

DIMENSIONS = (
    ("factual_accuracy", "Factual accuracy"), ("source_quality", "Source quality"),
    ("source_diversity", "Source diversity"), ("event_relevance", "Event relevance"),
    ("geographic_relevance", "Geographic relevance"), ("date_accuracy", "Date accuracy"),
    ("ticket_links", "Ticket-link quality"), ("duplicate_risk", "Duplicate-content risk"),
    ("editorial_value", "Editorial value"), ("completeness", "Completeness"),
)
CHECK_STATUS = {"pass": "pass", "warn": "attention", "fail": "fail"}


def _dim(key: str, status: str, reasoning: str, evidence: list[str]) -> dict:
    return {"key": key, "label": dict(DIMENSIONS)[key], "status": status, "reasoning": reasoning, "evidence": evidence}


def _from_check(key: str, checks: dict, names: tuple[str, ...], fallback: str) -> dict:
    found = [checks[n] for n in names if n in checks]
    if not found:
        return _dim(key, "attention", f"no Editor-in-Chief check yet; {fallback}", [])
    worst = "fail" if any(c["status"] == "fail" for c in found) else "warn" if any(
        c["status"] == "warn" for c in found) else "pass"
    return _dim(key, CHECK_STATUS[worst], "; ".join(f"{c['check']}: {c['status']}" for c in found),
                [c["detail"] for c in found] + [c["fix"] for c in found if c.get("fix")])


def assess(conn: sqlite3.Connection, content_id: str, today: date) -> dict:
    item = ContentStore(conn).get(content_id)
    draft = item["draft"]
    if draft is None:
        return {"dimensions": [], "counts": {}, "ready": False, "summary": "no revision written yet"}
    editorial = [r for r in item["reviews"] if r["kind"] == "editorial" and r["revision"] == draft["revision"]]
    checks = {c["check"]: c for c in (editorial[-1]["findings"] if editorial else [])}
    research = []
    for ref in draft.get("research_refs", []):
        try:
            research.append(ResearchService(conn).get(ref))
        except ValueError:
            continue
    events = [dict(r) for r in conn.execute(
        "SELECT * FROM events WHERE event_id IN (SELECT value FROM json_each(?))", (json.dumps(draft["event_ids"]),))]
    dims = []

    # 1. factual accuracy: claims must resolve to verified research facts
    claims = draft.get("claims", [])
    verified = set()
    for r in research:
        eid = (r["related_event_ids"] or [""])[0]
        verified |= {f"{eid}:{k}" for k in r["verified_facts"]}
    unresolved = [c["text"] for c in claims if c.get("unresolved_facts") or not c.get("sources")
                  or any(f not in verified for f in c.get("facts", []))]
    base = _from_check("factual_accuracy", checks, ("unsupported_claims",), "")
    status = "fail" if base["status"] == "fail" else "attention" if unresolved or base["status"] != "pass" else "pass"
    dims.append(_dim("factual_accuracy", status,
                     f"{len(claims) - len(unresolved)} of {len(claims)} claims cite verified research facts; "
                     + base["reasoning"], [f"unresolved: {t}" for t in unresolved[:5]] + base["evidence"][:2]))

    # 2/3. sources
    sources = [s for r in research for s in r["sources"]]
    official = [s for s in sources if s["kind"] == "official"]
    kinds = sorted({s["kind"] for s in sources})
    dims.append(_dim("source_quality", "pass" if official else "attention" if sources else "fail",
                     f"{len(official)} official of {len(sources)} research sources", [f"kinds: {', '.join(kinds) or 'none'}"]
                     + [s["url"] for s in official[:3] if s.get("url")]))
    hosts = sorted({urlsplit(s["url"]).hostname for s in sources if s.get("url")})
    dims.append(_dim("source_diversity", "pass" if len(hosts) >= 2 else "attention" if hosts else "fail",
                     f"{len(hosts)} distinct source host(s)", hosts[:6]))

    # 4. event relevance
    upcoming = [e for e in events if e["start_date"] >= today.isoformat() and e["event_status"] != "cancelled"]
    cancelled = [e for e in events if e["event_status"] == "cancelled"]
    status = "fail" if cancelled or (events and not upcoming) else "attention" if len(upcoming) < len(events) or not events \
        else "pass"
    dims.append(_dim("event_relevance", status, f"{len(upcoming)} of {len(events)} events are upcoming and not cancelled",
                     [f"{e['start_date']} {e['canonical_title']} ({e['event_status']})" for e in events[:6]]))

    # 5. geographic relevance: every event linked to an active site
    links = {r["event_id"]: r for r in conn.execute(
        "SELECT l.event_id, s.domain, l.distance_km FROM event_site_links l JOIN sites s ON s.site_id = l.site_id WHERE "
        "l.active = 1 AND s.active = 1 AND l.event_id IN (SELECT value FROM json_each(?))", (json.dumps(draft["event_ids"]),))}
    linked = [e for e in events if e["event_id"] in links]
    status = "pass" if events and len(linked) == len(events) else "attention" if linked else "fail"
    dims.append(_dim("geographic_relevance", status, f"{len(linked)} of {len(events)} events lie inside an active site",
                     [f"{links[e['event_id']]['domain']}: {links[e['event_id']]['distance_km']:.1f} km" for e in linked[:6]]))

    # 6. date accuracy: editorial date/time checks plus the research-verified date
    base = _from_check("date_accuracy", checks, ("dates", "times"), "")
    date_facts = {(r["related_event_ids"] or [""])[0]: r["verified_facts"].get("date", {}).get("value") for r in research}
    mismatched = [e["canonical_title"] for e in events if date_facts.get(e["event_id"]) not in (None, e["start_date"])]
    unverified_dates = [e["canonical_title"] for e in events if not date_facts.get(e["event_id"])]
    status = "fail" if mismatched or base["status"] == "fail" else "attention" if unverified_dates or \
        base["status"] != "pass" else "pass"
    dims.append(_dim("date_accuracy", status, base["reasoning"] + f"; {len(events) - len(unverified_dates)} of "
                     f"{len(events)} event dates verified on an official page",
                     base["evidence"][:3] + [f"date differs from research: {t}" for t in mismatched]
                     + [f"date not verified: {t}" for t in unverified_dates[:4]]))

    # 7. ticket links
    candidates = [c for c in TicketLinks(conn).candidates() if c["event_id"] in draft["event_ids"]]
    lines, worst = [], "pass"
    for e in events:
        mine = [c for c in candidates if c["event_id"] == e["event_id"]]
        current = [c for c in mine if c["current"]]
        if any(c["status"] in NEGATIVE for c in current):
            worst, state = "fail", "current ticket URL judged invalid"
        elif any(c["status"] == "verified" for c in current):
            state = "verified ticket URL"
        elif mine:
            worst = "attention" if worst == "pass" else worst
            state = "ticket URL not verified: " + ", ".join(c["status"] for c in mine)
        else:
            worst = "attention" if worst == "pass" else worst
            state = "no ticket URL"
        lines.append(f"{e['canonical_title']}: {state}")
    dims.append(_dim("ticket_links", worst if events else "not_applicable",
                     "ticket links must be verified by a person before they are relied on", lines))

    # 8/9. duplicate risk and editorial value from the mandatory checks
    dims.append(_from_check("duplicate_risk", checks, ("duplicate_content",), "similarity not measured"))
    dims.append(_from_check("editorial_value", checks, ("editorial_value", "repetitive_language", "popularity_claims",
                                                        "process_language"), "value not assessed"))

    # 10. completeness
    missing = []
    if not draft.get("headline", "").strip():
        missing.append("headline")
    if len(draft.get("introduction", "")) < 40:
        missing.append("introduction (under 40 characters)")
    if len(draft.get("sections", [])) < 2:
        missing.append("at least two sections")
    if not (draft.get("seo") or {}).get("meta_description"):
        missing.append("SEO meta description")
    if not (draft.get("geo") or {}).get("structured_data"):
        missing.append("GEO structured data")
    missing += [f"venue for {e['canonical_title']}" for e in events if not e.get("venue_id")]
    missing += [f"start time for {e['canonical_title']}" for e in events if e.get("time_precision") == "date"]
    images = MediaRights(conn).for_content(content_id, today)
    attached = {r.get("url") for r in draft.get("image_refs", []) if isinstance(r, dict)}  # image_refs = attached images
    unusable_attached = [i for i in images if i["url"] in attached and not i["usable"]]
    if unusable_attached:
        missing.append(f"{len(unusable_attached)} attached image(s) without usable rights")
    status = "fail" if unusable_attached else "attention" if missing else "pass"
    dims.append(_dim("completeness", status, "complete" if not missing else f"{len(missing)} gap(s)",
                     missing + [f"{sum(i['usable'] for i in images)} of {len(images)} image candidates usable"]))

    counts = {s: sum(d["status"] == s for d in dims) for s in ("pass", "attention", "fail", "not_applicable")}
    return {"dimensions": dims, "counts": counts, "ready": counts["fail"] == 0,
            "summary": f"{counts['pass']} pass, {counts['attention']} need attention, {counts['fail']} fail",
            "research_confidence": [(r["subject"], r["confidence"], (r["findings"] or [{}])[0].get("verification"))
                                    for r in research]}
