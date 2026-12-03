"""Read model for public rendering: which image may appear for an event or article on a given site, with responsive
sources. Every call re-checks rights (status, documentation, licence, attribution, expiry, site permission)."""
from __future__ import annotations

import sqlite3
from datetime import date

from .registry import usability, valid_media_id
from .store import EXT

SIZES = {"card": "(max-width: 520px) 100vw, (max-width: 900px) 50vw, 400px",
         "hero": "100vw", "thumb": "160px", "wide": "(max-width: 900px) 100vw, 60vw"}


def _variants(conn: sqlite3.Connection, ids: list[str]) -> dict[str, list[sqlite3.Row]]:
    out: dict[str, list[sqlite3.Row]] = {}
    if not ids:
        return out
    marks = ", ".join("?" for _ in ids)
    for r in conn.execute(f"SELECT * FROM media_variants WHERE media_id IN ({marks}) ORDER BY width", ids):
        out.setdefault(r["media_id"], []).append(r)
    return out


def image(row: sqlite3.Row, variants: list[sqlite3.Row], *, caption: str = "") -> dict | None:
    credit = row["attribution"] or row["creator"] or ""
    base = {"media_id": row["media_id"], "alt": row["alt_text"] or "", "attribution": credit, "caption": caption,
            "license": row["license_name"] or row["license_type"]}
    if row["storage_key"]:
        mid = row["media_id"]
        if variants:
            srcset = {fmt: ", ".join(f"/media/{mid}/{v['variant']}.{EXT[fmt]} {v['width']}w"
                                     for v in variants if v["format"] == fmt) for fmt in ("webp", "jpeg")}
            card = next((v for v in variants if v["variant"] == "card" and v["format"] == "jpeg"), variants[-1])
            hero = next((v for v in variants if v["variant"] == "hero" and v["format"] == "jpeg"), card)
            return {**base, "url": f"/media/{mid}/card.{EXT[card['format']]}", "srcset_webp": srcset["webp"],
                    "srcset": srcset["jpeg"], "width": card["width"], "height": card["height"],
                    "hero_url": f"/media/{mid}/hero.{EXT[hero['format']]}", "local": True}
        url = f"/media/{mid}/original.{EXT[row['format']]}"
        return {**base, "url": url, "srcset_webp": "", "srcset": "", "width": row["width"], "height": row["height"],
                "hero_url": url, "local": True}
    if str(row["original_url"] or "").startswith("https://"):
        return {**base, "url": row["original_url"], "srcset_webp": "", "srcset": "", "width": None, "height": None,
                "hero_url": row["original_url"], "local": False}
    return None


def for_targets(conn: sqlite3.Connection, target_type: str, ids: list[str], site_id: str,
                today: date) -> dict[str, list[dict]]:
    """Usable images per target, primary first."""
    out: dict[str, list[dict]] = {}
    if not ids:
        return out
    marks = ", ".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT m.target_id, m.role, m.position, m.caption, a.* FROM media_links m JOIN media_assets a ON "
        f"a.media_id = m.media_id WHERE m.target_type = ? AND m.target_id IN ({marks}) "
        "ORDER BY m.target_id, m.role != 'primary', m.position, m.created_at", (target_type, *ids)).fetchall()
    usable = [r for r in rows if usability(r, today, site_id)[0]]
    variants = _variants(conn, sorted({r["media_id"] for r in usable}))
    for r in usable:
        built = image(r, variants.get(r["media_id"], []), caption=r["caption"])
        if built:
            out.setdefault(r["target_id"], []).append(built)
    return out


def site_image(conn: sqlite3.Connection, media_id: str, site_id: str, today: date) -> dict | None:
    """A site-level image (the social image set in SEO & Metadata): only while it is usable on this site."""
    if not valid_media_id(media_id or ""):
        return None
    row = conn.execute("SELECT * FROM media_assets WHERE media_id = ?", (media_id,)).fetchone()
    if row is None or not usability(row, today, site_id)[0]:
        return None
    return image(row, _variants(conn, [media_id]).get(media_id, []))


def _site_level(conn: sqlite3.Connection, media_id: str, site_id: str) -> bool:
    from ..site_config import ConfigStore
    return ConfigStore(conn).effective(site_id, "seo")["data"].get("social_image") == media_id


def servable(conn: sqlite3.Connection, media_id: str, site_id: str, today: date) -> sqlite3.Row | None:
    """A file is served only if the image is usable on this site and linked to something this site shows (or is
    the site's configured social image)."""
    if not valid_media_id(media_id):
        return None
    row = conn.execute("SELECT * FROM media_assets WHERE media_id = ?", (media_id,)).fetchone()
    if row is None or not row["storage_key"] or not usability(row, today, site_id)[0]:
        return None
    shown = conn.execute(
        "SELECT 1 FROM media_links m WHERE m.media_id = ? AND ((m.target_type = 'event' AND EXISTS (SELECT 1 FROM "
        "event_site_links l WHERE l.event_id = m.target_id AND l.site_id = ? AND l.active = 1)) OR (m.target_type = "
        "'article' AND EXISTS (SELECT 1 FROM content_items i JOIN content_revisions r ON r.content_id = i.content_id "
        "AND r.revision = i.current_revision, json_each(r.event_ids_json) j JOIN event_site_links l ON l.event_id = "
        "j.value AND l.site_id = ? AND l.active = 1 WHERE i.content_id = m.target_id AND i.status = 'approved'))) "
        "LIMIT 1", (media_id, site_id, site_id)).fetchone()
    return row if shown or _site_level(conn, media_id, site_id) else None
