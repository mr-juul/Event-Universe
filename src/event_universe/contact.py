"""Messages from the public contact form.

A message is stored in the local database only (nothing is e-mailed or sent anywhere) and shown in the Control
Center's inbox. Handled messages are deleted automatically after the retention period of the privacy policy; the
section that describes the form is drafted into the privacy policy when the form is switched on, for the owner to
approve."""
from __future__ import annotations

import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from typing import Mapping

from . import audit
from .db import iso, transaction, utc_now

RETENTION_DAYS = 183  # "senest seks måneder efter sagens afslutning"
MAX_PER_SITE_PER_DAY = 200
MAX_PER_ADDRESS_PER_HOUR = 5
LIMITS = {"name": 120, "email": 200, "subject": 200, "message": 5000}
_EMAIL = re.compile(r"^[^@\s<>]{1,64}@[^@\s<>]{1,190}\.[A-Za-z]{2,}$")
SECTION_ID = "kontaktformular"
SECTION = {
    "id": SECTION_ID,
    "heading": "Kontaktformular",
    "text": ("Når du skriver til os via kontaktformularen, behandler vi dit navn, din e-mailadresse og din besked. "
             "Vi bruger oplysningerne til at besvare og håndtere din henvendelse. Retsgrundlaget er vores legitime "
             "interesse i at kunne besvare henvendelser, jf. databeskyttelsesforordningens artikel 6, stk. 1, litra f."
             "\n\nBeskeden gemmes i vores eget redaktionssystem og videregives ikke. Den slettes senest seks måneder "
             "efter, at henvendelsen er afsluttet."),
}


class ContactError(ValueError):
    pass


_recent: dict[str, list[float]] = {}


def _rate_limited(address: str) -> bool:
    now = time.monotonic()
    hits = [t for t in _recent.get(address, []) if now - t < 3600]
    _recent[address] = hits
    if len(hits) >= MAX_PER_ADDRESS_PER_HOUR:
        return True
    hits.append(now)
    if len(_recent) > 5000:  # forget the oldest addresses
        for key in list(_recent)[:1000]:
            _recent.pop(key, None)
    return False


def clean(form: Mapping[str, str]) -> dict[str, str]:
    """Validated fields; raises ContactError with a Danish message for the visitor."""
    out = {}
    for key, limit in LIMITS.items():
        value = (form.get(key) or "").replace("\r\n", "\n").strip()
        if key != "message":
            value = " ".join(value.split())
        if len(value) > limit:
            raise ContactError("En af teksterne er for lang.")
        out[key] = value
    if not out["name"] or not out["message"]:
        raise ContactError("Skriv venligst dit navn og en besked.")
    if not _EMAIL.match(out["email"]):
        raise ContactError("Skriv venligst en gyldig e-mailadresse, så vi kan svare dig.")
    return out


def receive(conn: sqlite3.Connection, site_id: str, form: Mapping[str, str], *, address: str = "",
            now: datetime | None = None) -> str | None:
    """Store one message. Returns its id, or None when it was silently dropped (the hidden field was filled in,
    which only automated senders do). Raises ContactError for invalid input or too many messages."""
    if (form.get("website") or "").strip():
        return None
    fields = clean(form)
    now = now or utc_now()
    if address and _rate_limited(address):
        raise ContactError("Du har sendt flere beskeder på kort tid. Prøv igen senere.")
    since = iso(now - timedelta(days=1))
    count = conn.execute("SELECT COUNT(*) FROM contact_messages WHERE site_id = ? AND received_at >= ?",
                         (site_id, since)).fetchone()[0]
    if count >= MAX_PER_SITE_PER_DAY:
        raise ContactError("Formularen modtager ikke flere beskeder i dag. Skriv i stedet en e-mail.")
    message_id = str(uuid.uuid4())
    with transaction(conn):
        conn.execute("INSERT INTO contact_messages(message_id, site_id, name, email, subject, message, received_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)", (message_id, site_id, fields["name"], fields["email"],
                                                       fields["subject"], fields["message"], iso(now)))
    return message_id


def messages(conn: sqlite3.Connection, *, site_id: str | None = None, status: str | None = None,
             limit: int = 500) -> list[dict]:
    sql = ("SELECT m.*, s.domain FROM contact_messages m JOIN sites s ON s.site_id = m.site_id WHERE 1 = 1"
           + (" AND m.site_id = ?" if site_id else "") + (" AND m.status = ?" if status else "")
           + " ORDER BY m.received_at DESC LIMIT ?")
    params = [p for p in (site_id, status) if p] + [limit]
    return [dict(r) for r in conn.execute(sql, params)]


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM contact_messages GROUP BY status")}


def mark(conn: sqlite3.Connection, message_id: str, *, handled: bool, actor: str,
         now: datetime | None = None) -> None:
    now = now or utc_now()
    with transaction(conn):
        changed = conn.execute(
            "UPDATE contact_messages SET status = ?, handled_at = ?, handled_by = ? WHERE message_id = ?",
            ("handled" if handled else "new", iso(now) if handled else None, actor if handled else None,
             message_id)).rowcount
        if not changed:
            raise ContactError("unknown message")
        audit.record(conn, actor, "contact.handled" if handled else "contact.reopened", "contact_message",
                     message_id, {}, now)


def delete(conn: sqlite3.Connection, message_id: str, *, actor: str, now: datetime | None = None) -> None:
    with transaction(conn):
        if not conn.execute("DELETE FROM contact_messages WHERE message_id = ?", (message_id,)).rowcount:
            raise ContactError("unknown message")
        audit.record(conn, actor, "contact.deleted", "contact_message", message_id, {}, now or utc_now())


def purge(conn: sqlite3.Connection, *, now: datetime | None = None, days: int = RETENTION_DAYS) -> int:
    """Delete handled messages older than the retention period (run by the scheduler)."""
    now = now or utc_now()
    with transaction(conn):
        removed = conn.execute("DELETE FROM contact_messages WHERE status = 'handled' AND handled_at < ?",
                               (iso(now - timedelta(days=days)),)).rowcount
        if removed:
            audit.record(conn, "scheduler", "contact.retention", "contact_message", "*", {"deleted": removed}, now)
    return removed
