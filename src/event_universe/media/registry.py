"""Media registry: registration (deduplicated by SHA-256), metadata, rights decisions, links to events and articles,
usability checks, expiry, history, legacy import and suggestions for a future image-research agent.

Rights policy (docs/MEDIA_RIGHTS_POLICY.md): an image is usable on a site only when a person approved documented
rights whose licence allows commercial editorial use with resizing (Creative Commons NC/ND are refused, reusing the
Phase 5 rules), required attribution is recorded, the rights have not expired or been revoked, and the site is
covered by the permission. Nothing here downloads anything."""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import date, datetime
from typing import Any, Callable, Iterable

from .. import audit
from ..db import iso, transaction, utc_now
from ..media_rights import RightsError, _cc_problem, validate as validate_phase5
from . import pipeline, store as store_mod

STATUSES = ("unknown", "pending_review", "approved", "rejected", "expired", "revoked")
LABELS = {"unknown": "Unknown", "pending_review": "Pending review", "approved": "Approved", "rejected": "Rejected",
          "expired": "Expired", "revoked": "Revoked"}
LICENSE_TYPES = ("unknown", "own_work", "licensed", "public_domain", "creative_commons")
_URL = re.compile(r"^https?://[^\s<>\"']{3,1990}$")
_ID = re.compile(r"^[0-9a-f-]{36}$")


class MediaError(ValueError):
    pass


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _url(value: Any, name: str, *, https: bool = False) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if not _URL.match(text) or (https and not text.startswith("https://")):
        raise MediaError(f"{name} must be a{' https' if https else 'n http(s)'} address")
    return text


def effective_status(row: sqlite3.Row | dict, today: date) -> str:
    if row["rights_status"] == "approved" and row["rights_expires_at"] and row["rights_expires_at"] < today.isoformat():
        return "expired"
    return row["rights_status"]


def usability(row: sqlite3.Row | dict, today: date, site_id: str | None = None) -> tuple[bool, str]:
    """(usable, reason). Checked again at every render; nothing is trusted from earlier decisions."""
    status = effective_status(row, today)
    if status != "approved":
        return False, f"rights {LABELS.get(status, status).lower()}"
    if not (row["rights_evidence"] or "").strip() or row["license_type"] == "unknown":
        return False, "rights are not documented"
    if row["license_type"] in ("licensed", "creative_commons") and not (row["attribution"] or "").strip():
        cc0 = "publicdomain/zero" in (row["license_url"] or "")
        if not cc0:
            return False, "required attribution is missing"
    if row["license_type"] == "creative_commons":
        problem = _cc_problem(row["license_name"] or "", row["license_url"] or "")
        if problem:
            return False, "licence does not allow this use"
    if site_id and row["allowed_sites_json"]:
        if site_id not in json.loads(row["allowed_sites_json"]):
            return False, "permission does not cover this site"
    return True, "approved"


class MediaRegistry:
    def __init__(self, conn: sqlite3.Connection, store: store_mod.LocalMediaStore | None = None, *,
                 clock: Callable[[], datetime] = utc_now, processor=None):
        self.conn, self.store, self.clock = conn, store, clock
        self.processor = processor

    def today(self) -> date:
        return self.clock().astimezone().date()

    def get(self, media_id: str) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM media_assets WHERE media_id = ?", (media_id,)).fetchone()
        if row is None:
            raise MediaError("unknown media")
        return row

    def _history(self, media_id: str, action: str, actor: str, *, before: str | None = None, after: str | None = None,
                 detail: dict | None = None, note: str = "") -> None:
        self.conn.execute(
            "INSERT INTO media_history(media_id, action, from_status, to_status, detail_json, note, actor, occurred_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (media_id, action, before, after,
                                                 json.dumps(detail or {}, ensure_ascii=False, sort_keys=True),
                                                 note[:1000], actor, iso(self.clock())))
        audit.record(self.conn, actor, f"media.{action}", "media", media_id, {"from": before, "to": after,
                                                                            **(detail or {})}, self.clock())

    # -- registration ----------------------------------------------------------------------------------------------
    def register_file(self, data: bytes, *, actor: str, title: str = "", filename: str = "", source_name: str = "",
                      source_url: str | None = None, original_url: str | None = None, creator: str = "",
                      alt_text: str = "", provenance: dict | None = None) -> tuple[str, bool]:
        """Validate, store the original unchanged, build variants. Returns (media_id, created)."""
        if self.store is None:
            raise MediaError("no media store configured")
        info = pipeline.inspect(data)
        processor = self.processor or pipeline.get_processor()
        processor.verify(data, info)
        existing = self.conn.execute("SELECT media_id FROM media_assets WHERE sha256 = ?", (info.sha256,)).fetchone()
        if existing:
            with transaction(self.conn):
                self._history(existing[0], "duplicate_upload", actor, detail={"filename": _clean(filename, 200)})
            return existing[0], False
        variants = processor.variants(data, info)
        key = store_mod.original_key(info.sha256, info.format)
        self.store.put(key, data)
        stored = []
        for v in variants:
            vkey = store_mod.variant_key(info.sha256, v.name, v.format)
            self.store.put(vkey, v.data)
            stored.append((v, vkey))
        media_id = str(uuid.uuid4())
        now = iso(self.clock())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO media_assets(media_id, sha256, title, alt_text, source_name, source_url, original_url, "
                "creator, storage_key, format, width, height, file_size, provenance_json, created_by, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (media_id, info.sha256, _clean(title or filename, 200), _clean(alt_text, 300), _clean(source_name, 200),
                 _url(source_url, "source URL"), _url(original_url, "original URL"), _clean(creator, 200), key,
                 info.format, info.width, info.height, info.size,
                 json.dumps({"method": "upload", "filename": _clean(filename, 200), "processor": processor.name,
                             **(provenance or {})}), actor, now, now))
            for v, vkey in stored:
                self.conn.execute("INSERT INTO media_variants(media_id, variant, format, storage_key, width, height, "
                                  "file_size, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                  (media_id, v.name, v.format, vkey, v.width, v.height, len(v.data), now))
            self._history(media_id, "registered", actor, after="unknown",
                          detail={"sha256": info.sha256, "format": info.format, "size": info.size,
                                  "variants": len(stored)})
        return media_id, True

    def register_reference(self, original_url: str, *, actor: str, source_url: str | None = None, title: str = "",
                           source_name: str = "", creator: str = "", provenance: dict | None = None) -> str:
        """A candidate known only by its address. Nothing is downloaded; rights start as unknown."""
        url = _url(original_url, "image URL", https=True)
        existing = self.conn.execute("SELECT media_id FROM media_assets WHERE original_url = ? AND sha256 IS NULL",
                                     (url,)).fetchone()
        if existing:
            return existing[0]
        media_id, now = str(uuid.uuid4()), iso(self.clock())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO media_assets(media_id, title, source_name, source_url, original_url, creator, "
                "provenance_json, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (media_id, _clean(title, 200), _clean(source_name, 200), _url(source_url, "source URL"), url,
                 _clean(creator, 200), json.dumps({"method": "reference", **(provenance or {})}), actor, now, now))
            self._history(media_id, "registered_reference", actor, after="unknown", detail={"original_url": url})
        return media_id

    def update_metadata(self, media_id: str, fields: dict[str, Any], *, actor: str) -> None:
        row = self.get(media_id)
        clean: dict[str, Any] = {}
        for key, limit in (("title", 200), ("description", 2000), ("alt_text", 300), ("creator", 200),
                           ("source_name", 200)):
            if key in fields:
                clean[key] = _clean(fields[key], limit) if key != "description" else str(fields[key] or "")[:limit]
        if "source_url" in fields:
            clean["source_url"] = _url(fields["source_url"], "source URL")
        if "tags" in fields:
            tags = sorted({_clean(t, 40).lower() for t in fields["tags"] if _clean(t, 40)})[:20]
            clean["tags_json"] = json.dumps(tags, ensure_ascii=False)
        changed = {k: v for k, v in clean.items() if row[k] != v}
        if not changed:
            return
        with transaction(self.conn):
            sets = ", ".join(f"{k} = ?" for k in changed)
            self.conn.execute(f"UPDATE media_assets SET {sets}, updated_at = ? WHERE media_id = ?",
                              (*changed.values(), iso(self.clock()), media_id))
            self._history(media_id, "metadata", actor, detail={"fields": sorted(changed)})

    # -- rights ----------------------------------------------------------------------------------------------------
    def set_rights(self, media_id: str, status: str, *, actor: str, license_type: str = "unknown",
                   license_name: str = "", license_url: str | None = None, evidence: str = "", attribution: str = "",
                   expires_at: str | None = None, allowed_sites: Iterable[str] | None = None, note: str = "") -> str:
        row = self.get(media_id)
        if status not in STATUSES:
            raise MediaError("unknown rights status")
        if license_type not in LICENSE_TYPES:
            raise MediaError("unknown licence type")
        note = (note or "").strip()
        if status in ("rejected", "revoked") and not note:
            raise MediaError("a reason is required to reject or revoke")
        expires = (expires_at or "").strip() or None
        if expires:
            try:
                date.fromisoformat(expires)
            except ValueError:
                raise MediaError("expiry must be a date (YYYY-MM-DD)") from None
        sites = sorted(set(allowed_sites)) if allowed_sites else None
        if sites:
            known = {r[0] for r in self.conn.execute("SELECT site_id FROM sites")}
            if not set(sites) <= known:
                raise MediaError("unknown site in the permission")
        evidence, attribution = evidence.strip()[:2000], attribution.strip()[:300]
        license_name, license_url = license_name.strip()[:200], (license_url or "").strip() or None
        if status == "approved":
            if license_type == "unknown":
                raise MediaError("an approval needs a licence type")
            if expires and expires < self.today().isoformat():
                raise MediaError("the rights have already expired")
            phase5 = {"own_work": "licensed", "licensed": "licensed", "public_domain": "public_domain",
                      "creative_commons": "creative_commons"}[license_type]
            try:
                validate_phase5({"status": phase5, "license": license_name or license_type.replace("_", " "),
                                 "license_url": license_url or "", "attribution": attribution,
                                 "evidence": evidence, "valid_until": expires or ""})
            except RightsError as exc:
                raise MediaError(str(exc)) from None
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE media_assets SET rights_status = ?, license_type = ?, license_name = ?, license_url = ?, "
                "rights_evidence = ?, attribution = ?, rights_expires_at = ?, allowed_sites_json = ?, reviewed_by = ?, "
                "reviewed_at = ?, review_note = ?, updated_at = ? WHERE media_id = ?",
                (status, license_type, license_name, license_url, evidence, attribution, expires,
                 json.dumps(sites) if sites else None, actor, iso(self.clock()), note[:1000], iso(self.clock()),
                 media_id))
            self._history(media_id, "rights", actor, before=row["rights_status"], after=status, note=note,
                          detail={"license_type": license_type, "license": license_name, "license_url": license_url,
                                  "evidence": bool(evidence), "attribution": attribution, "expires": expires,
                                  "sites": sites})
        return status

    def revoke(self, media_id: str, *, actor: str, note: str) -> None:
        row = self.get(media_id)
        self.set_rights(media_id, "revoked", actor=actor, license_type=row["license_type"],
                        license_name=row["license_name"], license_url=row["license_url"],
                        evidence=row["rights_evidence"], attribution=row["attribution"],
                        expires_at=row["rights_expires_at"],
                        allowed_sites=json.loads(row["allowed_sites_json"]) if row["allowed_sites_json"] else None,
                        note=note)

    def sweep_expired(self, *, actor: str = "scheduler") -> list[str]:
        """Record expiry for approved media whose rights ended (rendering already treats them as expired)."""
        today = self.today().isoformat()
        rows = [r[0] for r in self.conn.execute(
            "SELECT media_id FROM media_assets WHERE rights_status = 'approved' AND rights_expires_at < ?", (today,))]
        with transaction(self.conn):
            for media_id in rows:
                self.conn.execute("UPDATE media_assets SET rights_status = 'expired', updated_at = ? WHERE media_id = ?",
                                  (iso(self.clock()), media_id))
                self._history(media_id, "expired", actor, before="approved", after="expired",
                              note="rights expiry date passed")
        return rows

    # -- links -----------------------------------------------------------------------------------------------------
    def link(self, media_id: str, target_type: str, target_id: str, *, actor: str, role: str = "primary",
             position: int = 0, caption: str = "") -> None:
        self.get(media_id)
        table = {"event": ("events", "event_id"), "article": ("content_items", "content_id")}.get(target_type)
        if table is None or role not in ("primary", "gallery"):
            raise MediaError("links go to an event or an article, as primary image or gallery")
        if not self.conn.execute(f"SELECT 1 FROM {table[0]} WHERE {table[1]} = ?", (target_id,)).fetchone():
            raise MediaError(f"unknown {target_type}")
        with transaction(self.conn):
            if role == "primary":
                self.conn.execute("UPDATE media_links SET role = 'gallery' WHERE target_type = ? AND target_id = ? AND "
                                  "role = 'primary' AND media_id != ?", (target_type, target_id, media_id))
            self.conn.execute(
                "INSERT INTO media_links(media_id, target_type, target_id, role, position, caption, created_by, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(media_id, target_type, target_id) DO UPDATE "
                "SET role = excluded.role, position = excluded.position, caption = excluded.caption",
                (media_id, target_type, target_id, role, max(0, min(position, 99)), _clean(caption, 300), actor,
                 iso(self.clock())))
            self.conn.execute("UPDATE media_assets SET updated_at = ? WHERE media_id = ?", (iso(self.clock()), media_id))
            self._history(media_id, "linked", actor, detail={"target": f"{target_type}:{target_id}", "role": role})

    def unlink(self, media_id: str, target_type: str, target_id: str, *, actor: str) -> None:
        with transaction(self.conn):
            count = self.conn.execute("DELETE FROM media_links WHERE media_id = ? AND target_type = ? AND target_id = ?",
                                      (media_id, target_type, target_id)).rowcount
            if count:
                self.conn.execute("UPDATE media_assets SET updated_at = ? WHERE media_id = ?",
                                  (iso(self.clock()), media_id))
                self._history(media_id, "unlinked", actor, detail={"target": f"{target_type}:{target_id}"})

    def sites_using(self, media_id: str) -> list[dict]:
        """Sites where the image can appear: sites linked to its events, or to the events of its articles."""
        rows = self.conn.execute(
            "SELECT DISTINCT s.site_id, s.domain, s.name FROM media_links m JOIN event_site_links l ON l.active = 1 AND "
            "(  (m.target_type = 'event' AND l.event_id = m.target_id) OR (m.target_type = 'article' AND l.event_id IN "
            "(SELECT value FROM content_revisions r JOIN content_items i ON i.content_id = r.content_id AND "
            "r.revision = i.current_revision, json_each(r.event_ids_json) WHERE r.content_id = m.target_id))) "
            "JOIN sites s ON s.site_id = l.site_id WHERE m.media_id = ? ORDER BY s.domain", (media_id,))
        row = self.get(media_id)
        out = []
        for r in rows:
            ok, reason = usability(row, self.today(), r["site_id"])
            out.append({"site_id": r["site_id"], "domain": r["domain"], "name": r["name"], "usable": ok,
                        "reason": reason})
        return out

    # -- reading ---------------------------------------------------------------------------------------------------
    def variants(self, media_id: str) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM media_variants WHERE media_id = ? ORDER BY variant, format",
                                      (media_id,)))

    def history(self, media_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM media_history WHERE media_id = ? ORDER BY "
                                                   "history_id DESC", (media_id,))]

    def links(self, media_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT m.*, CASE m.target_type WHEN 'event' THEN (SELECT COALESCE(display_title, canonical_title) FROM "
            "events WHERE event_id = m.target_id) ELSE (SELECT r.headline FROM content_revisions r JOIN content_items i "
            "ON i.content_id = r.content_id AND r.revision = i.current_revision WHERE r.content_id = m.target_id) END "
            "AS label FROM media_links m WHERE m.media_id = ? ORDER BY m.target_type, m.position", (media_id,))]

    def search(self, *, status: str = "", q: str = "", attached: str = "", missing_docs: bool = False,
               limit: int = 60, offset: int = 0) -> tuple[list[dict], int]:
        where, params = [], []
        today = self.today().isoformat()
        if status == "expired":
            where.append("(a.rights_status = 'expired' OR (a.rights_status = 'approved' AND a.rights_expires_at < ?))")
            params.append(today)
        elif status in STATUSES:
            where.append("a.rights_status = ?")
            params.append(status)
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(a.title LIKE ? ESCAPE '\\' OR a.source_name LIKE ? ESCAPE '\\' OR a.creator LIKE ? ESCAPE '\\' "
                         "OR a.original_url LIKE ? ESCAPE '\\')")
            params += [like] * 4
        if attached == "no":
            where.append("NOT EXISTS (SELECT 1 FROM media_links m WHERE m.media_id = a.media_id)")
        elif attached == "yes":
            where.append("EXISTS (SELECT 1 FROM media_links m WHERE m.media_id = a.media_id)")
        if missing_docs:
            where.append("a.rights_evidence = ''")
        sql = "FROM media_assets a" + (" WHERE " + " AND ".join(where) if where else "")
        total = self.conn.execute(f"SELECT COUNT(*) {sql}", params).fetchone()[0]
        rows = [dict(r) for r in self.conn.execute(
            f"SELECT a.*, (SELECT COUNT(*) FROM media_links m WHERE m.media_id = a.media_id) AS link_count {sql} "
            "ORDER BY a.updated_at DESC, a.media_id LIMIT ? OFFSET ?", (*params, limit, offset))]
        return rows, total

    def stats(self) -> dict:
        today = self.today().isoformat()
        counts = {s: 0 for s in STATUSES}
        for status, n in self.conn.execute("SELECT CASE WHEN rights_status = 'approved' AND rights_expires_at < ? THEN "
                                           "'expired' ELSE rights_status END, COUNT(*) FROM media_assets GROUP BY 1",
                                           (today,)):
            counts[status] = n
        upcoming_without = self.conn.execute(
            "SELECT COUNT(*) FROM events e WHERE e.start_date >= ? AND e.event_status NOT IN ('cancelled', 'archived') "
            "AND EXISTS (SELECT 1 FROM event_site_links l WHERE l.event_id = e.event_id AND l.active = 1) AND NOT EXISTS "
            "(SELECT 1 FROM media_links m JOIN media_assets a ON a.media_id = m.media_id WHERE m.target_type = 'event' "
            "AND m.target_id = e.event_id AND a.rights_status = 'approved' AND (a.rights_expires_at IS NULL OR "
            "a.rights_expires_at >= ?))", (today, today)).fetchone()[0]
        articles_without = self.conn.execute(
            "SELECT COUNT(*) FROM content_items i WHERE i.status = 'approved' AND NOT EXISTS (SELECT 1 FROM media_links m "
            "JOIN media_assets a ON a.media_id = m.media_id WHERE m.target_type = 'article' AND m.target_id = "
            "i.content_id AND a.rights_status = 'approved')").fetchone()[0]
        return {"total": sum(counts.values()), **counts,
                "events_without_images": upcoming_without, "articles_without_images": articles_without,
                "missing_documentation": self.conn.execute(
                    "SELECT COUNT(*) FROM media_assets WHERE rights_evidence = ''").fetchone()[0],
                "unattached": self.conn.execute(
                    "SELECT COUNT(*) FROM media_assets a WHERE NOT EXISTS (SELECT 1 FROM media_links m WHERE "
                    "m.media_id = a.media_id)").fetchone()[0],
                "pending_suggestions": self.conn.execute(
                    "SELECT COUNT(*) FROM media_suggestions WHERE status = 'proposed'").fetchone()[0]}

    # -- legacy and suggestions ------------------------------------------------------------------------------------
    def import_legacy(self, *, actor: str) -> dict:
        """Phase 5 image candidates become media references (by URL; nothing is downloaded). Idempotent."""
        mapping = {"unknown": "unknown", "awaiting_permission": "pending_review", "rejected": "rejected",
                   "expired": "expired", "licensed": "approved", "public_domain": "approved",
                   "creative_commons": "approved"}
        created = linked = 0
        rows = self.conn.execute(
            "SELECT c.*, x.status AS x_status, x.license AS x_license, x.license_url AS x_license_url, x.evidence AS "
            "x_evidence, x.attribution AS x_attribution, x.valid_until AS x_valid_until, x.rights_holder AS x_holder "
            "FROM image_candidates c LEFT JOIN image_rights x ON x.image_id = c.image_id WHERE NOT EXISTS (SELECT 1 "
            "FROM media_assets a WHERE a.legacy_image_id = c.image_id)").fetchall()
        for c in rows:
            status = mapping.get(c["x_status"] or ("rejected" if c["rights_status"] == "restricted" else "unknown"),
                                 "unknown")
            license_type = {"licensed": "licensed", "public_domain": "public_domain",
                            "creative_commons": "creative_commons"}.get(c["x_status"] or "", "unknown")
            if status == "approved" and (not (c["x_evidence"] or "").strip() or license_type == "unknown"):
                status = "pending_review"  # never import an undocumented approval
            if not str(c["url"] or "").startswith("https://"):
                continue
            media_id, now = str(uuid.uuid4()), iso(self.clock())
            with transaction(self.conn):
                self.conn.execute(
                    "INSERT INTO media_assets(media_id, title, source_name, source_url, original_url, creator, "
                    "license_type, license_name, license_url, rights_evidence, attribution, rights_status, "
                    "rights_expires_at, provenance_json, legacy_image_id, created_by, created_at, updated_at) VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (media_id, _clean(c["notes"] or c["url"].rsplit("/", 1)[-1], 200), c["origin"],
                     c["source_page"] if str(c["source_page"] or "").startswith(("http://", "https://")) else None,
                     c["url"], _clean(c["x_holder"] or "", 200), license_type, c["x_license"] or "",
                     c["x_license_url"], c["x_evidence"] or "", c["x_attribution"] or c["attribution"] or "", status,
                     c["x_valid_until"], json.dumps({"method": "legacy_import", "image_id": c["image_id"],
                                                     "task_id": c["task_id"]}), c["image_id"], actor, now, now))
                self._history(media_id, "imported_legacy", actor, after=status, detail={"image_id": c["image_id"]})
                created += 1
                for target_type, target in (("event", c["event_id"]), ("article", c["content_id"])):
                    if target:
                        self.conn.execute("INSERT OR IGNORE INTO media_links(media_id, target_type, target_id, role, "
                                          "created_by, created_at) VALUES (?, ?, ?, 'gallery', ?, ?)",
                                          (media_id, target_type, target, actor, now))
                        linked += 1
        return {"imported": created, "links": linked}

    def suggest(self, target_type: str, target_id: str, *, proposed_by: str, original_url: str | None = None,
                media_id: str | None = None, source_url: str | None = None, reason: str = "", proposed_alt: str = "",
                confidence: float | None = None) -> int:
        """Entry point for people now and for the image-research agent later. Never approves or links anything."""
        if media_id is None:
            media_id = self.register_reference(original_url or "", actor=proposed_by, source_url=source_url,
                                               provenance={"suggested_for": f"{target_type}:{target_id}"})
        self.get(media_id)
        if confidence is not None and not 0 <= confidence <= 1:
            raise MediaError("confidence must be between 0 and 1")
        with transaction(self.conn):
            cursor = self.conn.execute(
                "INSERT INTO media_suggestions(media_id, target_type, target_id, proposed_by, reason, proposed_alt, "
                "confidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (media_id, target_type, target_id, proposed_by, _clean(reason, 500), _clean(proposed_alt, 300),
                 confidence, iso(self.clock())))
            self._history(media_id, "suggested", proposed_by, detail={"target": f"{target_type}:{target_id}"})
        return cursor.lastrowid

    def decide_suggestion(self, suggestion_id: int, accept: bool, *, actor: str, note: str = "") -> None:
        row = self.conn.execute("SELECT * FROM media_suggestions WHERE suggestion_id = ?", (suggestion_id,)).fetchone()
        if row is None or row["status"] != "proposed":
            raise MediaError("no open suggestion")
        with transaction(self.conn):
            self.conn.execute("UPDATE media_suggestions SET status = ?, decided_by = ?, decided_at = ?, decision_note = ? "
                              "WHERE suggestion_id = ?", ("accepted" if accept else "dismissed", actor,
                                                          iso(self.clock()), note[:500], suggestion_id))
            if accept:
                self.link(row["media_id"], row["target_type"], row["target_id"], actor=actor, role="gallery")
                asset = self.get(row["media_id"])
                if row["proposed_alt"] and not asset["alt_text"]:
                    self.update_metadata(row["media_id"], {"alt_text": row["proposed_alt"]}, actor=actor)
                if asset["rights_status"] == "unknown":
                    self.set_rights(row["media_id"], "pending_review", actor=actor, note="suggestion accepted")
            self._history(row["media_id"], "suggestion_" + ("accepted" if accept else "dismissed"), actor, note=note)


def valid_media_id(value: str) -> bool:
    return bool(_ID.match(value or ""))
