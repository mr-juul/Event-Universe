"""Per-event fact verification: every material fact as a record with its claim, source, source authority,
verification status, timestamp, conflicts and provenance. Derived on read from stored research, source records and
ticket-link decisions (nothing is fetched). Essential facts (date, venue, performer identity) gate automatic
approval; optional facts (time, price, availability, other) gate it only when an article states them."""
from __future__ import annotations

import json
import sqlite3

from .agents.research import title_coverage

FACT_TYPES = {
    "date": "Event date", "time": "Event time", "venue": "Venue", "ticket_price": "Ticket price",
    "ticket_availability": "Ticket availability", "performer": "Performer or participant", "other": "Other material claim",
}
ESSENTIAL = ("date", "venue", "performer")
ESSENTIAL_KEYS = ("title", "date", "venue")
STRICT_WHEN_STATED = ("time", "end_date", "price", "sold_out")
KEY_TYPE = {"title": "performer", "date": "date", "end_date": "date", "time": "time", "venue": "venue",
            "address": "venue", "city": "venue", "ticket_url": "ticket_availability", "sold_out": "ticket_availability",
            "price": "ticket_price", "official_url": "other", "status": "other"}
# Existing hierarchy: official sources (venue, organizer, ticketing, government) > secondary > aggregator listings.
AUTHORITY = {"official": 3, "secondary": 2, "unverified": 1, "inference": 0, "internal": 0}
SOURCE_KIND_AUTHORITY = {"venue": "official", "organizer": "official", "ticketing": "official",
                         "government": "official", "aggregator": "unverified"}
STATUSES = ("verified", "unverified", "conflict", "missing")


def _same(a, b, key: str) -> bool:
    if a == b:
        return True
    if key in ("title", "venue") and isinstance(a, str) and isinstance(b, str) and a.strip() and b.strip():
        return max(title_coverage(a, b), title_coverage(b, a)) >= 0.6
    return False


def _research(conn: sqlite3.Connection, event_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM research WHERE subject_key = ? AND status = 'current' ORDER BY created_at DESC "
                       "LIMIT 1", (f"event:{event_id}",)).fetchone()
    if row is None:
        return None
    data = dict(row)
    for key in ("findings", "verified_facts", "unverified_claims"):
        data[key] = json.loads(data.pop(f"{key}_json"))
    data["sources"] = {s["source_ref"]: dict(s) for s in conn.execute(
        "SELECT * FROM research_sources WHERE research_id = ?", (row["research_id"],))}
    return data


def _fact(event_id: str, kind: str, key: str, claim, status: str, *, authority: str, source: dict | None,
          observed_at: str | None, conflict: list | None = None, provenance: dict) -> dict:
    return {"event_id": event_id, "type": kind, "label": FACT_TYPES[kind], "key": key, "claim": claim,
            "essential": key in ESSENTIAL_KEYS, "status": status, "authority": authority,
            "source": source, "observed_at": observed_at, "conflict": conflict or [], "variants": [],
            "provenance": provenance}


def event_facts(conn: sqlite3.Connection, event_id: str) -> list[dict]:
    event = conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
    if event is None:
        raise ValueError("unknown event")
    research = _research(conn, event_id)
    facts: dict[str, dict] = {}
    canonical = {"title": event["display_title"] or event["canonical_title"], "date": event["start_date"],
                 "venue": event["venue_name"],
                 "time": event["start_datetime"][11:16] if event["time_precision"] != "date"
                 and "T" in (event["start_datetime"] or "") else None,
                 "ticket_url": event["ticket_url"], "official_url": event["official_event_url"]}
    if research:
        provenance = {"research_id": research["research_id"], "agent": research["agent_id"],
                      "created_at": research["created_at"]}
        for key, fact in research["verified_facts"].items():
            ref = fact["sources"][0]
            src = research["sources"].get(ref, {})
            facts[key] = _fact(event_id, KEY_TYPE.get(key, "other"), key, fact["value"], "verified",
                               authority="official", observed_at=src.get("observed_at"),
                               source={"ref": ref, "url": src.get("url"), "publisher": src.get("publisher")},
                               provenance={**provenance, "basis": fact.get("basis", "")})
        for claim in research["unverified_claims"]:
            key = claim["field"]
            refs = [research["sources"].get(r, {"source_ref": r, "kind": "internal"}) for r in claim.get("sources", [])]
            best = max(refs, key=lambda s: AUTHORITY.get(s.get("kind"), 0)) if refs else {"kind": "internal"}
            entry = {"value": claim["value"], "source": best.get("url") or best.get("source_ref"),
                     "authority": best.get("kind"), "reason": claim.get("reason", "")}
            if key in facts:
                existing = facts[key]
                if not _same(existing["claim"], claim["value"], key):
                    # The source hierarchy decides: a lower-authority disagreement is recorded, not a conflict.
                    target = "conflict" if AUTHORITY.get(best.get("kind"), 0) >= AUTHORITY.get(
                        existing["authority"], 0) else "variants"
                    existing[target].append(entry)
                elif existing["status"] != "verified" and \
                        AUTHORITY.get(best.get("kind"), 0) > AUTHORITY.get(existing["authority"], 0):
                    existing.update(authority=best["kind"], observed_at=best.get("observed_at"),
                                    source={"ref": best.get("source_ref"), "url": best.get("url"),
                                            "publisher": best.get("publisher")})
                continue
            facts[key] = _fact(event_id, KEY_TYPE.get(key, "other"), key, claim["value"], "unverified",
                               authority=best.get("kind", "internal"), observed_at=best.get("observed_at"),
                               source={"ref": best.get("source_ref"), "url": best.get("url"),
                                       "publisher": best.get("publisher")},
                               provenance={**provenance, "basis": claim.get("reason", "")})
        for key in ("title", "venue"):
            fact = facts.get(key)
            if fact and fact["status"] == "unverified" and fact["authority"] == "official" and not fact["conflict"] \
                    and canonical[key] and _same(fact["claim"], canonical[key], key):
                fact.update(status="verified", claim=canonical[key])
                fact["provenance"] = {**fact["provenance"], "basis": "listed by an official source under a name "
                                                                    f"variant ({fact['provenance'].get('basis', '')})"}
        summary = (research["findings"] or [{}])[0]
        date_conflicts = [f for f in research["findings"] if f.get("kind") == "date_conflict"]
        if summary.get("verification") == "conflict" or date_conflicts:
            fact = facts.get("date") or _fact(event_id, "date", "date", canonical["date"], "conflict",
                                              authority="internal", source=None, observed_at=None,
                                              provenance={**provenance, "basis": "research reported a conflict"})
            fact["conflict"].extend({"value": d.get("page_dates"), "source": "official page structured data",
                                     "authority": "official", "reason": "the official page lists other dates"}
                                    for d in date_conflicts or [{"page_dates": "see research"}])
            facts["date"] = fact
    else:
        provenance = {"research_id": None, "agent": None, "created_at": None, "basis": "no current research"}
    for key in ("title", "date", "venue", "time"):
        if key not in facts:
            value = canonical[key]
            facts[key] = _fact(event_id, KEY_TYPE[key], key, value, "unverified" if value else "missing",
                               authority="internal", source={"ref": f"event:{event_id}", "url": None,
                                                             "publisher": "canonical event record"},
                               observed_at=event["updated_at"], provenance=provenance)
    for fact in facts.values():
        if fact["conflict"] and fact["status"] != "missing":
            fact["status"] = "conflict"
    out = list(facts.values())
    out += _price_facts(conn, event)
    out += _availability_facts(conn, event, research)
    order = list(FACT_TYPES)
    return sorted(out, key=lambda f: (order.index(f["type"]), f["key"]))


def _price_facts(conn: sqlite3.Connection, event: sqlite3.Row) -> list[dict]:
    reports = []
    for r in conn.execute("SELECT r.source_id, r.source_url, r.last_seen_at, s.kind, json_extract(r.payload_json, "
                          "'$.fields') AS fields FROM event_source_records r JOIN event_sources s ON s.source_id = "
                          "r.source_id WHERE r.event_id = ? ORDER BY s.trust_rank DESC", (event["event_id"],)):
        fields = json.loads(r["fields"] or "{}")
        value = fields.get("price_text") or (fields.get("price_min") if fields.get("price_min") is not None else None)
        if value not in (None, ""):
            reports.append({"value": value, "source": r["source_url"] or r["source_id"], "publisher": r["source_id"],
                            "authority": SOURCE_KIND_AUTHORITY.get(r["kind"], "secondary"), "at": r["last_seen_at"]})
    if not reports:
        return []
    best = max(reports, key=lambda x: AUTHORITY[x["authority"]])
    others = [x for x in reports if str(x["value"]).strip().lower() != str(best["value"]).strip().lower()]
    rivals = [x for x in others if x["authority"] == best["authority"]]
    status = "conflict" if rivals else "verified" if best["authority"] == "official" else "unverified"
    fact = _fact(event["event_id"], "ticket_price", "price", best["value"], status, authority=best["authority"],
                 source={"ref": None, "url": best["source"], "publisher": best["publisher"]}, observed_at=best["at"],
                 conflict=[{k: x[k] for k in ("value", "source", "authority")} for x in rivals],
                 provenance={"basis": f"reported by {len(reports)} source listing(s)"})
    fact["variants"] = [{k: x[k] for k in ("value", "source", "authority")} for x in others if x not in rivals]
    return [fact]


def _availability_facts(conn: sqlite3.Connection, event: sqlite3.Row, research: dict | None) -> list[dict]:
    out = []
    link = conn.execute("SELECT * FROM ticket_links WHERE event_id = ? AND url = ?",
                        (event["event_id"], event["ticket_url"])).fetchone() if event["ticket_url"] else None
    if link is not None:
        status = {"verified": "verified", "awaiting_verification": "unverified", "unknown": "unverified"}.get(
            link["status"], "conflict")
        out.append(_fact(event["event_id"], "ticket_availability", "ticket_link", event["ticket_url"], status,
                         authority="official" if link["status"] == "verified" else "secondary",
                         source={"ref": f"ticket_link:{link['link_id']}", "url": link["url"],
                                 "publisher": link["origin"]},
                         observed_at=link["decided_at"] or link["last_checked_at"] or link["updated_at"],
                         conflict=[] if status != "conflict" else [{"value": link["status"], "source": link["url"],
                                                                    "authority": "person",
                                                                    "reason": link["decision_note"]}],
                         provenance={"basis": f"ticket link status {link['status']}",
                                     "decided_by": link["decided_by"]}))
    return out


def article_fact_gates(conn: sqlite3.Connection, draft: dict) -> list[dict]:
    """Hold reasons from the facts an article depends on: essential facts always; stated time, price, availability
    and end date when unverified or conflicting; any other stated fact only when sources conflict."""
    stated: dict[str, set[str]] = {}
    for claim in draft.get("claims", []):
        for ref in claim.get("facts", []):
            event_id, _, key = ref.rpartition(":")
            stated.setdefault(event_id, set()).add(key)
    reasons = []
    for event_id in draft.get("event_ids", []):
        try:
            facts = event_facts(conn, event_id)
        except ValueError:
            reasons.append({"code": "unverified_material_fact", "detail": f"{event_id}: unknown event"})
            continue
        title = next((f["claim"] for f in facts if f["key"] == "title"), event_id)
        keys = stated.get(event_id, set())
        conflicts, unverified = set(), set()
        for f in facts:
            name = f["label"].lower() if f["key"] in ESSENTIAL_KEYS + STRICT_WHEN_STATED else f["key"].replace("_", " ")
            if f["key"] in ESSENTIAL_KEYS or f["key"] in keys or (f["key"] == "ticket_link" and "ticket_url" in keys):
                if f["status"] == "conflict":
                    conflicts.add(name)
                elif f["status"] in ("unverified", "missing") and (
                        f["key"] in ESSENTIAL_KEYS or f["key"] in STRICT_WHEN_STATED):
                    unverified.add(name)
        if conflicts:
            reasons.append({"code": "source_conflict",
                            "detail": f"{title}: sources conflict on {', '.join(sorted(conflicts))}"})
        if unverified:
            reasons.append({"code": "unverified_material_fact",
                            "detail": f"{title}: {', '.join(sorted(unverified))} not verified on an official source"})
    return reasons


def summary(facts: list[dict]) -> dict:
    counts = {s: 0 for s in STATUSES}
    for f in facts:
        counts[f["status"]] += 1
    return counts
