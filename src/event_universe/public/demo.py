"""Separate demo database for local website previews (Phase 8.1).

A consistent copy of the real database (so EventCPH keeps its real configuration and events) plus two clearly
marked demo sites, EventVejle and EventAarhus, with their own brand profiles and fictitious fixture events from the
source ``demo_fixture``. The real database is never written: the builder refuses to use it as the output."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from ..db import connect, iso, migrate, utc_now
from ..events import EventStore, SourceEvent
from ..site_config import ConfigStore
from ..sites import SiteRegistry
from ..timezones import localize

DEMO_SOURCE = "demo_fixture"

SITES = {
    "eventvejle.dk": {
        "name": "EventVejle", "city": "Vejle", "lat": 55.7093, "lon": 9.5357, "radius": 40,
        "brand": {"name": "EventVejle", "logo_text": "EventVejle", "logo_url": "",
                  "colors": {"primary": "#0b6e4f", "secondary": "#ffc145", "background": "#fbfaf6",
                             "surface": "#eef3ee", "text": "#10231b", "muted": "#4b5e55", "border": "#cfdcd3"},
                  "typography": {"body": "humanist", "heading": "serif", "scale": 1.0},
                  "image_style": "natural", "variant": "editorial"},
        "settings": {"tagline": "Demo-site med fiktive testdata: koncerter, kultur og sport i Vejle og Trekantområdet."},
        "features": {"weekend_guides": True},
    },
    "eventaarhus.dk": {
        "name": "EventAarhus", "city": "Aarhus", "lat": 56.1629, "lon": 10.2039, "radius": 40,
        "brand": {"name": "EventAarhus", "logo_text": "EventAarhus", "logo_url": "",
                  "colors": {"primary": "#c8102e", "secondary": "#1d1d1b", "background": "#ffffff",
                             "surface": "#f5f2ef", "text": "#1d1d1b", "muted": "#5a5652", "border": "#e2dcd6"},
                  "typography": {"body": "geometric", "heading": "geometric", "scale": 1.05},
                  "image_style": "natural", "variant": "default"},
        "settings": {"tagline": "Demo-site med fiktive testdata: det sker i Aarhus og Østjylland."},
        "features": {"weekend_guides": True},
    },
}

# (site, day offset, time or None, title, category, venue, lat, lon, description)
FIXTURES = [
    ("vejle", 0, "20:00", "Jazzaften på havnen", "Koncert", "Vejle Musikteater", 55.7066, 9.5378,
     "Fiktivt demo-event: en aften med nordisk jazz."),
    ("vejle", 1, "19:30", "Kammerorkester spiller Grieg", "Koncert", "Vejle Musikteater", 55.7066, 9.5378,
     "Fiktivt demo-event til visuel test af eventsider."),
    ("vejle", 2, None, "Julemarked i Spinderihallerne", "Julemarked", "Spinderihallerne", 55.7076, 9.5287,
     "Fiktivt demo-event. Tidspunktet er ikke bekræftet og vises derfor ikke."),
    ("vejle", 4, "15:00", "Vejle Boldklub – hjemmekamp", "sport", "Vejle Stadion", 55.7008, 9.5414,
     "Fiktivt demo-event."),
    ("vejle", 6, "20:00", "Stand-up i Bygningen", "Teater", "Spinderihallerne", 55.7076, 9.5287,
     "Fiktivt demo-event."),
    ("vejle", 9, "19:00", "Foredrag: Fjordens historie", "Foredrag", "Vejle Bibliotek", 55.7098, 9.5361,
     "Fiktivt demo-event."),
    ("vejle", 13, "20:00", "Rock i Godset", "Koncert", "Godset, Kolding", 55.4904, 9.4722,
     "Fiktivt demo-event 24 km fra Vejle centrum."),
    ("vejle", 20, None, "Familieteater: Snedronningen", "Familieforestilling", "Fredericia Teater", 55.5657, 9.7526,
     "Fiktivt demo-event."),
    ("aarhus", 0, "21:00", "Elektronisk nat på Train", "Elektronisk", "Train", 56.1505, 10.2119,
     "Fiktivt demo-event."),
    ("aarhus", 1, "19:30", "Symfonikoncert i Musikhuset", "Koncert", "Musikhuset Aarhus", 56.1531, 10.1995,
     "Fiktivt demo-event til visuel test."),
    ("aarhus", 2, "16:00", "AGF – hjemmekamp", "sport", "Ceres Park", 56.1336, 10.1940, "Fiktivt demo-event."),
    ("aarhus", 3, None, "Udstilling: Lys og rum", "Udstilling", "ARoS", 56.1538, 10.1997,
     "Fiktivt demo-event. Tidspunkt ikke bekræftet."),
    ("aarhus", 5, "20:00", "Teater: En folkefjende", "Teater", "Aarhus Teater", 56.1573, 10.2099,
     "Fiktivt demo-event."),
    ("aarhus", 8, "20:30", "Singer/songwriter på Voxhall", "Singer/songwriter", "Voxhall", 56.1596, 10.1927,
     "Fiktivt demo-event."),
    ("aarhus", 12, "19:00", "Rock i Skanderborg", "Rock", "Skanderborghus", 56.0396, 9.9281,
     "Fiktivt demo-event 22 km fra Aarhus centrum."),
    ("aarhus", 18, "20:00", "Hiphop-aften", "Hiphop", "Train", 56.1505, 10.2119, "Fiktivt demo-event."),
]


class DemoError(ValueError):
    pass


def build(real_database: Path, output: Path, *, replace: bool = False,
          clock: Callable[[], datetime] = utc_now) -> dict:
    real, target = Path(real_database).resolve(), Path(output).resolve()
    if real == target:
        raise DemoError("the demo database must be a different file from the real database")
    if target.exists() and not replace:
        raise DemoError(f"{target} exists; pass --replace to rebuild it")
    for suffix in ("", "-wal", "-shm"):
        Path(str(target) + suffix).unlink(missing_ok=True)
    src = sqlite3.connect(f"file:{real.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    conn = connect(target)
    try:
        migrate(conn)
        now = clock()
        today = now.astimezone().date()
        registry = SiteRegistry(conn)
        store = EventStore(conn)
        config = ConfigStore(conn, clock=clock)
        store.register_source(DEMO_SOURCE, "DEMO FIXTURE – fiktive testdata", "manual", trust_rank=10, now=now)
        site_ids = {}
        for domain, spec in SITES.items():
            if conn.execute("SELECT 1 FROM sites WHERE domain = ?", (domain,)).fetchone():
                raise DemoError(f"{domain} already exists in the copied database")
            site = registry.add(domain, spec["lat"], spec["lon"], spec["radius"], actor="demo", now=now,
                                name=spec["name"], city=spec["city"])
            site_ids[spec["city"].lower()] = site.site_id
            for kind in ("brand", "settings", "features"):
                config.activate(config.draft(f"site:{site.site_id}", kind, spec[kind], actor="demo",
                                             note="demo profile"), actor="demo")
        created = 0
        for i, (key, offset, at, title, category, venue, lat, lon, text) in enumerate(FIXTURES):
            day = today + timedelta(days=offset)
            start = (localize(datetime.fromisoformat(f"{day.isoformat()}T{at}"), "Europe/Copenhagen").isoformat()
                     if at else day.isoformat())
            store.ingest(SourceEvent(source_id=DEMO_SOURCE, external_id=f"demo-{i}", title=f"[Demo] {title}",
                                     start_datetime=start, category=category, venue_name=venue, city=key.title(),
                                     latitude=lat, longitude=lon, description=text), actor="demo", now=now)
            created += 1
        article_id = _demo_article(conn, site_ids["vejle"], today, now)
        media = _demo_media(conn, target.parent / f"{target.stem}_media", article_id, now)
        return {"output": str(target), "sites": list(SITES), "fixture_events": created, "media": media,
                "events_total": conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]}
    finally:
        conn.close()


# Generated demo graphics: (key, title, alt, colour A, colour B, fixture titles, role)
DEMO_IMAGES = [
    ("harbour", "Blå havneaften", "Abstrakt grafik i blå toner med lyse cirkler som lys over vand", (11, 60, 110),
     (40, 160, 190), ["Jazzaften på havnen"]),
    ("hall", "Koncertsal i guld", "Abstrakt grafik i varme guld- og bordeauxtoner, der minder om en koncertsal",
     (120, 20, 40), (240, 180, 70), ["Kammerorkester spiller Grieg", "Symfonikoncert i Musikhuset"]),
    ("market", "Vintermarked", "Abstrakt grafik i rødt og grønt med små lyspunkter", (140, 20, 30), (20, 100, 70),
     ["Julemarked i Spinderihallerne"]),
    ("rock", "Scenelys", "Abstrakt grafik med kraftige lyskegler i violet og orange", (60, 10, 90), (250, 120, 40),
     ["Rock i Godset", "Rock i Skanderborg"]),
    ("night", "Natklub", "Abstrakt grafik i neonpink og mørkeblå", (20, 10, 50), (230, 40, 140),
     ["Elektronisk nat på Train", "Hiphop-aften"]),
    ("gallery", "Lys og rum", "Abstrakt grafik med regnbuefarvede flader", (240, 230, 220), (90, 140, 230),
     ["Udstilling: Lys og rum"]),
    ("stage", "Teaterscene", "Abstrakt grafik med rødt tæppe og spotlys", (90, 10, 20), (230, 200, 160),
     ["Teater: En folkefjende"]),
    ("fjord", "Fjord i morgenlys", "Abstrakt grafik i grønne og gyldne toner som en fjord", (11, 110, 79),
     (255, 193, 69), []),
]


def _demo_art(key: str, a: tuple, b: tuple, width: int = 1600, height: int = 1000) -> bytes:
    """Deterministic abstract graphics (own work, generated here). Pillow if available, otherwise a stdlib PNG."""
    import random
    rnd = random.Random(key)
    try:
        from PIL import Image, ImageDraw, ImageFilter
    except ImportError:
        return _png_gradient(a, b, 800, 500)
    import io
    img = Image.new("RGB", (width, height))
    px = ImageDraw.Draw(img)
    for y in range(height):
        t = y / (height - 1)
        px.line([(0, y), (width, y)], fill=tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)))
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for _ in range(14):
        r = rnd.randint(60, 420)
        x, y = rnd.randint(-100, width + 100), rnd.randint(-100, height + 100)
        tone = rnd.choice([(255, 255, 255), b, a, (255, 230, 180)])
        draw.ellipse([x - r, y - r, x + r, y + r], fill=(*tone, rnd.randint(30, 90)))
    for _ in range(5):
        x = rnd.randint(0, width)
        draw.polygon([(x, 0), (x + rnd.randint(80, 260), 0), (x + rnd.randint(-500, 500), height)],
                     fill=(255, 255, 255, rnd.randint(15, 40)))
    layer = layer.filter(ImageFilter.GaussianBlur(18))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def _png_gradient(a: tuple, b: tuple, width: int, height: int) -> bytes:
    import struct
    import zlib
    rows = b"".join(b"\x00" + bytes(int(a[i] + (b[i] - a[i]) * y / (height - 1)) for i in range(3)) * width
                     for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def _demo_media(conn: sqlite3.Connection, media_dir: Path, article_id: str, now: datetime) -> dict:
    """Demo database only: generated graphics with documented own-work rights, one image shared by two sites, one
    expired image, one image with unknown rights (never shown) and an article with a cover and a gallery."""
    from ..media.registry import MediaRegistry
    from ..media.store import LocalMediaStore
    store = LocalMediaStore(media_dir)
    evidence = ("Generated programmatically by the Event Universe demo builder (event_universe/public/demo.py); "
                "own work, no third-party material.")
    past = now - timedelta(days=40)
    registry = MediaRegistry(conn, store, clock=lambda: now)
    old_registry = MediaRegistry(conn, store, clock=lambda: past)

    def event_id(title: str) -> str | None:
        row = conn.execute("SELECT event_id FROM events WHERE primary_source_id = ? AND canonical_title = ?",
                           (DEMO_SOURCE, f"[Demo] {title}")).fetchone()
        return row[0] if row else None

    def add(key, title, alt, a, b) -> str:
        media_id, _ = registry.register_file(_demo_art(key, a, b), actor="demo", title=f"[Demo] {title}",
                                             filename=f"demo-{key}.jpg", source_name="Event Universe demo",
                                             creator="Event Universe", alt_text=alt,
                                             provenance={"generated": True, "demo": True})
        return media_id

    approved = 0
    ids = {}
    for key, title, alt, a, b, events in DEMO_IMAGES:
        media_id = add(key, title, alt, a, b)
        ids[key] = media_id
        registry.set_rights(media_id, "approved", actor="demo", license_type="own_work",
                            license_name="Egen genereret demo-grafik", evidence=evidence,
                            attribution="Grafik: Event Universe (demo)", note="demo fixture")
        approved += 1
        for title_ in events:
            target = event_id(title_)
            if target:
                registry.link(media_id, "event", target, actor="demo")
    # expired: approved 40 days ago with rights that ended yesterday
    expired = add("expired", "Udløbet billede", "Abstrakt grafik i grå toner", (70, 70, 80), (200, 200, 210))
    old_registry.set_rights(expired, "approved", actor="demo", license_type="licensed",
                            license_name="Tidsbegrænset demo-aftale", evidence=evidence + " Time-limited demo licence.",
                            attribution="Grafik: Event Universe (demo)",
                            expires_at=(now.astimezone().date() - timedelta(days=1)).isoformat(), note="demo fixture")
    if event_id("Stand-up i Bygningen"):
        registry.link(expired, "event", event_id("Stand-up i Bygningen"), actor="demo")
    # unknown rights: attached but never shown
    unknown = add("unknown", "Ukendte rettigheder", "Abstrakt grafik i gult", (200, 160, 20), (250, 240, 200))
    if event_id("Familieteater: Snedronningen"):
        registry.link(unknown, "event", event_id("Familieteater: Snedronningen"), actor="demo")
    pending = add("pending", "Afventer gennemgang", "Abstrakt grafik i turkis", (10, 90, 100), (120, 220, 210))
    registry.set_rights(pending, "pending_review", actor="demo", note="demo fixture awaiting review")
    # the article: cover plus a two-image gallery
    registry.link(ids["fjord"], "article", article_id, actor="demo", role="primary",
                  caption="Vejle Fjord – demo-grafik")
    registry.link(ids["harbour"], "article", article_id, actor="demo", role="gallery", position=1,
                  caption="Fredag: jazz på havnen")
    registry.link(ids["market"], "article", article_id, actor="demo", role="gallery", position=2,
                  caption="Søndag: julemarked")
    return {"approved": approved, "expired": 1, "unknown": 1, "pending_review": 1, "folder": str(media_dir)}


def _demo_article(conn: sqlite3.Connection, site_id: str, today: date, now: datetime) -> str:
    """One approved demo guide so the article layout can be shown on a demo site (demo database only)."""
    events = [r[0] for r in conn.execute(
        "SELECT e.event_id FROM events e JOIN event_site_links l ON l.event_id = e.event_id AND l.site_id = ? AND "
        "l.active = 1 WHERE e.primary_source_id = ? ORDER BY e.start_datetime LIMIT 3", (site_id, DEMO_SOURCE))]
    content_id = str(uuid.uuid4())
    sections = [{"heading": "Fredag", "text": "Demo-tekst: start weekenden med jazz på havnen."},
                {"quote": "Demo-citat: Weekenden i Vejle samler musik, marked og fjord på få kilometer.",
                 "cite": "Demo-redaktionen"},
                {"heading": "Lørdag", "text": "Demo-tekst: kammermusik i Musikteatret om aftenen."},
                {"heading": "Søndag", "text": "Demo-tekst: julemarked i Spinderihallerne."}]
    body = "\n\n".join(f"## {s['heading']}\n{s['text']}" for s in sections if "heading" in s)
    stamp = iso(now)
    conn.execute("INSERT INTO content_items(content_id, content_type, status, current_revision, language, created_at, "
                 "updated_at, approved_at, approved_by) VALUES (?, 'weekend_guide', 'approved', 1, 'da', ?, ?, ?, "
                 "'demo')", (content_id, stamp, stamp, stamp))
    conn.execute("INSERT INTO content_revisions(content_id, revision, task_id, headline, introduction, body, "
                 "sections_json, event_ids_json, venue_ids_json, research_refs_json, source_refs_json, claims_json, "
                 "image_refs_json, seo_json, geo_json, generation, author_agent, change_note, created_at) VALUES "
                 "(?, 1, ?, ?, ?, ?, ?, ?, '[]', '[]', '[]', '[]', '[]', ?, '{}', 'deterministic', 'demo', "
                 "'demo fixture', ?)",
                 (content_id, f"demo-task-{content_id}", "[Demo] Weekendguide til Vejle",
                  "Demo-artikel med fiktivt indhold, der viser det fælles artikellayout.", body, json.dumps(sections),
                  json.dumps(events), json.dumps({"slug": "demo-weekendguide-vejle",
                                                  "meta_description": "Demo-artikel med fiktivt indhold."}), stamp))
    return content_id
