"""Facebook pages and Instagram business accounts for the sites.

Setup (Control Center → Indstillinger → Sociale medier): the owner pastes a Meta app's id and secret and a user
access token once. The token is exchanged for a long-lived one, and the pages the owner manages (with their linked
Instagram business accounts) are listed so each site can be given its page and/or Instagram account. Page tokens
derived from a long-lived user token do not expire. Everything is kept in a local file next to the Cloudflare
settings, never in the database, never logged and never shown again.

The Social Media agent writes the posts (new approved articles first, then the coming days' events with a usable
image); the scheduler sends queued posts only for channels whose live switch the owner has turned on, within each
channel's daily limit. Until then the posts are visible in the Control Center as "what would be posted".
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import audit
from .db import iso, transaction, utc_now

GRAPH = "https://graph.facebook.com/v19.0"
NETWORKS = ("facebook", "instagram")
PERMISSIONS = ("pages_show_list", "pages_read_engagement", "pages_manage_posts", "business_management",
               "instagram_basic", "instagram_content_publish")
MAX_SEND_PER_RUN = 10
WEEKDAYS = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
MONTHS = ("januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september", "oktober",
          "november", "december")
Transport = Callable[[str, str, dict], dict]


class SocialError(ValueError):
    pass


# -- local settings file ------------------------------------------------------------------------------------------

def settings_file(backup_dir: Path | None = None) -> Path:
    return backup_dir / ".meta.json" if backup_dir else Path.home() / ".event-universe" / ".meta.json"


def load(backup_dir: Path | None = None) -> dict[str, Any]:
    path = settings_file(backup_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        data = {}
    return {"app_id": data.get("app_id", ""), "app_secret": data.get("app_secret", ""),
            "user_token": data.get("user_token", ""), "pages": data.get("pages", {}),
            "connected_at": data.get("connected_at", ""), "user_name": data.get("user_name", "")}


def save(backup_dir: Path | None, data: dict[str, Any]) -> Path:
    path = settings_file(backup_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def forget(backup_dir: Path | None = None) -> bool:
    path = settings_file(backup_dir)
    if path.exists():
        path.unlink()
        return True
    return False


def _http(method: str, url: str, params: dict) -> dict:
    data = urlencode(params).encode("utf-8") if method == "POST" else None
    target = url if method == "POST" else f"{url}?{urlencode(params)}"
    try:
        with urlopen(Request(target, data=data, method=method), timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            message = json.loads(exc.read().decode("utf-8")).get("error", {}).get("message", "")
        except ValueError:
            message = ""
        raise SocialError(f"Meta svarede {exc.code}: {message or 'ukendt fejl'}") from None
    except (URLError, OSError, ValueError):
        raise SocialError("Meta kunne ikke nås. Prøv igen om lidt.") from None


class Meta:
    def __init__(self, transport: Transport | None = None):
        self.transport = transport or _http

    def call(self, method: str, path: str, params: dict) -> dict:
        return self.transport(method, f"{GRAPH}/{path.lstrip('/')}", params)

    def connect(self, app_id: str, app_secret: str, short_token: str) -> dict[str, Any]:
        """Long-lived user token + the pages (with page tokens and linked Instagram accounts) it can manage."""
        if not (app_id.strip().isdigit() and app_secret.strip() and short_token.strip()):
            raise SocialError("Udfyld App ID (kun tal), App Secret og adgangsnøglen.")
        long = self.call("GET", "oauth/access_token", {
            "grant_type": "fb_exchange_token", "client_id": app_id.strip(), "client_secret": app_secret.strip(),
            "fb_exchange_token": short_token.strip()})
        token = long.get("access_token")
        if not token:
            raise SocialError("Meta gav ingen langtidsnøgle tilbage.")
        me = self.call("GET", "me", {"fields": "name", "access_token": token})
        pages = self.pages(token)
        if not pages:
            raise SocialError("Nøglen giver ikke adgang til nogen Facebook-sider. Vælg dine sider, når Meta spørger, "
                              "og giv tilladelsen pages_show_list.")
        return {"app_id": app_id.strip(), "app_secret": app_secret.strip(), "user_token": token, "pages": pages,
                "user_name": me.get("name", ""), "connected_at": iso(utc_now())}

    def pages(self, user_token: str) -> dict[str, dict]:
        result = self.call("GET", "me/accounts", {
            "fields": "id,name,access_token,instagram_business_account{id,username}", "limit": 100,
            "access_token": user_token})
        pages = {}
        for p in result.get("data", []):
            ig = p.get("instagram_business_account") or {}
            pages[p["id"]] = {"name": p.get("name", p["id"]), "token": p.get("access_token", ""),
                              "instagram": {"id": ig["id"], "username": ig.get("username", "")} if ig.get("id") else None}
        return pages

    def post_facebook(self, page_id: str, page_token: str, message: str, link: str) -> str:
        params = {"message": message, "access_token": page_token}
        if link:
            params["link"] = link
        return str(self.call("POST", f"{page_id}/feed", params).get("id", ""))

    def post_instagram(self, ig_id: str, page_token: str, caption: str, image_url: str) -> str:
        if not image_url.startswith("https://"):
            raise SocialError("Instagram kræver et offentligt billede (https)")
        creation = self.call("POST", f"{ig_id}/media", {"image_url": image_url, "caption": caption,
                                                        "access_token": page_token}).get("id")
        if not creation:
            raise SocialError("Instagram oprettede ikke opslaget")
        return str(self.call("POST", f"{ig_id}/media_publish", {"creation_id": creation,
                                                                "access_token": page_token}).get("id", ""))


def accounts(backup_dir: Path | None) -> list[dict]:
    """Every Facebook page and Instagram account the saved connection can post to."""
    out = []
    for page_id, page in load(backup_dir)["pages"].items():
        out.append({"network": "facebook", "account_id": page_id, "name": page["name"]})
        if page.get("instagram"):
            out.append({"network": "instagram", "account_id": page["instagram"]["id"],
                        "name": "@" + (page["instagram"].get("username") or page["instagram"]["id"])})
    return out


def _page_token(backup_dir: Path | None, network: str, account_id: str) -> str:
    for page_id, page in load(backup_dir)["pages"].items():
        if network == "facebook" and page_id == account_id:
            return page["token"]
        if network == "instagram" and (page.get("instagram") or {}).get("id") == account_id:
            return page["token"]
    raise SocialError("kontoen findes ikke længere i forbindelsen til Meta; forbind igen")


# -- channels ------------------------------------------------------------------------------------------------------

def channels(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT c.*, s.domain, s.name AS site_name FROM social_channels c JOIN sites s ON s.site_id = c.site_id "
        "ORDER BY s.domain, c.network")]


def set_channel(conn: sqlite3.Connection, site_id: str, network: str, account_id: str, account_name: str, *,
                actor: str, now: datetime | None = None) -> None:
    if network not in NETWORKS:
        raise SocialError("ukendt netværk")
    now_s = iso(now or utc_now())
    with transaction(conn):
        if not account_id:
            conn.execute("DELETE FROM social_channels WHERE site_id = ? AND network = ?", (site_id, network))
        else:
            conn.execute(
                "INSERT INTO social_channels(site_id, network, account_id, account_name, updated_at) VALUES "
                "(?, ?, ?, ?, ?) ON CONFLICT(site_id, network) DO UPDATE SET account_id = excluded.account_id, "
                "account_name = excluded.account_name, live = CASE WHEN social_channels.account_id = "
                "excluded.account_id THEN social_channels.live ELSE 0 END, updated_at = excluded.updated_at",
                (site_id, network, account_id, account_name[:200], now_s))
        audit.record(conn, actor, "social.channel", "site", site_id,
                     {"network": network, "account": account_id or None}, now)


def set_live(conn: sqlite3.Connection, site_id: str, network: str, live: bool, *, actor: str,
             max_per_day: int | None = None, times: str | None = None, now: datetime | None = None) -> None:
    now_s = iso(now or utc_now())
    clean = None
    if times is not None:
        parsed = parse_times(times)
        if not parsed:
            raise SocialError("skriv mindst ét tidspunkt, fx 10, 16, 19")
        clean, max_per_day = ",".join(parsed), len(parsed)
    with transaction(conn):
        changed = conn.execute(
            "UPDATE social_channels SET live = ?, max_posts_per_day = COALESCE(?, max_posts_per_day), post_times = "
            "COALESCE(?, post_times), updated_at = ? WHERE site_id = ? AND network = ?",
            (int(live), max_per_day, clean, now_s, site_id, network)).rowcount
        if not changed:
            raise SocialError("vælg en side eller konto først")
        audit.record(conn, actor, "social.live" if live else "social.paused", "site", site_id,
                     {"network": network, "times": clean, "max_per_day": max_per_day}, now)


# -- composing (Social Media agent) -------------------------------------------------------------------------------

EMOJI = {"musik": "🎶", "koncert": "🎸", "rock": "🎸", "jazz": "🎷", "teater": "🎭", "comedy": "😂", "standup": "😂",
         "sport": "⚽", "børn": "🧸", "familie": "🧸", "udstilling": "🖼️", "kunst": "🎨", "film": "🎬", "mad": "🍽️",
         "festival": "🎪", "foredrag": "🎤", "dans": "💃", "litteratur": "📚", "marked": "🛍️", "jul": "🎄"}
OPENERS = (
    "{emoji} {rel_cap} går det løs: {title}{place}!",
    "{emoji} Sæt kryds i kalenderen: {title}{place} {rel}.",
    "{emoji} Mangler du planer {rel}? Her er et bud: {title}{place}.",
    "{emoji} {title}{place} {rel} – er du med?",
    "{emoji} Det sker {rel}: {title}{place}.",
)
SHORT_DAYS = ("man.", "tir.", "ons.", "tor.", "fre.", "lør.", "søn.")


def _when(event: dict) -> str:
    day = date.fromisoformat(event["start_date"])
    text = f"{WEEKDAYS[day.weekday()]} d. {day.day}. {MONTHS[day.month - 1]}"
    return text + (f" kl. {event['time'].replace(':', '.')}" if event.get("time") else "")


def _relative(day: date, today: date) -> str:
    delta = (day - today).days
    if delta == 0:
        return "i aften"
    if delta == 1:
        return "i morgen"
    if 1 < delta < 7:
        return f"på {WEEKDAYS[day.weekday()]}"
    return f"d. {day.day}. {MONTHS[day.month - 1]}"


def _short(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",.;:–-")
    return cut + "…"


def _teaser(text: str, limit: int = 170) -> str:
    """The description's first sentence (or two short ones): the part that makes people curious."""
    text = " ".join((text or "").split())
    sentences = re.split(r"(?<=[.!?])\s+", text)
    out = ""
    for s in sentences:
        if len(out) + len(s) > limit:
            break
        out = f"{out} {s}".strip()
    return out or _short(text, limit)


def _tag(text: str) -> str:
    return "#" + re.sub(r"[^0-9a-zæøåA-ZÆØÅ]", "", (text or "").title().replace(" ", ""))


def _hashtags(site: Mapping, category: str = "") -> str:
    city = (site["city"] if "city" in site.keys() and site["city"] else "") or ""
    tags = [t for t in (_tag(city) if city else "", _tag(category.lower()) if category else "",
                        _tag(site["domain"].split(".")[0])) if len(t) > 2]
    return " ".join(dict.fromkeys(tags))


def _absolute(domain: str, url: str | None) -> str:
    if not url:
        return ""
    return url if url.startswith("https://") else f"https://{domain}{url}" if url.startswith("/") else ""


def event_post(e: dict, site: Mapping, today: date) -> str:
    """A post that makes people stop scrolling: an opener with the day, a teaser from the organiser's own text,
    the practical line and a call to action. Only facts from the event; the wording varies from post to post."""
    category = (e.get("category") or "").lower()
    emoji = next((v for k, v in EMOJI.items() if k in category or k in e["title"].lower()), "✨")
    day = date.fromisoformat(e["start_date"])
    rel = _relative(day, today)
    venue = e.get("venue") or ""
    place = f" på {venue}" if venue and venue.lower() not in e["title"].lower() else ""
    opener = OPENERS[sum(map(ord, e["id"])) % len(OPENERS)]
    head = opener.format(emoji=emoji, rel=rel, rel_cap=rel[:1].upper() + rel[1:], title=e["title"], place=place)
    teaser = _teaser(e.get("description") or "")
    practical = f"🗓️ {SHORT_DAYS[day.weekday()]} {day.day}. {MONTHS[day.month - 1][:3]}." + (
        f" kl. {e['time'].replace(':', '.')}" if e.get("time") else "") + (f" · 📍 {e['venue']}" if e.get("venue") else "")
    cta = "🎟️ Billetter og alt det praktiske her 👇" if e.get("ticket_url") else "👉 Alt om eventet her 👇"
    parts = [head, teaser, practical, cta, _hashtags(site, category)]
    return "\n\n".join(p for p in parts if p)


def article_post(a: dict, site: Mapping) -> str:
    kind = {"guide": "Ny guide", "weekend_guide": "Weekendguide"}.get(a.get("type") or "", "Nyt fra redaktionen")
    intro = _teaser(a.get("description") or a.get("introduction") or "", 230)
    return "\n\n".join(p for p in (f"📰 {kind}: {a['headline']}", intro, "👉 Læs hele artiklen her 👇",
                                   _hashtags(site)) if p)


def roundup_post(events: list[dict], site: Mapping, today: date) -> str:
    city = (site["city"] if "city" in site.keys() and site["city"] else site["name"] or site["domain"])
    lines = []
    for e in events[:5]:
        day = date.fromisoformat(e["start_date"])
        lines.append(f"• {SHORT_DAYS[day.weekday()].capitalize()} {e['title']}" + (f" ({e['venue']})" if e.get("venue")
                                                                                      else ""))
    return "\n\n".join((f"🗓️ Weekendens bedste i {city}", "Her er vores bud på, hvad du ikke skal gå glip af:",
                        "\n".join(lines), "👉 Hele weekendens program her 👇", _hashtags(site)))


def compose_for_site(conn: sqlite3.Connection, site: sqlite3.Row, *, today: date) -> list[dict]:
    """Post candidates for one site, best first: the weekend round-up (Thursday and Friday), approved articles not
    posted yet, then events in the next ten days with an image (articles about them, a ticket link and a known
    time first)."""
    from .public import data
    site_dict = {"site_id": site["site_id"], "domain": site["domain"], "active": site["active"],
                 "radius_km": site["radius_km"]}
    out = []
    if today.weekday() in (3, 4):
        weekend, _ = data.list_events(conn, site["site_id"], today, listing_days=4, when="weekend", limit=40)
        picks = sorted([e for e in weekend if not e["cancelled"]],
                       key=lambda e: (not (e.get("image") or {}).get("url"), not e.get("ticket_url"), e["start"] or ""))
        if len(picks) >= 3:
            friday = today + timedelta(days=4 - today.weekday())
            out.append({"subject_type": "roundup", "subject_id": f"weekend:{friday.isoformat()}",
                        "message": roundup_post(sorted(picks[:5], key=lambda e: e["start"] or ""), site, today),
                        "link": f"https://{site['domain']}/events?when=weekend",
                        "image_url": _absolute(site["domain"], next(((e.get("image") or {}).get("url") for e in picks
                                                                     if (e.get("image") or {}).get("url")), None))})
    for a in data.articles(conn, site_dict, today, limit=5):
        out.append({"subject_type": "article", "subject_id": a["id"], "message": article_post(a, site),
                    "link": _absolute(site["domain"], a["url"]),
                    "image_url": _absolute(site["domain"], (a.get("image") or {}).get("url"))})
    events, _ = data.list_events(conn, site["site_id"], today + timedelta(days=1), listing_days=9, limit=60)
    ranked = sorted([e for e in events if (e.get("image") or {}).get("url") and not e["cancelled"]],
                    key=lambda e: (not e.get("ticket_url"), not e["time_known"], e["start"] or ""))
    for e in ranked[:10]:
        out.append({"subject_type": "event", "subject_id": e["id"], "message": event_post(e, site, today),
                    "link": _absolute(site["domain"], e["url"]),
                    "image_url": _absolute(site["domain"], (e.get("image") or {}).get("url"))})
    return out


def parse_times(text: str) -> list[str]:
    """"10, 16:30 19" → ["10:00", "16:30", "19:00"] (sorted, unique, at most 12)."""
    out = set()
    for part in re.split(r"[,;\s]+", text or ""):
        m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?", part.strip())
        if m and int(m[1]) < 24 and int(m[2] or 0) < 60:
            out.add(f"{int(m[1]):02d}:{int(m[2] or 0):02d}")
    return sorted(out)[:12]


def _slots(times: str, now: datetime) -> list[datetime]:
    """The next occurrence of every posting time within 24 hours (Copenhagen time), as aware datetimes."""
    from .timezones import localize
    local_now = now.astimezone(localize(datetime(now.year, now.month, now.day, 12), "Europe/Copenhagen").tzinfo)
    out = []
    for hhmm in parse_times(times):
        h, m = map(int, hhmm.split(":"))
        for add in (0, 1):
            day = local_now.date() + timedelta(days=add)
            slot = localize(datetime(day.year, day.month, day.day, h, m), "Europe/Copenhagen")
            if slot > now and slot - now <= timedelta(hours=24):
                out.append(slot)
                break
    return sorted(out)


def _post_key(site_id: str, network: str, cand: dict) -> str:
    return f"{site_id}|{network}|{cand['subject_type']}|{cand['subject_id']}"


def _channel_plan(conn: sqlite3.Connection, now: datetime) -> list[tuple[sqlite3.Row, list[dict]]]:
    """For every channel, one candidate per free posting time in the next 24 hours (never the same thing twice)."""
    today = now.astimezone().date()
    out = []
    for ch in conn.execute("SELECT c.*, s.domain, s.active, s.radius_km, s.city, s.name FROM social_channels c JOIN "
                           "sites s ON s.site_id = c.site_id").fetchall():
        taken = {r[0] for r in conn.execute("SELECT scheduled_at FROM social_posts WHERE site_id = ? AND network = ? "
                                            "AND scheduled_at IS NOT NULL", (ch["site_id"], ch["network"]))}
        free = [s for s in _slots(ch["post_times"], now) if iso(s) not in taken]
        posted = {(r[0], r[1]) for r in conn.execute("SELECT subject_type, subject_id FROM social_posts WHERE "
                                                     "site_id = ? AND network = ?", (ch["site_id"], ch["network"]))}
        chosen = []
        for cand in compose_for_site(conn, ch, today=today) if free else []:
            if len(chosen) >= len(free):
                break
            if (cand["subject_type"], cand["subject_id"]) in posted:
                continue
            if ch["network"] == "instagram" and not cand["image_url"]:
                continue
            chosen.append({**cand, "network": ch["network"], "key": _post_key(ch["site_id"], ch["network"], cand),
                           "scheduled_at": iso(free[len(chosen)])})
        out.append((ch, chosen))
    return out


def candidates(conn: sqlite3.Connection, *, now: datetime | None = None) -> list[dict]:
    return [c for _, chosen in _channel_plan(conn, now or utc_now()) for c in chosen]


def plan_posts(conn: sqlite3.Connection, *, actor: str, now: datetime | None = None,
               messages: dict[str, str] | None = None) -> dict[str, Any]:
    """Queue a post for every free posting time in the next 24 hours; each is sent at its time.
    ``messages`` (from the Social Media agent's AI step) replace the rule-based wording per post key."""
    now = now or utc_now()
    messages = messages or {}
    queued = 0
    per_channel = []
    for ch, chosen in _channel_plan(conn, now):
        added = 0
        for cand in chosen:
            message = messages.get(cand["key"]) or cand["message"]
            if ch["network"] == "instagram":
                message = f"{message}\n\n🔗 Link i bio – mere på {ch['domain']}"
            cursor = conn.execute(
                "INSERT INTO social_posts(post_id, site_id, network, subject_type, subject_id, message, link, "
                "image_url, status, created_by, created_at, scheduled_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, "
                "?, ?) ON CONFLICT DO NOTHING",
                (str(uuid.uuid4()), ch["site_id"], ch["network"], cand["subject_type"], cand["subject_id"],
                 message[:2000], cand["link"], cand["image_url"], actor, iso(now), cand["scheduled_at"]))
            added += cursor.rowcount
        conn.commit()
        queued += added
        per_channel.append({"site": ch["domain"], "network": ch["network"], "queued": added, "live": bool(ch["live"]),
                            "times": parse_times(ch["post_times"])})
    return {"queued": queued, "channels": per_channel}


# -- sending (scheduler, no agent) --------------------------------------------------------------------------------

def send_due(conn: sqlite3.Connection, *, backup_dir: Path | None, meta: Meta | None = None,
             now: datetime | None = None) -> dict[str, Any]:
    """Send queued posts of live channels (oldest first, at most MAX_SEND_PER_RUN per run)."""
    now = now or utc_now()
    with transaction(conn):
        conn.execute("UPDATE social_posts SET status = 'skipped', error = 'tidspunktet er passeret (kanalen var ikke "
                     "live)' WHERE status = 'queued' AND COALESCE(scheduled_at, created_at) < ?",
                     (iso(now - timedelta(hours=3)),))
    rows = conn.execute(
        "SELECT p.*, c.account_id FROM social_posts p JOIN social_channels c ON c.site_id = p.site_id AND c.network = "
        "p.network WHERE p.status = 'queued' AND c.live = 1 AND COALESCE(p.scheduled_at, p.created_at) <= ? ORDER BY "
        "p.scheduled_at LIMIT ?", (iso(now), MAX_SEND_PER_RUN)).fetchall()
    if not rows:
        return {"sent": 0, "failed": 0}
    meta = meta or Meta()
    sent = failed = 0
    for p in rows:
        try:
            token = _page_token(backup_dir, p["network"], p["account_id"])
            if p["network"] == "facebook":
                external = meta.post_facebook(p["account_id"], token, p["message"], p["link"])
            else:
                external = meta.post_instagram(p["account_id"], token, p["message"], p["image_url"])
            status, error = "posted", ""
            sent += 1
        except SocialError as exc:
            external, status, error = None, "failed", str(exc)[:500]
            failed += 1
        with transaction(conn):
            conn.execute("UPDATE social_posts SET status = ?, external_id = ?, error = ?, posted_at = ? WHERE post_id = ?",
                         (status, external, error, iso(now) if status == "posted" else None, p["post_id"]))
            audit.record(conn, "scheduler", f"social.{status}", "social_post", p["post_id"],
                         {"network": p["network"], "site": p["site_id"], "error": error or None}, now)
    return {"sent": sent, "failed": failed}


def recent_posts(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT p.*, s.domain FROM social_posts p JOIN sites s ON s.site_id = p.site_id ORDER BY "
        "COALESCE(p.scheduled_at, p.created_at) DESC LIMIT ?", (limit,))]
