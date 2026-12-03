"""Image rights: the human rights decision per image candidate, its validation and an append-only history.
Nothing is downloaded; an image is usable only when a person has documented rights that allow commercial
editorial use without modification restrictions, and the permission has not expired."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime
from typing import Any

from . import audit
from .db import iso, transaction, utc_now

STATUSES = ("unknown", "awaiting_permission", "licensed", "public_domain", "creative_commons", "rejected", "expired")
USABLE = ("licensed", "public_domain", "creative_commons")
LABELS = {"unknown": "Unknown", "awaiting_permission": "Awaiting permission", "licensed": "Licensed",
          "public_domain": "Public domain", "creative_commons": "Creative Commons", "rejected": "Rejected",
          "expired": "Expired"}
FIELDS = ("status", "license", "license_url", "attribution", "rights_holder", "evidence", "permission_reference",
          "contact", "valid_until", "checked_at", "note")

# SQL for the effective status and usability, shared by every read model (`x` = image_rights, `c` = candidates).
EFFECTIVE_SQL = ("CASE WHEN x.status IN ('licensed', 'public_domain', 'creative_commons') AND x.valid_until IS NOT "
                 "NULL AND x.valid_until < :today THEN 'expired' ELSE COALESCE(x.status, CASE WHEN c.rights_status = "
                 "'restricted' THEN 'rejected' ELSE c.rights_status END) END")
USABLE_SQL = ("CASE WHEN x.status IN ('licensed', 'public_domain', 'creative_commons') AND COALESCE(x.evidence, '') "
              "!= '' AND (x.valid_until IS NULL OR x.valid_until >= :today) THEN 1 ELSE 0 END")


class RightsError(ValueError):
    pass


def _cc_problem(license_: str, license_url: str) -> str | None:
    text = f"{license_} {license_url}".lower().replace("-", " ").replace("_", " ")
    if "cc" not in text and "creative" not in text and "publicdomain/zero" not in text:
        return "name the Creative Commons licence (for example CC BY 4.0)"
    if re.search(r"\bnc\b|noncommercial|non commercial", text):
        return "NC/ND licences do not allow use on a commercial site; record as rejected instead"
    if re.search(r"\bnd\b|noderiv|no derivatives", text):
        return ("NC/ND licences do not allow use on a commercial site or cropping and resizing; record as rejected "
                "instead")
    if not license_url.startswith("https://creativecommons.org/"):
        return "add the licence URL (https://creativecommons.org/...) so its conditions can be checked"
    return None


def validate(data: dict[str, str]) -> dict[str, Any]:
    clean = {k: (data.get(k) or "").strip() for k in FIELDS}
    for key, limit in (("license", 200), ("license_url", 500), ("attribution", 300), ("rights_holder", 200),
                       ("evidence", 1000), ("permission_reference", 300), ("contact", 200), ("note", 1000)):
        clean[key] = clean[key][:limit]
    status = clean["status"]
    if status not in STATUSES:
        raise RightsError("unknown rights status")
    for key in ("valid_until", "checked_at"):
        if clean[key]:
            try:
                date.fromisoformat(clean[key])
            except ValueError:
                raise RightsError(f"{key.replace('_', ' ')} must be a date (YYYY-MM-DD)") from None
    if clean["license_url"] and not clean["license_url"].startswith("https://"):
        raise RightsError("the licence URL must be an https:// address")
    if status in USABLE and not clean["evidence"]:
        raise RightsError("usable rights need documented evidence (permission e-mail, licence URL, ...)")
    if status in ("licensed", "creative_commons") and not clean["license"]:
        raise RightsError("name the licence")
    if status == "creative_commons":
        problem = _cc_problem(clean["license"], clean["license_url"])
        if problem:
            raise RightsError(problem)
    if status in ("licensed", "creative_commons") and not clean["attribution"]:
        cc_zero = status == "creative_commons" and "publicdomain/zero" in clean["license_url"]
        if not cc_zero:
            raise RightsError("record the required attribution")
    if status == "expired" and not clean["note"]:
        clean["note"] = "permission expired"
    return clean


def effective_status(stored: str | None, valid_until: str | None, today: date) -> str:
    if stored in USABLE and valid_until and valid_until < today.isoformat():
        return "expired"
    return stored or "unknown"


class MediaRights:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def record(self, image_id: str, data: dict[str, str], *, actor: str, now: datetime | None = None) -> str:
        if not self.conn.execute("SELECT 1 FROM image_candidates WHERE image_id = ?", (image_id,)).fetchone():
            raise RightsError("unknown image")
        clean = validate(data)
        now_dt = now or utc_now()
        checked = clean["checked_at"] or now_dt.astimezone().date().isoformat()
        values = (clean["status"], clean["license"] or None, clean["attribution"] or None, clean["evidence"] or None,
                  clean["contact"] or None, clean["valid_until"] or None, clean["note"], actor, iso(now_dt),
                  clean["rights_holder"] or None, clean["license_url"] or None, clean["permission_reference"] or None,
                  checked)
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO image_rights(image_id, status, license, attribution, evidence, permission_contact, "
                "valid_until, note, decided_by, decided_at, rights_holder, license_url, permission_reference, "
                "checked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(image_id) DO UPDATE SET "
                "status = excluded.status, license = excluded.license, attribution = excluded.attribution, "
                "evidence = excluded.evidence, permission_contact = excluded.permission_contact, valid_until = "
                "excluded.valid_until, note = excluded.note, decided_by = excluded.decided_by, decided_at = "
                "excluded.decided_at, rights_holder = excluded.rights_holder, license_url = excluded.license_url, "
                "permission_reference = excluded.permission_reference, checked_at = excluded.checked_at",
                (image_id, *values))
            snapshot = {**clean, "checked_at": checked}
            self.conn.execute("INSERT INTO image_rights_history(image_id, status, snapshot_json, decided_by, decided_at) "
                              "VALUES (?, ?, ?, ?, ?)", (image_id, clean["status"], json.dumps(snapshot, ensure_ascii=False),
                                                         actor, iso(now_dt)))
            audit.record(self.conn, actor, "image.rights", "image", image_id,
                         {"status": clean["status"], "license": clean["license"], "evidence": bool(clean["evidence"])},
                         now_dt)
        return clean["status"]

    def history(self, image_id: str) -> list[dict]:
        rows = [dict(r) for r in self.conn.execute("SELECT * FROM image_rights_history WHERE image_id = ? ORDER BY "
                                                   "history_id DESC", (image_id,))]
        for r in rows:
            r["snapshot"] = json.loads(r.pop("snapshot_json"))
        return rows

    def readiness(self, today: date) -> dict[str, int]:
        """usable / pending (awaiting permission) / expired / unusable (unknown or rejected) over all candidates."""
        counts = {"usable": 0, "pending": 0, "expired": 0, "unusable": 0, "total": 0}
        for r in self.conn.execute(f"SELECT {EFFECTIVE_SQL} AS status, {USABLE_SQL} AS usable FROM image_candidates c "
                                   "LEFT JOIN image_rights x ON x.image_id = c.image_id", {"today": today.isoformat()}):
            counts["total"] += 1
            if r["usable"]:
                counts["usable"] += 1
            elif r["status"] == "awaiting_permission":
                counts["pending"] += 1
            elif r["status"] == "expired":
                counts["expired"] += 1
            else:
                counts["unusable"] += 1
        return counts

    def for_content(self, content_id: str, today: date) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            f"SELECT c.image_id, c.url, c.suitability, {EFFECTIVE_SQL} AS rights, {USABLE_SQL} AS usable FROM "
            "image_candidates c LEFT JOIN image_rights x ON x.image_id = c.image_id WHERE c.content_id = :content",
            {"today": today.isoformat(), "content": content_id})]
