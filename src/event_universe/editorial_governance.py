"""Central editorial governance. The Editor-in-Chief's mandatory checks stay authoritative; this module only adds
the documented human-review conditions that a passing check list cannot express (a genuine uncertainty), and the
read models that explain automatic approval. Nothing here weakens a rule or approves anything on its own."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

MANDATORY_CHECKS = (
    ("unsupported_claims", "Every claim resolves to verified research facts"),
    ("dates", "Every date matches the events"),
    ("times", "Every time matches the events or a verified fact"),
    ("venue_names", "Venues named exactly; no unrelated venues"),
    ("duplicate_content", "Overlap with other content below 40 % (fails at 60 %)"),
    ("missing_sources", "Source references on the draft and on every claim"),
    ("image_rights", "No attached image without licence evidence"),
    ("repetitive_language", "No clichés or repeated sentence openings"),
    ("popularity_claims", "No popularity or sell-out wording without a verified source"),
    ("process_language", "No process wording"),
    ("editorial_value", "Enough words, two sections, clear what/where/when"),
    # Phase 8.3 (ADR-0078): stricter only; no earlier check was changed or removed.
    ("fabricated_quotes", "Quotes only verbatim from a stored source; no invented quotes or expert statements"),
)
HUMAN_REVIEW_REASONS = {
    "failed_check": "A mandatory editorial check failed",
    "unverified_material_fact": "A material fact could not be verified",
    "source_conflict": "Sources conflict on an important fact",
    "revision_limit": "The revision limit was reached",
    "stalled_revision": "A revision did not change the draft",
    "eic_human_judgement": "The Editor-in-Chief asked for human judgement",
    "human_hold": "Held by a person",
    "site_exception_escalation": "A destination site escalated a concern",
    "legacy_missing_provenance": "Legacy hold: the original reason was not recorded and cannot be proven",
    "outdated_research": "An essential fact changed after the research that confirmed it",
}
PROVENANCE = {"recorded": "recorded at decision time", "backfilled": "copied from the audit log (no reasons)",
              "reconstructed": "reasons reconstructed from stored evidence",
              "legacy_missing": "legacy decision; reasons unknown"}


def reason_label(code: str) -> str:
    return HUMAN_REVIEW_REASONS.get(code.split(":", 1)[0], code.replace("_", " "))


def uncertainty_gates(conn: sqlite3.Connection, draft: dict, *, human_judgement: str = "") -> list[dict]:
    """Conditions that keep an otherwise passing draft from automatic approval."""
    from .fact_verification import article_fact_gates
    from .intelligence.dossiers import stale_essentials

    reasons = article_fact_gates(conn, draft)
    for event_id in draft.get("event_ids", []):
        stale = stale_essentials(conn, event_id)
        if stale:
            reasons.append({"code": "outdated_research", "detail": f"{event_id}: {', '.join(stale)} changed after the "
                                                                   "research; new research is needed"})
    if human_judgement.strip():
        reasons.append({"code": "eic_human_judgement", "detail": human_judgement.strip()[:500]})
    return reasons


def legacy_hold_evidence(conn: sqlite3.Connection, decision: sqlite3.Row, max_revisions: int) -> dict:
    """Explain a backfilled hold only from stored records: the reasons with their evidence, or what is missing."""
    cid, rev = decision["content_id"], decision["revision"]
    missing: list[str] = []
    review = conn.execute(
        "SELECT review_id, verdict, findings_json FROM content_reviews WHERE content_id = ? AND revision = ? AND kind = "
        "'editorial' AND reviewer_agent = 'editor-in-chief' AND created_at <= ? ORDER BY created_at DESC, review_id "
        "DESC LIMIT 1", (cid, rev, decision["decided_at"])).fetchone()
    run = conn.execute("SELECT run_id, decision, execution_mode FROM agent_runs WHERE agent_id = 'editor-in-chief' AND "
                       "status = 'completed' AND decision LIKE ? ORDER BY started_at DESC LIMIT 1",
                       (f"%{cid}@{rev}: % -> unresolved%",)).fetchone()
    earlier = conn.execute("SELECT COUNT(*) FROM editorial_decisions WHERE content_id = ? AND status = "
                           "'revision_requested' AND decision_id < ?", (cid, decision["decision_id"])).fetchone()[0]
    setting_changes = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'settings.changed' AND entity_id = "
                                   "'max_revisions'").fetchone()[0]
    fails = [f for f in json.loads(review["findings_json"]) if f.get("status") == "fail"] if review else []
    if review is None or review["verdict"] != "revise":
        missing.append("no Editor-in-Chief 'revise' review for this revision")
    elif not fails:
        missing.append("the review records no failed check")
    if run is None:
        missing.append("no Editor-in-Chief run recording this hold")
    if setting_changes:
        missing.append("max_revisions was changed; the limit at decision time is not provable")
    stalled = bool(run and "identical to the previous one" in run["decision"])
    if run and not stalled and earlier < max_revisions:
        missing.append(f"only {earlier} revision cycle(s) recorded before the hold (limit {max_revisions})")
    evidence = [f"content_reviews #{review['review_id']}" if review else None,
                f"agent_runs {run['run_id']} ({run['execution_mode']}): '{run['decision'][:400]}'" if run else None,
                f"{earlier} earlier revision request(s) in editorial_decisions",
                None if setting_changes else f"max_revisions {max_revisions}, never changed (audit_log)"]
    evidence = [e for e in evidence if e]
    if missing:
        return {"complete": False, "missing": missing, "evidence": evidence, "reasons": []}
    reasons = [{"code": f"failed_check:{f['check']}", "detail": f.get("detail", "")[:300]} for f in fails]
    reasons.append({"code": "stalled_revision", "detail": "the Editor-in-Chief run recorded an identical revision"}
                   if stalled else {"code": "revision_limit",
                                    "detail": f"{earlier} of {max_revisions} revision cycles used"})
    for reason in reasons:
        reason["evidence"] = evidence
    return {"complete": True, "missing": [], "evidence": evidence, "reasons": reasons}


def reconstruct_legacy_holds(conn: sqlite3.Connection, *, actor: str, max_revisions: int, apply: bool = False,
                             now: datetime | None = None) -> list[dict]:
    """Backfilled holds without reasons: add reasons where stored evidence proves them (provenance
    'reconstructed'), otherwise mark them 'legacy_missing'. The draft's status is never changed. Idempotent."""
    from . import audit
    from .db import transaction

    results = []
    rows = conn.execute("SELECT * FROM editorial_decisions WHERE status = 'unresolved' AND provenance = 'backfilled' "
                        "AND reasons_json = '[]' ORDER BY decision_id").fetchall()
    for row in rows:
        found = legacy_hold_evidence(conn, row, max_revisions)
        provenance = "reconstructed" if found["complete"] else "legacy_missing"
        reasons = found["reasons"] or [{"code": "legacy_missing_provenance", "detail": "; ".join(found["missing"]),
                                        "evidence": found["evidence"]}]
        results.append({"decision_id": row["decision_id"], "content_id": row["content_id"],
                        "revision": row["revision"], "provenance": provenance, "reasons": reasons})
        if apply:
            with transaction(conn):
                conn.execute("UPDATE editorial_decisions SET reasons_json = ?, provenance = ? WHERE decision_id = ? "
                             "AND provenance = 'backfilled'",
                             (json.dumps(reasons, ensure_ascii=False), provenance, row["decision_id"]))
                audit.record(conn, actor, "editorial.decision_provenance", "content", row["content_id"],
                             {"decision_id": row["decision_id"], "provenance": provenance,
                              "reasons": [r["code"] for r in reasons]}, now)
    return results


def automatic_summary(decisions: list[dict]) -> dict | None:
    """The latest central decision, labelled automatic or human, for display."""
    if not decisions:
        return None
    latest = decisions[0]
    return {**latest, "automatic": latest["mode"] == "automatic",
            "reason_labels": [f"{reason_label(r['code'])}: {r.get('detail', '')}" for r in latest["reasons"]]}


def editorial_metrics(conn: sqlite3.Connection, since: datetime | None = None) -> dict:
    """Counts from the decision log and content records; nothing estimated."""
    since_s = since.isoformat(timespec="seconds") if since else ""
    decisions = conn.execute(
        "SELECT status, mode, COUNT(*) AS n FROM editorial_decisions WHERE decided_at >= ? GROUP BY 1, 2",
        (since_s,)).fetchall()
    by = {(r["status"], r["mode"]): r["n"] for r in decisions}
    first = conn.execute(
        "SELECT AVG((julianday(d.decided_at) - julianday(i.created_at)) * 24) FROM content_items i JOIN "
        "(SELECT content_id, MIN(decided_at) AS decided_at FROM editorial_decisions WHERE status IN ('approved', "
        "'rejected', 'unresolved') GROUP BY content_id) d ON d.content_id = i.content_id").fetchone()[0]
    failed: dict[str, int] = {}
    for row in conn.execute("SELECT findings_json FROM content_reviews WHERE kind = 'editorial'"):
        for check in json.loads(row["findings_json"]):
            if check.get("status") == "fail":
                failed[check["check"]] = failed.get(check["check"], 0) + 1
    reasons: dict[str, int] = {}
    for row in conn.execute("SELECT reasons_json FROM editorial_decisions WHERE status = 'unresolved'"):
        for reason in json.loads(row["reasons_json"]):
            key = reason["code"].split(":", 1)[0]
            reasons[key] = reasons.get(key, 0) + 1
    return {
        "generated": conn.execute("SELECT COUNT(*) FROM content_items").fetchone()[0],
        "revisions": conn.execute("SELECT COUNT(*) FROM content_revisions").fetchone()[0],
        "auto_approved": by.get(("approved", "automatic"), 0),
        "human_approved": by.get(("approved", "human"), 0),
        "held_automatic": by.get(("unresolved", "automatic"), 0),
        "rejected": by.get(("rejected", "automatic"), 0) + by.get(("rejected", "human"), 0),
        "revision_requests": by.get(("revision_requested", "automatic"), 0) + by.get(("revision_requested", "human"), 0),
        "avg_hours_to_first_decision": round(first, 2) if first is not None else None,
        "avg_revision_cycles": conn.execute("SELECT ROUND(AVG(revision_cycles), 2) FROM content_items").fetchone()[0],
        "failed_checks": dict(sorted(failed.items(), key=lambda kv: -kv[1])),
        "hold_reasons": reasons,
    }
