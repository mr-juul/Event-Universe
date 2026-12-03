"""Research dossiers: one versioned, provenance-bound record per event that journalism may build on.

Built from what the platform already stores (research and its sources, the per-fact verification of Phase 7,
source records, event change history, venues, ticket-link decisions and enrichment knowledge). Nothing is fetched.
Every fact carries one of five statuses; a fact is only *confirmed* when an official source documents it, and a
missing value stays unknown: nothing is inferred from probability."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from typing import Any

from .. import audit
from ..db import iso, transaction, utc_now
from ..fact_verification import _research, event_facts

STATUSES = {"confirmed": "Bekræftet", "partial": "Delvist bekræftet", "unknown": "Ukendt",
            "conflicting": "Modstridende", "stale": "Forældet"}
FIELDS = {"date": "Dato", "time": "Tidspunkt", "venue": "Venue", "address": "Adresse",
          "performers": "Medvirkende", "price": "Pris", "ticket_link": "Billetlink",
          "availability": "Tilgængelighed", "cancellation": "Aflysning"}
ESSENTIAL = ("date", "venue", "performers")
# Event columns whose change after the research makes the corresponding fact stale.
STALE_ON = {"date": ("start_date", "start_datetime"), "time": ("start_datetime", "time_precision"),
            "venue": ("venue_name", "venue_id"), "address": ("address",),
            "performers": ("canonical_title", "display_title"), "price": ("price_text", "price_min", "price_max"),
            "ticket_link": ("ticket_url",), "availability": ("ticket_url",), "cancellation": ("event_status",
                                                                                              "reported_status")}
WEIGHT = {"confirmed": 1.0, "partial": 0.6, "stale": 0.3, "unknown": 0.0, "conflicting": 0.0}


def _from_verification(fact: dict | None) -> tuple[str, Any, list, str]:
    """Map a Phase 7 fact (verified/unverified/conflict/missing) to a dossier status."""
    if fact is None:
        return "unknown", None, [], "no source states this"
    source = [fact["source"]] if fact.get("source") else []
    basis = fact.get("provenance", {}).get("basis", "") or ""
    if fact["status"] == "verified":
        return "confirmed", fact["claim"], source, basis or "documented by an official source"
    if fact["status"] == "conflict":
        return "conflicting", fact["claim"], source, "sources disagree: " + "; ".join(
            f"{c.get('value')} ({c.get('authority')}: {c.get('source')})" for c in fact["conflict"][:3])
    if fact["status"] == "missing" or fact["claim"] in (None, ""):
        return "unknown", None, [], "no source states this"
    if fact["authority"] in ("official", "secondary"):
        return "partial", fact["claim"], source, f"stated by a {fact['authority']} source but not confirmed on " \
                                                 "an official page"
    return "unknown", fact["claim"], source, "only the internal event record states this; not documented"


def _changed_fields(conn: sqlite3.Connection, event_id: str, since: str | None) -> list[dict]:
    rows = conn.execute("SELECT version, change_type, changes_json, source_id, changed_at FROM event_changes WHERE "
                        "event_id = ? AND change_type != 'created' AND changed_at > ? ORDER BY change_id",
                        (event_id, since or "")).fetchall()
    out = []
    for r in rows:
        changes = json.loads(r["changes_json"])
        for key, value in changes.items():
            if key == "reason":
                continue
            old, new = value if isinstance(value, list) and len(value) == 2 else (None, value)
            out.append({"field": key, "from": old, "to": new, "version": r["version"], "source": r["source_id"],
                        "at": r["changed_at"]})
    return out


def compute(conn: sqlite3.Connection, event_id: str) -> dict:
    """The dossier for an event as of now (not stored)."""
    event = conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
    if event is None:
        raise ValueError("unknown event")
    research = _research(conn, event_id)
    verified = {f["key"]: f for f in event_facts(conn, event_id)}
    researched_at = research["created_at"] if research else None
    changed_since_research = _changed_fields(conn, event_id, researched_at) if research else []
    changed_keys = {c["field"] for c in changed_since_research}
    facts: dict[str, dict] = {}

    def put(field: str, status: str, value: Any, sources: list, basis: str, observed: str | None = None, *,
            current_record: bool = False) -> None:
        if status in ("confirmed", "partial") and not current_record and changed_keys & set(STALE_ON[field]):
            status, basis = "stale", f"the event record changed after the research ({basis})"
        facts[field] = {"label": FIELDS[field], "status": status, "status_label": STATUSES[status], "value": value,
                        "sources": sources, "basis": basis, "observed_at": observed}

    for field, key in (("date", "date"), ("time", "time"), ("venue", "venue"), ("price", "price"),
                       ("ticket_link", "ticket_link")):
        status, value, sources, basis = _from_verification(verified.get(key))
        if field == "ticket_link" and key not in verified and event["ticket_url"]:
            status, value, sources, basis = "unknown", event["ticket_url"], [], "ticket link not yet checked"
        put(field, status, value, sources, basis, (verified.get(key) or {}).get("observed_at"))
    venue = conn.execute("SELECT * FROM venues WHERE venue_id = ?", (event["venue_id"],)).fetchone() \
        if event["venue_id"] else None
    address = (venue["address"] if venue else None) or event["address"]
    if not address:
        put("address", "unknown", None, [], "no address recorded")
    elif venue is not None and venue["verification_status"] == "verified":
        put("address", "confirmed", address, [f"venue:{venue['venue_id']}"], "venue address verified by a person",
            venue["last_verified_at"])
    else:
        put("address", "partial", address, [f"venue:{venue['venue_id']}" if venue else f"event:{event_id}"],
            "address from the venue register; not yet verified by a person")
    relation = conn.execute("SELECT content_json FROM knowledge WHERE kind = 'event_relation' AND subject_key = ? AND "
                            "superseded_at IS NULL ORDER BY created_at DESC LIMIT 1", (f"event:{event_id}",)).fetchone()
    performers = json.loads(relation["content_json"]).get("performers", []) if relation else []
    title_fact = verified.get("title")
    if not performers:
        put("performers", "unknown", None, [], "no performer information recorded")
    elif title_fact and title_fact["status"] == "verified":
        put("performers", "partial", performers, [title_fact["source"]] if title_fact.get("source") else [],
            "names derived from the title, which an official source confirms; the line-up itself is not listed")
    else:
        put("performers", "unknown", performers, [], "names inferred from an unverified title")
    availability = verified.get("ticket_link")
    sold_out = next((c for c in (research or {}).get("unverified_claims", []) if c["field"] == "sold_out"), None)
    if sold_out:
        put("availability", "partial", "udsolgt (ikke bekræftet)", sold_out.get("sources", []), sold_out["reason"])
    elif availability and availability["status"] == "verified":
        put("availability", "confirmed", "billetsalg via verificeret billetlink", [availability["source"]],
            "ticket link verified by a person")
    else:
        put("availability", "unknown", None, [], "ticket availability is never assumed")
    proposals = conn.execute("SELECT COUNT(*) FROM review_items WHERE entity_type = 'event' AND entity_id = ? AND "
                             "field = 'event_status' AND status = 'pending'", (event_id,)).fetchone()[0]
    if event["event_status"] == "cancelled":
        put("cancellation", "confirmed", "aflyst", [f"event:{event_id}"], "the event is marked cancelled",
            current_record=True)
    elif proposals:
        put("cancellation", "conflicting", "mulig aflysning", [f"event:{event_id}"],
            "an official page indicates cancellation; awaiting a person's decision")
    elif facts["date"]["status"] == "confirmed":
        put("cancellation", "confirmed", "ikke aflyst", facts["date"]["sources"],
            "the official source lists the event without cancellation")
    else:
        put("cancellation", "unknown", None, [], "no official confirmation either way")
    sources = []
    if research:
        for ref, s in research["sources"].items():
            sources.append({"ref": ref, "kind": s["kind"], "url": s["url"], "publisher": s["publisher"],
                            "observed_at": s["observed_at"], "excerpt": (s["excerpt"] or "")[:300]})
    for r in conn.execute("SELECT r.source_id, r.source_url, r.last_seen_at, s.kind, s.trust_rank, s.name FROM "
                          "event_source_records r JOIN event_sources s ON s.source_id = r.source_id WHERE r.event_id = ? "
                          "ORDER BY s.trust_rank DESC", (event_id,)):
        sources.append({"ref": f"listing:{r['source_id']}", "kind": r["kind"], "url": r["source_url"],
                        "publisher": r["name"], "observed_at": r["last_seen_at"], "trust_rank": r["trust_rank"],
                        "excerpt": ""})
    official = next((s for s in sources if s["kind"] in ("official", "venue", "organizer", "ticketing")
                     and s.get("url")), None)
    essential = [facts[f]["status"] for f in ESSENTIAL]
    score = round(sum(WEIGHT[facts[f]["status"]] for f in FIELDS if f in facts) / len(FIELDS) * 0.5
                  + sum(WEIGHT[s] for s in essential) / len(essential) * 0.5, 2)
    reasons = [f"{FIELDS[f]}: {facts[f]['status_label'].lower()}" for f in ESSENTIAL]
    conflicts = [f for f, v in facts.items() if v["status"] == "conflicting"]
    stale = [f for f, v in facts.items() if v["status"] == "stale"]
    if conflicts:
        score = min(score, 0.3)
        reasons.append("modstridende kilder: " + ", ".join(FIELDS[f] for f in conflicts))
    if stale:
        reasons.append("forældet efter ændring: " + ", ".join(FIELDS[f] for f in stale))
    if not research:
        reasons.append("ingen aktuel research")
    identity = {"event_id": event_id, "title": event["display_title"] or event["canonical_title"],
                "category": event["category"], "start": event["start_datetime"], "city": event["city"],
                "status": event["event_status"], "official_url": event["official_event_url"],
                "event_version": event["version"]}
    return {"event_id": event_id, "identity": identity, "official_source": official, "sources": sources,
            "facts": facts, "confirmed": {f: v["value"] for f, v in facts.items() if v["status"] == "confirmed"},
            "unconfirmed": {f: v["value"] for f, v in facts.items() if v["status"] in ("partial", "unknown", "stale")
                            and v["value"] not in (None, "")},
            "conflicts": conflicts, "stale": stale, "changes_since_research": changed_since_research,
            "research_id": research["research_id"] if research else None, "researched_at": researched_at,
            "confidence": score, "confidence_reason": "; ".join(reasons)}


def _fingerprint(dossier: dict) -> str:
    material = {k: dossier[k] for k in ("identity", "facts", "research_id")}
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode()).hexdigest()


class Dossiers:
    def __init__(self, conn: sqlite3.Connection, *, clock=utc_now):
        self.conn, self.clock = conn, clock

    def current(self, event_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM research_dossiers WHERE event_id = ? AND status = 'current'",
                                (event_id,)).fetchone()
        return _load(row) if row else None

    def history(self, event_id: str) -> list[dict]:
        return [_load(r) for r in self.conn.execute("SELECT * FROM research_dossiers WHERE event_id = ? ORDER BY "
                                                    "version DESC", (event_id,))]

    def refresh(self, event_id: str, *, actor: str = "dossiers") -> tuple[dict, bool]:
        """Store a new version when anything material changed. Idempotent: unchanged facts store nothing."""
        dossier = compute(self.conn, event_id)
        fingerprint = _fingerprint(dossier)
        previous = self.current(event_id)
        if previous and previous["fingerprint"] == fingerprint:
            return previous, False
        changes = []
        if previous:
            for field, fact in dossier["facts"].items():
                before = previous["facts"].get(field, {})
                if before.get("value") != fact["value"] or before.get("status") != fact["status"]:
                    changes.append({"field": field, "from": before.get("value"), "to": fact["value"],
                                    "status_from": before.get("status"), "status_to": fact["status"]})
        now = self.clock()
        dossier_id = str(uuid.uuid4())
        version = (previous["version"] + 1) if previous else 1
        with transaction(self.conn):
            self.conn.execute("UPDATE research_dossiers SET status = 'superseded' WHERE event_id = ? AND status = "
                              "'current'", (event_id,))
            self.conn.execute(
                "INSERT INTO research_dossiers(dossier_id, event_id, version, status, fingerprint, research_id, "
                "event_version, identity_json, facts_json, sources_json, changes_json, confidence, confidence_reason, "
                "researched_at, created_at) VALUES (?, ?, ?, 'current', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (dossier_id, event_id, version, fingerprint, dossier["research_id"],
                 dossier["identity"]["event_version"], json.dumps(dossier["identity"], ensure_ascii=False),
                 json.dumps(dossier["facts"], ensure_ascii=False, default=str),
                 json.dumps(dossier["sources"], ensure_ascii=False),
                 json.dumps({"since_previous": changes, "since_research": dossier["changes_since_research"]},
                            ensure_ascii=False, default=str),
                 dossier["confidence"], dossier["confidence_reason"], dossier["researched_at"], iso(now)))
            audit.record(self.conn, actor, "dossier.version", "event", event_id,
                         {"version": version, "confidence": dossier["confidence"], "changes": len(changes)}, now)
        return self.current(event_id), True

    def refresh_upcoming(self, *, today: str, limit: int = 500, actor: str = "scheduler") -> dict:
        ids = [r[0] for r in self.conn.execute(
            "SELECT DISTINCT e.event_id FROM events e JOIN event_site_links l ON l.event_id = e.event_id AND "
            "l.active = 1 WHERE e.start_date >= ? ORDER BY e.start_date LIMIT ?", (today, limit))]
        created = sum(self.refresh(i, actor=actor)[1] for i in ids)
        return {"events": len(ids), "new_versions": created}


def _load(row: sqlite3.Row) -> dict:
    data = dict(row)
    for key in ("identity", "facts", "sources", "changes"):
        data[key] = json.loads(data.pop(f"{key}_json"))
    return data


def stale_essentials(conn: sqlite3.Connection, event_id: str) -> list[str]:
    """Essential facts that changed in the event record after the research that confirmed them."""
    try:
        dossier = compute(conn, event_id)
    except ValueError:
        return []
    return [FIELDS[f] for f in ESSENTIAL if dossier["facts"][f]["status"] == "stale"]


def fact_table(dossier: dict) -> list[tuple[str, str, str]]:
    return [(v["label"], v["status_label"], "" if v["value"] in (None, "") else
             ", ".join(v["value"]) if isinstance(v["value"], list) else str(v["value"]))
            for v in dossier["facts"].values()]
