"""Image research workflow on the Media Engine (Phase 8.2):

1. identify an image need → 2. open a research request → 3. register candidates (URL references; nothing is
downloaded) → 4. check source and licence → 5. send to rights review → 6. a person approves or rejects →
7. the approved image is linked to its event or article.

No step approves rights automatically; unknown rights are never usable (Media Engine rules). Venues and editorial
sections are recorded as resolved targets; public rendering of venue/section images is prepared, not active."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from .. import audit
from ..db import iso, transaction, utc_now
from ..media.registry import MediaError, MediaRegistry, usability
from ..media_rights import _cc_problem

TARGETS = ("event", "article", "guide", "venue", "section")
DEFERRED_JOB = "image_request_deferred"
LINKABLE = {"event": "event", "article": "article", "guide": "article"}
OPEN = ("open", "candidates", "in_review")


class ImageResearchError(ValueError):
    pass


def _kept(asset) -> dict:
    """The documentation already on a media record, so a status change does not erase it."""
    return {"license_type": asset["license_type"], "license_name": asset["license_name"],
            "license_url": asset["license_url"], "evidence": asset["rights_evidence"],
            "attribution": asset["attribution"]}


class ImageResearch:
    def __init__(self, conn: sqlite3.Connection, *, clock=utc_now, registry: MediaRegistry | None = None):
        self.conn, self.clock = conn, clock
        self.registry = registry or MediaRegistry(conn, clock=clock)

    # 1-2. needs and requests ----------------------------------------------------------------------------------
    def request(self, target_type: str, target_id: str, *, reason: str, actor: str) -> tuple[str, bool]:
        if target_type not in TARGETS:
            raise ImageResearchError(f"target must be one of {TARGETS}")
        if not reason.strip():
            raise ImageResearchError("a reason is required")
        row = self.conn.execute("SELECT request_id FROM image_research_requests WHERE target_type = ? AND target_id = ? "
                                "AND status IN ('open', 'candidates', 'in_review')", (target_type, target_id)).fetchone()
        if row:
            return row[0], False
        request_id, now = str(uuid.uuid4()), self.clock()
        from .. import quotas
        quotas.check(self.conn, ["quota_image_requests_per_day"], now=now)  # raises QuotaExceeded when enforced
        with transaction(self.conn):
            self.conn.execute("INSERT INTO image_research_requests(request_id, target_type, target_id, reason, status, "
                              "requested_by, created_at, updated_at) VALUES (?, ?, ?, ?, 'open', ?, ?, ?)",
                              (request_id, target_type, target_id, reason.strip()[:500], actor, iso(now), iso(now)))
            audit.record(self.conn, actor, "image_research.request", target_type, target_id,
                         {"request": request_id, "reason": reason[:200]}, now)
        return request_id, True

    def identify_needs(self, *, today: date, actor: str = "image-research", limit: int = 200,
                       cap: int | None = None, site_cap: int | None = None) -> dict:
        """Upcoming site events and central articles without a usable image get a request (idempotent).
        With a daily cap (explicit, or the configured image quotas when quota enforcement is on) the needs are
        prioritised and whatever does not fit is queued for a later window — never dropped, never completed."""
        from ..quotas import QuotaExceeded
        if cap is None and site_cap is None:
            cap, site_cap = self._configured_caps()
        result = {"requests_created": 0}
        try:
            if cap is None and site_cap is None:
                self._identify_needs(result, today=today, actor=actor, limit=limit)
            else:
                self._identify_capped(result, self.needs(today=today, limit=limit), actor=actor, cap=cap,
                                      site_cap=site_cap)
        except QuotaExceeded as exc:
            result.update(paused=str(exc), resume_at=exc.resume_at.isoformat())
        return result

    def _configured_caps(self) -> tuple[int | None, int | None]:
        from .. import quotas
        if not quotas.enforced(self.conn):
            return None, None
        cap = quotas._global_limits(self.conn)["quota_image_requests_per_day"] or None
        site_caps = {quotas._site_limits(self.conn, s[0])["quota_site_image_requests_per_day"]
                     for s in self.conn.execute("SELECT site_id FROM sites WHERE active = 1")}
        site_cap = max(site_caps) if site_caps and max(site_caps) else None
        return cap, site_cap

    def needs(self, *, today: date, limit: int = 200, only: tuple[str, str] | None = None) -> list[dict]:
        """Open image needs, highest editorial value first: articles (approved before in review), then events that
        belong to a selected story, then the soonest events. Targets with a usable image or an open request are
        not needs. ``only`` restricts the lookup to one target."""
        out = []
        article = " AND i.content_id = ?" if only else ""
        for row in self.conn.execute(
                "SELECT i.content_id, i.status, COALESCE(o.score, 0) AS score, COALESCE(o.event_ids_json, '[]') AS "
                "events FROM content_items i LEFT JOIN opportunities o ON o.opportunity_id = i.opportunity_id WHERE "
                f"i.status IN ('approved', 'in_review', 'unresolved'){article} LIMIT ?",
                ((only[1],) if only else ()) + (limit,)).fetchall() if not only or only[0] == "article" else []:
            base = {"approved": 300, "in_review": 250, "unresolved": 200}[row["status"]]
            out.append({"target_type": "article", "target_id": row["content_id"], "priority": base + row["score"] * 10,
                        "events": json.loads(row["events"]),
                        "reason": "artikel uden billede med dokumenterede rettigheder"})
        event = " AND e.event_id = ?" if only else ""
        for row in self.conn.execute(
                "SELECT e.event_id, e.start_date, (SELECT MAX(o.score) FROM opportunities o, json_each(o.event_ids_json) "
                "j WHERE j.value = e.event_id AND o.status IN ('selected', 'covered')) AS story FROM events e WHERE "
                "e.start_date >= ? AND e.event_status NOT IN ('cancelled', 'archived') AND EXISTS (SELECT 1 FROM "
                f"event_site_links l WHERE l.event_id = e.event_id AND l.active = 1){event} ORDER BY e.start_date "
                "LIMIT ?", (today.isoformat(),) + ((only[1],) if only else ()) + (limit,)).fetchall() \
                if not only or only[0] == "event" else []:
            days = (date.fromisoformat(row["start_date"]) - today).days
            out.append({"target_type": "event", "target_id": row["event_id"],
                        "priority": (100 + row["story"] * 10 if row["story"] is not None else 0) + max(0, 60 - days),
                        "events": [row["event_id"]],
                        "reason": "kommende event uden billede med dokumenterede rettigheder"})
        out = [n for n in out if not self._has_usable(n["target_type"], n["target_id"], today) and not
               self.conn.execute("SELECT 1 FROM image_research_requests WHERE target_type = ? AND target_id = ? AND "
                                 "status IN ('open', 'candidates', 'in_review')",
                                 (n["target_type"], n["target_id"])).fetchone()]
        return sorted(out, key=lambda n: (-n["priority"], n["target_type"], n["target_id"]))

    def _sites(self, event_ids: list[str]) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT DISTINCT site_id FROM event_site_links WHERE active = 1 AND event_id IN (SELECT value FROM "
            "json_each(?)) ORDER BY site_id", (json.dumps(event_ids),))]

    def _identify_capped(self, result: dict, needs: list[dict], *, actor: str, cap: int | None,
                         site_cap: int | None) -> None:
        from .. import quotas
        now = self.clock()
        since = iso(now - timedelta(days=1))
        window = [r[0] for r in self.conn.execute("SELECT created_at FROM image_research_requests WHERE created_at >= ? "
                                                  "ORDER BY created_at", (since,))]
        used = len(window)
        site_used = {s[0]: len(quotas.site_image_requests(self.conn, s[0], since))
                     for s in self.conn.execute("SELECT site_id FROM sites WHERE active = 1")}
        result.update(deferred=0, deferred_daily_cap=0, deferred_site_cap=0, created_by_site={})
        for need in needs:
            sites = self._sites(need["events"])
            if cap is not None and used >= cap:
                why = "daily cap"
            elif site_cap is not None and sites and all(site_used.get(s, 0) >= site_cap for s in sites):
                why = "site cap"  # only when every site the need belongs to is full
            else:
                request_id, created = self.request(need["target_type"], need["target_id"], reason=need["reason"],
                                                   actor=actor)
                if created:
                    used += 1
                    window.append(iso(now))
                    result["requests_created"] += 1
                    for s in sites:
                        site_used[s] = site_used.get(s, 0) + 1
                        result["created_by_site"][s] = result["created_by_site"].get(s, 0) + 1
                continue
            self._defer(need, why, actor=actor, window=window, cap=cap)
            result["deferred"] += 1
            result["deferred_daily_cap" if why == "daily cap" else "deferred_site_cap"] += 1
        if result["deferred_daily_cap"]:
            frees = datetime.fromisoformat(window[-cap]) + timedelta(days=1) if cap and len(window) >= cap else now
            result.update(paused=f"daily image request cap {cap} reached; {result['deferred_daily_cap']} need(s) "
                                 "queued for the next window", resume_at=frees.isoformat())

    def _defer(self, need: dict, why: str, *, actor: str, window: list[str], cap: int | None) -> bool:
        """Queue a need for the next window (one queued entry per need); audited, never dropped."""
        from ..jobs import JobQueue
        now = self.clock()
        if self.conn.execute("SELECT 1 FROM jobs WHERE job_type = ? AND state = 'queued' AND "
                             "json_extract(payload_json, '$.target_id') = ? AND json_extract(payload_json, "
                             "'$.target_type') = ?", (DEFERRED_JOB, need["target_id"], need["target_type"])).fetchone():
            return False
        frees = datetime.fromisoformat(window[-cap]) + timedelta(days=1) if cap and len(window) >= cap else \
            now + timedelta(days=1)
        JobQueue(self.conn).enqueue(DEFERRED_JOB, {**{k: need[k] for k in ("target_type", "target_id", "reason",
                                                                           "priority")}, "why": why},
                                    f"{DEFERRED_JOB}:{need['target_type']}:{need['target_id']}:{iso(now)}",
                                    run_after=max(frees, now + timedelta(minutes=1)), now=now)
        audit.record(self.conn, actor, "image_research.deferred", need["target_type"], need["target_id"],
                     {"why": why, "priority": need["priority"]}, now)
        return True

    def run_deferred(self, payload: dict, *, today: date, actor: str = "scheduler") -> dict:
        """A queued need comes back: still a need? then the same caps decide again (create or queue again)."""
        current = self.needs(today=today, only=(payload["target_type"], payload["target_id"]))
        if not current:
            return {"skipped": "no longer a need (image found, request open, event past or article closed)"}
        cap, site_cap = self._configured_caps()
        result = {"requests_created": 0}
        if cap is None and site_cap is None:
            result["requests_created"] = int(self.request(payload["target_type"], payload["target_id"],
                                                          reason=payload["reason"], actor=actor)[1])
            return result
        self._identify_capped(result, current, actor=actor, cap=cap, site_cap=site_cap)
        return result

    def _identify_needs(self, result: dict, *, today: date, actor: str, limit: int) -> None:
        events = self.conn.execute(
            "SELECT DISTINCT e.event_id FROM events e JOIN event_site_links l ON l.event_id = e.event_id AND l.active = 1 "
            "WHERE e.start_date >= ? AND e.event_status NOT IN ('cancelled', 'archived') ORDER BY e.start_date LIMIT ?",
            (today.isoformat(), limit)).fetchall()
        for (event_id,) in events:
            if not self._has_usable("event", event_id, today):
                result["requests_created"] += self.request(
                    "event", event_id, reason="kommende event uden billede med dokumenterede rettigheder",
                    actor=actor)[1]
        for (content_id,) in self.conn.execute("SELECT content_id FROM content_items WHERE status IN ('approved', "
                                               "'in_review', 'unresolved') LIMIT ?", (limit,)).fetchall():
            if not self._has_usable("article", content_id, today):
                result["requests_created"] += self.request(
                    "article", content_id, reason="artikel uden billede med dokumenterede rettigheder",
                    actor=actor)[1]

    def _has_usable(self, target_type: str, target_id: str, today: date) -> bool:
        for row in self.conn.execute("SELECT a.* FROM media_links m JOIN media_assets a ON a.media_id = m.media_id WHERE "
                                     "m.target_type = ? AND m.target_id = ?", (target_type, target_id)):
            if usability(row, today)[0]:
                return True
        return False

    # 3-4. candidates and checks ----------------------------------------------------------------------------------
    def add_candidate(self, request_id: str, *, original_url: str, actor: str, source_url: str | None = None,
                      creator: str = "", license_name: str = "", license_url: str = "", evidence: str = "",
                      relevance: float = 0.5, rationale: str = "", proposed_alt: str = "", title: str = "") -> str:
        req = self.get(request_id)
        if req["status"] not in OPEN:
            raise ImageResearchError(f"request is {req['status']}")
        if not 0 <= relevance <= 1:
            raise ImageResearchError("relevance must be between 0 and 1")
        media_id = self.registry.register_reference(original_url, actor=actor, source_url=source_url or None,
                                                    title=title or rationale[:120], source_name=urlsplit(
                                                        source_url or original_url).hostname or "", creator=creator,
                                                    provenance={"image_research": request_id})
        check = self.source_check(original_url, source_url, license_name, license_url, evidence)
        now = self.clock()
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO image_research_candidates(request_id, media_id, relevance, rationale, proposed_alt, "
                "source_check_json, status, proposed_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'proposed', ?, "
                "?, ?) ON CONFLICT(request_id, media_id) DO UPDATE SET relevance = excluded.relevance, rationale = "
                "excluded.rationale, proposed_alt = excluded.proposed_alt, source_check_json = excluded.source_check_json, "
                "updated_at = excluded.updated_at",
                (request_id, media_id, relevance, rationale[:500], proposed_alt[:300], json.dumps(check), actor,
                 iso(now), iso(now)))
            if license_name or evidence:
                # Documentation is stored on the media record; the status stays unapproved.
                self.conn.execute("UPDATE media_assets SET license_name = ?, license_url = ?, rights_evidence = ?, "
                                  "alt_text = CASE WHEN alt_text = '' THEN ? ELSE alt_text END, updated_at = ? WHERE "
                                  "media_id = ? AND rights_status != 'approved'",
                                  (license_name[:200], license_url or None, evidence[:2000], proposed_alt[:300], iso(now),
                                   media_id))
            self.conn.execute("UPDATE image_research_requests SET status = 'candidates', updated_at = ? WHERE request_id = ? "
                              "AND status = 'open'", (iso(now), request_id))
            audit.record(self.conn, actor, "image_research.candidate", "media", media_id,
                         {"request": request_id, "check": check["verdict"]}, now)
        return media_id

    @staticmethod
    def source_check(original_url: str, source_url: str | None, license_name: str, license_url: str,
                     evidence: str) -> dict:
        problems, notes = [], []
        if not original_url.startswith("https://"):
            problems.append("image URL is not HTTPS")
        if source_url and urlsplit(source_url).hostname and urlsplit(original_url).hostname and \
                urlsplit(source_url).hostname.split(".")[-2:] != urlsplit(original_url).hostname.split(".")[-2:]:
            notes.append("image is hosted on another domain than the source page")
        named = f"{license_name} {license_url}".lower()
        cc = _cc_problem(license_name or "", license_url or "") if (
            "creativecommons" in named or "creative commons" in named or named.startswith("cc ")) else None
        if cc:
            problems.append(f"licence not allowed: {cc}")
        if not evidence.strip():
            notes.append("no licence documentation yet")
        verdict = "blocked" if problems else "needs_documentation" if not evidence.strip() else "ready_for_review"
        return {"verdict": verdict, "problems": problems, "notes": notes}

    # 5-7. review and attach ------------------------------------------------------------------------------------
    def send_to_review(self, request_id: str, *, actor: str) -> int:
        now = self.clock()
        with transaction(self.conn):
            moved = self.conn.execute("UPDATE image_research_candidates SET status = 'rights_review', updated_at = ? WHERE "
                                      "request_id = ? AND status = 'proposed'", (iso(now), request_id)).rowcount
            if moved:
                self.conn.execute("UPDATE image_research_requests SET status = 'in_review', updated_at = ? WHERE "
                                  "request_id = ?", (iso(now), request_id))
                for (media_id,) in self.conn.execute("SELECT media_id FROM image_research_candidates WHERE request_id = ? "
                                                     "AND status = 'rights_review'", (request_id,)).fetchall():
                    asset = self.registry.get(media_id)
                    if asset["rights_status"] == "unknown":
                        self.registry.set_rights(media_id, "pending_review", actor=actor,
                                                 note=f"image research request {request_id}", **_kept(asset))
                audit.record(self.conn, actor, "image_research.review", "image_request", request_id,
                             {"candidates": moved}, now)
        return moved

    def decide(self, request_id: str, media_id: str, *, approve: bool, actor: str, note: str = "",
               license_type: str = "", license_name: str = "", license_url: str = "", evidence: str = "",
               attribution: str = "", expires_at: str = "") -> str:
        """A person's decision. Approval goes through the Media Engine's rights validation and then links the image."""
        req = self.get(request_id)
        cand = self.conn.execute("SELECT * FROM image_research_candidates WHERE request_id = ? AND media_id = ?",
                                 (request_id, media_id)).fetchone()
        if cand is None or cand["status"] not in ("proposed", "rights_review"):
            raise ImageResearchError("no open candidate")
        if not actor.startswith("user:"):
            raise ImageResearchError("only a person can decide image rights")
        now = self.clock()
        if not approve:
            if not note.strip():
                raise ImageResearchError("a reason is required to reject")
            with transaction(self.conn):
                self.registry.set_rights(media_id, "rejected", actor=actor, note=note,
                                         **_kept(self.registry.get(media_id)))
                self._candidate(request_id, media_id, "rejected", note, now)
            return "rejected"
        asset = self.registry.get(media_id)
        try:
            with transaction(self.conn):
                self.registry.set_rights(media_id, "approved", actor=actor, license_type=license_type or "unknown",
                                         license_name=license_name or asset["license_name"],
                                         license_url=license_url or asset["license_url"],
                                         evidence=evidence or asset["rights_evidence"], attribution=attribution,
                                         expires_at=expires_at or None, note=note)
                status = "approved"
                if req["target_type"] in LINKABLE:
                    self.registry.link(media_id, LINKABLE[req["target_type"]], req["target_id"], actor=actor,
                                       role="primary")
                    status = "attached"
                self._candidate(request_id, media_id, status, note, now)
                self.conn.execute("UPDATE image_research_requests SET status = 'resolved', resolved_media_id = ?, "
                                  "updated_at = ? WHERE request_id = ?", (media_id, iso(now), request_id))
                self.conn.execute("UPDATE image_research_candidates SET status = 'rejected', decision_note = ?, "
                                  "updated_at = ? WHERE request_id = ? AND media_id != ? AND status IN ('proposed', "
                                  "'rights_review')", ("another candidate was chosen", iso(now), request_id, media_id))
        except MediaError as exc:
            raise ImageResearchError(str(exc)) from None
        return status

    def _candidate(self, request_id: str, media_id: str, status: str, note: str, now) -> None:
        self.conn.execute("UPDATE image_research_candidates SET status = ?, decision_note = ?, updated_at = ? WHERE "
                          "request_id = ? AND media_id = ?", (status, note[:500], iso(now), request_id, media_id))
        audit.record(self.conn, "image_research", f"image_research.{status}", "media", media_id,
                     {"request": request_id}, now)

    def import_agent_candidates(self, content_id: str, *, actor: str = "image-research") -> int:
        """Bridge from the image-research agent's findings (Phase 3/5 image_candidates) into the workflow."""
        rows = self.conn.execute("SELECT * FROM image_candidates WHERE content_id = ? AND url LIKE 'https://%' AND "
                                 "suitability NOT LIKE 'unsuitable%'", (content_id,)).fetchall()
        if not rows:
            return 0
        request_id, _ = self.request("article", content_id, reason="kandidater fundet af billedresearch-agenten",
                                     actor=actor)
        if self.get(request_id)["status"] not in OPEN:
            return 0
        added = 0
        for r in rows:
            relevance = 0.8 if "og:image" in (r["suitability"] or "") else 0.6
            self.add_candidate(request_id, original_url=r["url"], actor=actor, source_url=r["source_page"],
                               license_name=r["license"] or "", evidence=r["license_evidence"] or "",
                               relevance=relevance, rationale=r["suitability"] or "agent candidate",
                               proposed_alt="", title=f"Kandidat til artikel {content_id[:8]}")
            added += 1
        return added

    # reading -------------------------------------------------------------------------------------------------------
    def get(self, request_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM image_research_requests WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            raise ImageResearchError("unknown request")
        data = dict(row)
        data["candidates"] = [{**dict(c), "source_check": json.loads(c["source_check_json"])} for c in self.conn.execute(
            "SELECT c.*, a.original_url, a.source_url, a.rights_status, a.license_name, a.title FROM "
            "image_research_candidates c JOIN media_assets a ON a.media_id = c.media_id WHERE c.request_id = ? ORDER BY "
            "c.relevance DESC", (request_id,))]
        return data

    def list(self, *, status: str = "", limit: int = 200) -> list[dict]:
        sql, params = "SELECT request_id FROM image_research_requests", []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        return [self.get(r[0]) for r in self.conn.execute(sql + " ORDER BY updated_at DESC LIMIT ?", (*params, limit))]

    def stats(self) -> dict:
        return {"requests": dict(self.conn.execute("SELECT status, COUNT(*) FROM image_research_requests GROUP BY 1")
                                 .fetchall()),
                "candidates": dict(self.conn.execute("SELECT status, COUNT(*) FROM image_research_candidates GROUP BY 1")
                                   .fetchall())}
