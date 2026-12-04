"""Editorial intelligence: content model, explainable opportunity scoring, deterministic composition,
mandatory quality checks and SEO/GEO analysis. Site-neutral: no destination branding or publishing."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from datetime import date, datetime
from typing import Any, Iterable

from .. import audit
from ..db import iso, transaction, utc_now
from ..normalize import normalize_text
from .research import MONTHS_DA, WEEKDAYS_DA

CONTENT_TYPES = ("event_article", "weekend_guide", "weekly_roundup", "artist_feature", "venue_feature",
                 "thematic_guide", "trend_article", "local_news")
RECOMMENDATION_TO_TYPE = {
    "individual_article": "event_article", "weekend_guide": "weekend_guide", "weekly_roundup": "weekly_roundup",
    "artist_feature": "artist_feature", "venue_feature": "venue_feature", "thematic_guide": "thematic_guide",
    "trend_article": "trend_article", "local_news": "local_news",
}
CLICHES = ("i hjertet af", "uforglemmelig", "noget for enhver smag", "magisk", "et must", "dyk ned i",
           "uanset om du", "i en verden hvor", "perfekt til", "ikke til at stå for", "don't miss", "unforgettable",
           "vibrant", "something for everyone", "look no further", "en oplevelse ud over det sædvanlige")
POPULARITY = ("udsolgt", "populær", "mest populære", "største", "rekord", "tusindvis", "sold out", "most popular",
              "biggest", "kæmpe succes", "alle taler om")
PROCESS_WORDS = ("faktatjek", "verificeret", "ifølge hjemmesiden", "hjemmesiden siger", "arrangøren skriver",
                 "kunne ikke bekræftes", "research")
DATE_PHRASE = re.compile(r"\b(\d{1,2})\.\s*(" + "|".join(MONTHS_DA) + r")(?:\s+(\d{4}))?", re.IGNORECASE)
TIME_PHRASE = re.compile(r"\bkl\.\s*(\d{1,2})[.:](\d{2})\b", re.IGNORECASE)


class ContentError(ValueError):
    pass


# -- formatting -------------------------------------------------------------------------------------------

def da_date(day: date, *, weekday: bool = True, year: bool = False) -> str:
    text = f"{day.day}. {MONTHS_DA[day.month - 1]}" + (f" {day.year}" if year else "")
    return f"{WEEKDAYS_DA[day.weekday()]} d. {text}" if weekday else text


def da_time(hhmm: str) -> str:
    hour, minute = hhmm.split(":")
    return f"kl. {int(hour):02d}.{minute}"


def slugify(text: str) -> str:
    text = text.replace("æ", "ae").replace("ø", "oe").replace("å", "aa").replace("Æ", "Ae").replace("Ø", "Oe") \
        .replace("Å", "Aa")
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:80]


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip() and not s.startswith("##")]


# -- the organiser's own description as writing material ------------------------------------------------------------

_EN = {"the", "and", "with", "of", "is", "for", "their", "this", "will", "from", "you", "your", "are", "was"}
_DA = {"og", "med", "er", "på", "til", "det", "den", "som", "har", "af", "en", "et", "fra", "der", "sin", "sit"}
QUOTE_MARKS = "„“”\"»«"
# Page furniture that is not about the event (newsletters, cookies, accounts, sharing).
NOISE = ("cookie", "nyhedsbrev", "tilmeld", "privatliv", "samtykke", "javascript", "browser", "log ind", "kurv",
         "abonn", "følg os", "del på", "giver besked", "newsletter", "kalenderen")
# Without the organiser's own text a single event has an event page, not an article.
FEATURE_MIN_CHARS = 600


def about_sentences(text: str, *, limit: int = 1100) -> list[str]:
    """Usable sentences from an organiser's description: Danish, no numbers (dates and prices come from the verified
    facts), no quotes, no popularity claims, clichés, links or page furniture. What is left describes the event in the
    organiser's own words and can be printed as such."""
    out: list[str] = []
    total = 0
    for raw in re.split(r"(?<=[.!])\s+|\n+", re.sub(r"<[^>]+>", " ", text or "")):
        s = " ".join(raw.split())
        lower = s.lower()
        words = set(re.findall(r"[a-zæøå]+", lower))
        if not 30 <= len(s) <= 320 or s[-1:] not in ".!" or not s[:1].isupper() or re.search(r"\d", s) \
                or any(q in s for q in QUOTE_MARKS) or "?" in s:
            continue
        if "http" in lower or "www." in lower or "@" in s or len(words & _EN) > len(words & _DA):
            continue
        if any(c in lower for c in CLICHES + POPULARITY + PROCESS_WORDS + NOISE):
            continue
        if s in out:
            continue
        if total + len(s) > limit:
            break
        out.append(s)
        total += len(s) + 1
    return out


def feature_material(event: dict, research: dict | None = None) -> list[str]:
    """The best organiser description of an event: from the source listing, or the text the research agent read on
    the official event page (most listings carry no description at all)."""
    texts = [event.get("long_description") or "", event.get("description") or ""]
    texts += [f.get("text") or "" for f in (research or {}).get("findings", []) if f.get("kind") == "organiser_text"]
    return max((about_sentences(t) for t in texts), key=lambda s: len(" ".join(s)))


# -- fact bundles -----------------------------------------------------------------------------------------

def fact_bundle(event: dict, research: dict | None, venue: dict | None) -> dict:
    """Facts a writer may use for one event: verified facts from research, else the canonical record marked
    as internal. Each value carries the source references a claim must cite."""
    facts = (research or {}).get("verified_facts", {})
    internal = [f"event:{event['event_id']}"]

    def pick(key: str, fallback: Any) -> dict | None:
        if key in facts:
            return {"value": facts[key]["value"], "sources": facts[key]["sources"], "verified": True}
        if fallback not in (None, ""):
            return {"value": fallback, "sources": internal, "verified": False}
        return None

    precision_time = event.get("time_precision") != "date" and "T" in (event.get("start_datetime") or "")
    bundle = {
        "event_id": event["event_id"],
        "title": pick("title", event.get("display_title") or event["canonical_title"]),
        "date": pick("date", event["start_date"]),
        "time": pick("time", event["start_datetime"][11:16] if precision_time else None),
        "end_date": pick("end_date", None),
        "venue": pick("venue", event.get("venue_name")),
        "address": pick("address", (venue or {}).get("address") or event.get("address")),
        "city": pick("city", (venue or {}).get("city") or event.get("city")),
        "official_url": pick("official_url", event.get("official_event_url")),
        "ticket_url": pick("ticket_url", event.get("ticket_url")),
        "status": pick("status", "cancelled" if event.get("event_status") == "cancelled" else "scheduled"),
        "about": pick("about", " ".join(feature_material(event, research))),
        "category": pick("category", event.get("category")),
        "venue_id": event.get("venue_id"),
        "research_id": (research or {}).get("research_id"),
        "verification": ((research or {}).get("findings") or [{}])[0].get("verification")
        if research else "unresearched",
    }
    return {k: v for k, v in bundle.items() if v is not None}


def _claim(text: str, bundle: dict, *keys: str) -> dict:
    refs, used = [], []
    for key in keys:
        if key in bundle and isinstance(bundle[key], dict):
            used.append(f"{bundle['event_id']}:{key}")
            refs.extend(r for r in bundle[key]["sources"] if r not in refs)
    return {"text": text, "facts": used, "sources": refs}


# -- deterministic composition ------------------------------------------------------------------------------

def _when(bundle: dict) -> str:
    day = date.fromisoformat(bundle["date"]["value"])
    text = da_date(day)
    if "time" in bundle:
        text += f" {da_time(bundle['time']['value'])}"
    return text


def _where(bundle: dict) -> str:
    venue = bundle.get("venue", {}).get("value")
    city = bundle.get("city", {}).get("value")
    if venue and city and normalize_text(city) not in normalize_text(venue):
        return f"{venue} i {city}"
    return venue or city or ""


_NOUNS = (("julemarked", "julemarkeder"), ("koncert", "koncerter"), ("musik", "koncerter"),
          ("sport", "sportsbegivenheder"), ("famil", "oplevelser for hele familien"), ("børn", "oplevelser for børn"),
          ("teater", "forestillinger"), ("scene", "forestillinger"), ("stand", "stand-up-shows"),
          ("comedy", "comedy-shows"), ("jul", "juleoplevelser"), ("udstilling", "udstillinger"),
          ("kunst", "udstillinger"), ("festival", "festivaler"), ("marked", "markeder"), ("mad", "madoplevelser"),
          ("foredrag", "foredrag"))
_MUSIC = ("musik", "music", "koncert", "concert", "pop", "rock", "jazz", "hiphop", "metal", "elektronisk", "soul", "folk",
          "klassisk", "singer", "indie", "punk", "blues", "country")


def _noun(theme: str, content_type: str = "") -> str:
    key = normalize_text(theme or "")
    return next((n for k, n in _NOUNS if normalize_text(k) in key), "arrangementer")


def _kind(bundle: dict) -> str:
    category = normalize_text(bundle.get("category", {}).get("value") or "")
    if any(k in category for k in _MUSIC):
        return "koncerten"
    if any(k in category for k in ("teater", "scene", "forestilling", "musical", "opera", "ballet", "show")):
        return "forestillingen"
    if any(k in category for k in ("udstilling", "kunst", "museum")):
        return "udstillingen"
    return "arrangementet"


def _city(bundles: list[dict]) -> str:
    cities = [b["city"]["value"] for b in bundles if "city" in b]
    return max(set(cities), key=cities.count).split(" ")[0] if cities else ""


# Editorial themes (Trend Intelligence) that read as headlines on their own; other labels are internal.
HEADLINE_THEMES = ("Julemarkeder", "Koncerter i ", "Teater og forestillinger", "Stand-up og comedy", "Udstillinger",
                   "For børn og familier", "Julens arrangementer")


def _headline(content_type: str, label: str, theme: str, bundles: list[dict], first: date, last: date,
              variant: int) -> str:
    """A reader's headline from the verified facts only: what, where and when."""
    noun = _noun(theme)
    city = _city(bundles)
    if first == last:
        span = da_date(first)
    elif first.month == last.month:
        span = f"{first.day}.–{last.day}. {MONTHS_DA[last.month - 1]}"
    else:
        span = f"{da_date(first, weekday=False)} – {da_date(last, weekday=False)}"
    place = f" i {city}" if city else ""
    count = len(bundles)
    if content_type == "weekend_guide":
        return f"Weekenden{place}: {count} {noun} {span}" if variant == 0 else \
            f"{count} {noun}{place} i weekenden {span}"
    if content_type == "weekly_roundup":
        return f"Ugen{place}: {count} {noun} {span}" if variant == 0 else f"{count} {noun}{place} {span}"
    if content_type in ("venue_feature", "artist_feature"):
        return f"{label}: {count} {noun} {span}" if variant == 0 else f"{label} {span}: {count} {noun}"
    if theme and theme.startswith(HEADLINE_THEMES) and not re.search(r"\d", theme):
        # "Julemarkeder i København", like the old site's "Koncerter i København og omegn"
        named = theme if not city or normalize_text(city) in normalize_text(theme) else f"{theme}{place}"
        return named if variant == 0 else f"{named}: {span}"
    return f"{count} {noun}{place} {span}" if variant == 0 else f"{span[0].upper()}{span[1:]}: {count} {noun}{place}"


def compose(content_type: str, bundles: list[dict], *, theme: str = "", variant: int = 0,
            related: list[dict] | None = None) -> dict:
    """Factual, source-bound draft without AI. Only facts from the bundles are used; every sentence is a claim."""
    if not bundles:
        raise ContentError("a draft needs at least one event")
    bundles = sorted(bundles, key=lambda b: (b["date"]["value"], b.get("time", {}).get("value", "")))
    related = related or []
    claims: list[dict] = []
    sections: list[dict] = []
    if content_type == "event_article":
        # A feature on one bigger event, in the old Eventcph style: the fact first, then the event in the organiser's
        # own words, then the practical list. Other events never fill it up: they have their own event pages.
        b = bundles[0]
        title, where = b["title"]["value"], _where(b)
        venue = b.get("venue", {}).get("value", "")
        day = date.fromisoformat(b["date"]["value"])
        full = da_date(day, year=True)
        in_title = bool(venue) and normalize_text(venue) in normalize_text(title)
        headline = title if in_title or not venue else f"{title} på {venue}"
        if variant:
            headline = f"{headline}: {da_date(day, weekday=False)}"
        intro = f"{title} er programsat på {where} {full}." if where and not in_title else \
            f"{title} finder sted {full}."
        claims.append(_claim(intro, b, "title", "date", "venue", "city"))
        about = sentences(b["about"]["value"]) if "about" in b else []
        if about:
            paragraphs = [" ".join(about[i:i + 3]) for i in range(0, len(about), 3)]
            claims.extend(_claim(p, b, "about") for p in paragraphs)
            who = venue or "Arrangøren"
            sections.append({"heading": f"Om {_kind(b)}",
                             "text": f"Sådan beskriver {who} {_kind(b)}:\n\n" + "\n\n".join(paragraphs)})
        lines = [_claim(f"Dato: {full[0].upper()}{full[1:]}.", b, "date")]
        if "time" in b:
            lines.append(_claim(f"Start: {da_time(b['time']['value'])} ifølge arrangøren.", b, "time"))
        else:
            lines.append({"text": "Tid: Se arrangørens side for dørtider og start.", "facts": [], "sources": []})
        if "end_date" in b and b["end_date"]["value"] != b["date"]["value"]:
            end = da_date(date.fromisoformat(b["end_date"]["value"]), year=True)
            lines.append(_claim(f"Sidste dag: {end[0].upper()}{end[1:]}.", b, "end_date"))
        if venue:
            parts = [venue] + [b[k]["value"] for k in ("address", "city") if k in b]
            lines.append(_claim(f"Sted: {', '.join(parts)}.", b, "venue", "address", "city"))
        if "ticket_url" in b:
            lines.append(_claim("Billetter: Sælges via arrangørens billetside.", b, "ticket_url"))
        elif "official_url" in b:
            lines.append(_claim("Billetter: Se arrangørens officielle side.", b, "official_url"))
        claims.extend(c for c in lines if c["facts"])
        sections.append({"heading": "Dato og praktisk information", "text": "\n".join(f"- {c['text']}" for c in lines)})
        sections.append({"heading": "Før du tager afsted",
                         "text": "Tider og billetstatus kan ændre sig. Arrangørens aktuelle oplysninger gælder, så tjek "
                                 "dem på arrangørens side, før du tager afsted."})
    else:
        first, last = date.fromisoformat(bundles[0]["date"]["value"]), date.fromisoformat(bundles[-1]["date"]["value"])
        span = da_date(first) if first == last else \
            f"fra {da_date(first, weekday=False)} til {da_date(last, weekday=False)}"
        label = {"weekend_guide": "Weekendguide", "weekly_roundup": "Ugens arrangementer",
                 "venue_feature": f"Programmet på {theme}" if theme else "Programmet",
                 "artist_feature": theme or "På scenen", "thematic_guide": theme or "Guide",
                 "trend_article": theme or "Tendens", "local_news": theme or "Nyt"}.get(content_type, "Guide")
        headline = _headline(content_type, label, theme, bundles, first, last, variant)
        city = _city(bundles)
        intro = (f"Et udvalg af {len(bundles)} {_noun(theme, content_type)}{f' i {city}' if city else ''} {span}. "
                 "Tjek arrangørens side for billetter og ændringer, før du tager afsted.")
        claims.append({"text": intro.split(". Tjek")[0] + ".", "facts": [f"{b['event_id']}:date" for b in bundles],
                       "sources": sorted({r for b in bundles for r in b["date"]["sources"]})})
        for b in bundles:
            title, when, where = b["title"]["value"], _when(b), _where(b)
            about = sentences(b["about"]["value"])[:2] if "about" in b else []
            teaser = " ".join(about) if len(" ".join(about)) <= 330 else (about[0] if about else "")
            lines = [_claim(f"Dato: {when[0].upper()}{when[1:]}.", b, "date", "time")]
            if where:
                address = f", {b['address']['value']}" if "address" in b else ""
                lines.append(_claim(f"Sted: {where}{address}.", b, "venue", "city", "address"))
            if "ticket_url" in b:
                lines.append(_claim("Billetter: Via arrangørens billetside.", b, "ticket_url"))
            if teaser:
                claims.append(_claim(teaser, b, "about"))
            claims.extend(lines)
            text = (f"{teaser}\n\n" if teaser else "") + "\n".join(f"- {c['text']}" for c in lines)
            sections.append({"heading": title, "text": text})
    body = "\n\n".join(f"## {s['heading']}\n{s['text']}" for s in sections)
    return {"headline": headline[:150], "introduction": intro, "body": body, "sections": sections,
            "claims": claims, "event_ids": [b["event_id"] for b in bundles],
            "venue_ids": sorted({b["venue_id"] for b in bundles if b.get("venue_id")}),
            "research_refs": sorted({b["research_id"] for b in bundles if b.get("research_id")}),
            "source_refs": sorted({r for c in claims for r in c["sources"]})}


DRAFT_SCHEMA = {
    "type": "object", "required": ["headline", "introduction", "sections", "claims"],
    "properties": {"headline": {"type": "string"}, "introduction": {"type": "string"},
                   "sections": {"type": "array", "items": {"type": "object", "required": ["heading", "text"]}},
                   "claims": {"type": "array", "items": {"type": "object", "required": ["text", "facts"]}}},
}


def draft_from_ai(output: dict, bundles: list[dict]) -> dict:
    """Bind an AI draft to the fact bundles; claim sources are resolved from the facts it cites, never trusted."""
    facts = {f"{b['event_id']}:{key}": value for b in bundles for key, value in b.items() if isinstance(value, dict)}
    claims = []
    for claim in output["claims"]:
        cited = [f for f in claim.get("facts", []) if f in facts]
        claims.append({"text": claim["text"], "facts": cited,
                       "sources": sorted({r for f in cited for r in facts[f]["sources"]}),
                       "unresolved_facts": [f for f in claim.get("facts", []) if f not in facts]})
    sections = [{"heading": s["heading"], "text": s["text"]} for s in output["sections"]]
    return {"headline": output["headline"][:150], "introduction": output["introduction"],
            "body": "\n\n".join(f"## {s['heading']}\n{s['text']}" for s in sections), "sections": sections,
            "claims": claims, "event_ids": [b["event_id"] for b in bundles],
            "venue_ids": sorted({b["venue_id"] for b in bundles if b.get("venue_id")}),
            "research_refs": sorted({b["research_id"] for b in bundles if b.get("research_id")}),
            "source_refs": sorted({r for c in claims for r in c["sources"]})}


# -- opportunity scoring ----------------------------------------------------------------------------------------

WEIGHTS = {"relevance": 0.15, "public_interest": 0.15, "local_relevance": 0.10, "uniqueness": 0.10,
           "timeliness": 0.15, "search_potential": 0.10, "existing_coverage": 0.10, "research_completeness": 0.10,
           "originality": 0.05}


def score_event(event: dict, *, today: date, research: dict | None, sources: int, editorial_source: bool,
                distance_km: float | None, same_title_dates: int, covered: bool, similar_recent: int,
                in_cluster: str | None) -> tuple[float, dict, str, str]:
    """Explainable score: each dimension has a value in [0, 1] and the reason it was given."""
    start = date.fromisoformat(event["start_date"])
    days = (start - today).days
    dims: dict[str, dict] = {}

    def put(name: str, value: float, reason: str) -> None:
        dims[name] = {"score": round(max(0.0, min(1.0, value)), 2), "weight": WEIGHTS[name], "reason": reason}

    if event.get("event_status") == "cancelled":
        put("relevance", 0, "event is cancelled")
    elif days < 0:
        put("relevance", 0, f"event started {-days} days ago")
    else:
        put("relevance", 1, "upcoming event inside a site's area")
    interest = 0.3 + 0.2 * min(sources - 1, 2) + (0.2 if editorial_source else 0)
    put("public_interest", interest, f"{sources} independent source(s) list it"
        + ("; chosen by the editorial register" if editorial_source else "") + " (no audience figures are assumed)")
    if distance_km is None:
        put("local_relevance", 0.3, "no coordinates")
    else:
        put("local_relevance", 1 if distance_km <= 10 else 0.7 if distance_km <= 25 else 0.4,
            f"{distance_km:.1f} km from the site centre")
    put("uniqueness", 1 if same_title_dates <= 1 else 0.5 if same_title_dates <= 3 else 0.2,
        "single date" if same_title_dates <= 1 else f"{same_title_dates} dates with the same title")
    if days < 0:
        put("timeliness", 0, "in the past")
    elif days <= 2:
        put("timeliness", 0.4, f"only {days} days away: little time to be useful")
    elif days <= 21:
        put("timeliness", 1, f"{days} days away")
    elif days <= 45:
        put("timeliness", 0.6, f"{days} days away")
    else:
        put("timeliness", 0.3, f"{days} days away: early")
    named = len(normalize_text(event.get("canonical_title", "")).split()) >= 2
    put("search_potential", (0.4 if named else 0.2) + (0.3 if event.get("venue_name") else 0)
        + (0.3 if event.get("official_event_url") else 0),
        "named title" * named + ", venue known" * bool(event.get("venue_name"))
        + ", official page" * bool(event.get("official_event_url")) or "little to search for")
    put("existing_coverage", 0 if covered else 1, "already covered by a draft" if covered else "no existing draft")
    verification = ((research or {}).get("findings") or [{}])[0].get("verification") if research else None
    put("research_completeness", {"verified": 1, "partially_verified": 0.6, "unverified": 0.2,
                                  "conflict": 0}.get(verification, 0),
        f"research verification: {verification or 'none'}")
    put("originality", 1 if not similar_recent else 0.4, "no similar recent content" if not similar_recent
        else f"{similar_recent} similar draft(s) in the last 90 days")
    score = round(sum(d["score"] * d["weight"] for d in dims.values()), 3)
    if dims["relevance"]["score"] == 0:
        return score, dims, "no_article", dims["relevance"]["reason"]
    if covered:
        return score, dims, "no_article", "already covered"
    if dims["research_completeness"]["score"] < 0.6:
        return score, dims, "no_article", "facts are not verified well enough for an article"
    if in_cluster:
        return score, dims, "no_article", f"better served by the {in_cluster}"
    return score, dims, "individual_article", f"weighted score {score}"


# -- content store ---------------------------------------------------------------------------------------------

class ContentStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def create(self, content_type: str, opportunity_id: str | None, *, language: str = "da",
               now: datetime | None = None) -> str:
        if content_type not in CONTENT_TYPES:
            raise ContentError(f"unknown content type {content_type!r}")
        if opportunity_id:
            row = self.conn.execute("SELECT content_id FROM content_items WHERE opportunity_id = ?",
                                    (opportunity_id,)).fetchone()
            if row:
                return row["content_id"]
        content_id = str(uuid.uuid4())
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO content_items(content_id, content_type, opportunity_id, status, language, created_at, "
                "updated_at) VALUES (?, ?, ?, 'drafting', ?, ?, ?)",
                (content_id, content_type, opportunity_id, language, now_s, now_s))
            if opportunity_id:
                self.conn.execute("UPDATE opportunities SET content_id = ?, status = 'covered', updated_at = ? "
                                  "WHERE opportunity_id = ?", (content_id, now_s, opportunity_id))
        return content_id

    def add_revision(self, content_id: str, draft: dict, *, task_id: str, generation: str, author_agent: str,
                     author_run: str | None, change_note: str = "", now: datetime | None = None) -> int:
        existing = self.conn.execute("SELECT revision FROM content_revisions WHERE task_id = ?", (task_id,)).fetchone()
        if existing:
            return existing["revision"]
        item = self._item(content_id)
        if item["status"] in ("approved", "rejected", "unresolved"):
            raise ContentError(f"content {content_id} is {item['status']}; no further revisions")
        revision = item["current_revision"] + 1
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO content_revisions(content_id, revision, task_id, headline, introduction, body, "
                "sections_json, event_ids_json, venue_ids_json, research_refs_json, source_refs_json, claims_json, "
                "image_refs_json, generation, author_agent, author_run, change_note, created_at, subheadline, "
                "fact_box_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (content_id, revision, task_id, draft["headline"], draft["introduction"], draft["body"],
                 json.dumps(draft["sections"], ensure_ascii=False), json.dumps(draft["event_ids"]),
                 json.dumps(draft["venue_ids"]), json.dumps(draft["research_refs"]),
                 json.dumps(draft["source_refs"]), json.dumps(draft["claims"], ensure_ascii=False),
                 json.dumps(draft.get("image_refs", [])), generation, author_agent, author_run, change_note, now_s,
                 draft.get("subheadline", "")[:200], json.dumps(draft.get("fact_box") or {}, ensure_ascii=False)))
            self.conn.execute("UPDATE content_items SET current_revision = ?, status = 'in_review', updated_at = ? "
                              "WHERE content_id = ?", (revision, now_s, content_id))
            audit.record(self.conn, author_agent, "content.revision", "content", content_id,
                         {"revision": revision, "generation": generation}, now)
        return revision

    def _item(self, content_id: str) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM content_items WHERE content_id = ?", (content_id,)).fetchone()
        if row is None:
            raise ContentError(f"unknown content {content_id}")
        return row

    def get(self, content_id: str, revision: int | None = None) -> dict:
        item = dict(self._item(content_id))
        rev = revision or item["current_revision"]
        row = self.conn.execute("SELECT * FROM content_revisions WHERE content_id = ? AND revision = ?",
                                (content_id, rev)).fetchone()
        if row is not None:
            data = dict(row)
            for key in ("sections", "event_ids", "venue_ids", "research_refs", "source_refs", "claims", "image_refs",
                        "seo", "geo", "fact_box"):
                data[key] = json.loads(data.pop(f"{key}_json"))
            item["draft"] = data
        else:
            item["draft"] = None
        item["reviews"] = self.reviews(content_id)
        return item

    def reviews(self, content_id: str, revision: int | None = None) -> list[dict]:
        sql = "SELECT * FROM content_reviews WHERE content_id = ?"
        params: list = [content_id]
        if revision:
            sql += " AND revision = ?"
            params.append(revision)
        rows = self.conn.execute(sql + " ORDER BY created_at, review_id", params).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["findings"] = json.loads(data.pop("findings_json"))
            data["feedback"] = json.loads(data.pop("feedback_json"))
            result.append(data)
        return result

    def record_review(self, content_id: str, revision: int, *, reviewer: str, kind: str, verdict: str,
                      findings: list, feedback: list, task_id: str, run_id: str | None, metadata: dict | None = None,
                      now: datetime | None = None) -> str:
        existing = self.conn.execute("SELECT review_id FROM content_reviews WHERE task_id = ?", (task_id,)).fetchone()
        if existing:
            return existing["review_id"]
        draft = self.conn.execute("SELECT author_agent FROM content_revisions WHERE content_id = ? AND revision = ?",
                                  (content_id, revision)).fetchone()
        if draft is None:
            raise ContentError(f"content {content_id} has no revision {revision}")
        if kind == "editorial" and draft["author_agent"] == reviewer:
            raise ContentError("the editorial reviewer must be independent of the author")
        review_id = str(uuid.uuid4())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO content_reviews(review_id, content_id, revision, reviewer_agent, kind, verdict, "
                "findings_json, feedback_json, task_id, run_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (review_id, content_id, revision, reviewer, kind, verdict, json.dumps(findings, ensure_ascii=False),
                 json.dumps(feedback, ensure_ascii=False), task_id, run_id, iso(now or utc_now())))
            if metadata is not None and kind in ("seo", "geo"):
                # Metadata only; the reviewed text itself is never changed by SEO/GEO.
                self.conn.execute(f"UPDATE content_revisions SET {kind}_json = ? WHERE content_id = ? AND revision = ?",
                                  (json.dumps(metadata, ensure_ascii=False), content_id, revision))
            if metadata is not None and kind == "image":
                self.conn.execute("UPDATE content_revisions SET image_refs_json = ? WHERE content_id = ? "
                                  "AND revision = ?", (json.dumps(metadata.get("image_refs", [])), content_id, revision))
        return review_id

    def decide(self, content_id: str, revision: int, verdict: str, *, actor: str, max_revisions: int,
               stalled: bool = False, hold_reasons: list[dict] | None = None, now: datetime | None = None) -> str:
        """Apply the Editor-in-Chief verdict. Passing every mandatory check means automatic approval; approval never
        means publication. A stalled revision, an exhausted revision limit or a genuine uncertainty (hold_reasons)
        sends the draft to the unresolved queue for a person."""
        item = self._item(content_id)
        if item["current_revision"] != revision:
            raise ContentError("verdict is for an outdated revision")
        now_s = iso(now or utc_now())
        editorial = [r for r in self.reviews(content_id, revision) if r["kind"] == "editorial"]
        reasons = [{"code": f"failed_check:{c['check']}", "detail": c["detail"]}
                   for c in (editorial[-1]["findings"] if editorial else []) if c.get("status") == "fail"]
        if verdict == "approve" and hold_reasons:
            status, reasons = "unresolved", list(hold_reasons)
        elif verdict == "approve":
            status, reasons = "approved", []
        elif verdict == "reject":
            status = "rejected"
        elif stalled:
            status = "unresolved"
            reasons.append({"code": "stalled_revision", "detail": "the revision is identical to the previous one"})
        elif item["revision_cycles"] >= max_revisions:
            status = "unresolved"
            reasons.append({"code": "revision_limit", "detail": f"{item['revision_cycles']} of {max_revisions} "
                                                                  "revision cycles used"})
        else:
            status = "revision_requested"
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE content_items SET status = ?, updated_at = ?, revision_cycles = revision_cycles + ?, "
                "approved_at = CASE WHEN ? = 'approved' THEN ? ELSE approved_at END, "
                "approved_by = CASE WHEN ? = 'approved' THEN ? ELSE approved_by END WHERE content_id = ?",
                (status, now_s, int(status == "revision_requested"), status, now_s, status, actor, content_id))
            audit.record(self.conn, actor, f"content.{status}", "content", content_id, {"revision": revision}, now)
            self.record_decision(content_id, revision, status, actor=actor, reasons=reasons, now=now)
        return status

    def record_decision(self, content_id: str, revision: int | None, status: str, *, actor: str,
                        reasons: list[dict] | None = None, note: str = "", now: datetime | None = None) -> None:
        """Central editorial decision log: automatic (agent actor) or human."""
        self.conn.execute(
            "INSERT INTO editorial_decisions(content_id, revision, status, mode, actor, reasons_json, note, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (content_id, revision, status, "automatic" if actor.startswith("agent:") else "human", actor,
             json.dumps(reasons or [], ensure_ascii=False), note, iso(now or utc_now())))

    def decisions(self, content_id: str) -> list[dict]:
        rows = [dict(r) for r in self.conn.execute("SELECT * FROM editorial_decisions WHERE content_id = ? ORDER BY "
                                                   "decision_id DESC", (content_id,))]
        for r in rows:
            r["reasons"] = json.loads(r.pop("reasons_json"))
        return rows

    def human_decide(self, content_id: str, decision: str, *, actor: str, note: str = "",
                     now: datetime | None = None) -> str:
        """A person's editorial decision. Approval requires a passed Editor-in-Chief review of the current
        revision; it is still not publication."""
        if decision not in ("approve", "reject", "hold", "revise"):
            raise ContentError("decision must be approve, reject, hold or revise")
        item = self._item(content_id)
        if decision != "approve" and not note.strip():
            raise ContentError("a note is required for reject, hold and revise")
        if decision == "approve":
            editorial = [r for r in self.reviews(content_id, item["current_revision"]) if r["kind"] == "editorial"]
            if not editorial:
                raise ContentError("the current revision has no Editor-in-Chief review yet")
            failed = [c["check"] for c in editorial[-1]["findings"] if c.get("status") == "fail"]
            if failed:
                raise ContentError(f"cannot approve: mandatory checks failed ({', '.join(failed)})")
        if item["status"] == "drafting":
            raise ContentError("the draft is still being written")
        status = {"approve": "approved", "reject": "rejected", "hold": "unresolved",
                  "revise": "revision_requested"}[decision]
        now_s = iso(now or utc_now())
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE content_items SET status = ?, updated_at = ?, approved_at = CASE WHEN ? = 'approved' THEN ? "
                "ELSE approved_at END, approved_by = CASE WHEN ? = 'approved' THEN ? ELSE approved_by END "
                "WHERE content_id = ?", (status, now_s, status, now_s, status, actor, content_id))
            audit.record(self.conn, actor, f"content.human_{decision}", "content", content_id,
                         {"revision": item["current_revision"], "from": item["status"], "note": note}, now)
            self.record_decision(content_id, item["current_revision"], status, actor=actor,
                                 reasons=[{"code": f"human_{decision}", "detail": note}] if note else [], note=note,
                                 now=now)
        return status

    def reopen(self, content_id: str, *, actor: str, note: str, now: datetime | None = None) -> str:
        """Return a decided draft (approved, rejected or held) to review. The earlier decision stays in the audit log;
        a new human decision is then required."""
        note = (note or "").strip()
        if not note:
            raise ContentError("a note is required to reopen a draft")
        item = self._item(content_id)
        if item["status"] not in ("approved", "rejected", "unresolved"):
            raise ContentError(f"only approved, rejected or held drafts can be reopened (status {item['status']})")
        with transaction(self.conn):
            self.conn.execute("UPDATE content_items SET status = 'in_review', updated_at = ?, approved_at = NULL, "
                              "approved_by = NULL WHERE content_id = ?", (iso(now or utc_now()), content_id))
            audit.record(self.conn, actor, "content.human_reopen", "content", content_id,
                         {"revision": item["current_revision"], "from": item["status"], "note": note,
                          "previous_approved_by": item["approved_by"], "previous_approved_at": item["approved_at"]}, now)
            self.record_decision(content_id, item["current_revision"], "in_review", actor=actor,
                                 reasons=[{"code": "reopened", "detail": note}], note=note, now=now)
        return "in_review"

    def queue(self, statuses: Iterable[str] | None = None) -> list[dict]:
        statuses = list(statuses or ("in_review", "revision_requested", "approved", "unresolved", "rejected",
                                     "drafting"))
        marks = ", ".join("?" for _ in statuses)
        return [dict(r) for r in self.conn.execute(
            f"SELECT i.content_id, i.content_type, i.status, i.current_revision, i.revision_cycles, i.updated_at, "
            f"r.headline, r.generation, r.author_agent FROM content_items i LEFT JOIN content_revisions r "
            f"ON r.content_id = i.content_id AND r.revision = i.current_revision WHERE i.status IN ({marks}) "
            f"ORDER BY i.updated_at DESC", statuses)]

    def similarity(self, content_id: str) -> tuple[float, str | None]:
        mine = self.get(content_id)["draft"]
        if mine is None:
            return 0.0, None
        own = _shingles(mine["body"])
        best, best_id = 0.0, None
        for row in self.conn.execute(
                "SELECT r.content_id, r.body FROM content_items i JOIN content_revisions r ON r.content_id = i.content_id "
                "AND r.revision = i.current_revision WHERE i.content_id != ? AND i.status != 'rejected'", (content_id,)):
            other = _shingles(row["body"])
            if own and other:
                value = len(own & other) / len(own | other)
                if value > best:
                    best, best_id = value, row["content_id"]
        return round(best, 3), best_id


def _shingles(text: str, size: int = 4) -> set[str]:
    words = normalize_text(re.sub(r"##[^\n]*", " ", text)).split()
    return {" ".join(words[i:i + size]) for i in range(max(0, len(words) - size + 1))}


# -- mandatory checks (Editor-in-Chief) ---------------------------------------------------------------------------

def editorial_checks(draft: dict, *, events: dict[str, dict], venues: dict[str, dict], facts: dict[str, dict],
                     images: list[dict], similarity: tuple[float, str | None], other_venue_names: Iterable[str],
                     content_type: str, excerpts: dict[str, str] | None = None) -> list[dict]:
    """Deterministic, mandatory checks. Each failed check carries an actionable fix."""
    checks: list[dict] = []
    text = f"{draft['headline']}\n{draft.get('subheadline', '')}\n{draft['introduction']}\n{draft['body']}"
    lower = text.lower()

    def add(name: str, ok: bool, detail: str, fix: str = "", warn: bool = False) -> None:
        checks.append({"check": name, "status": "pass" if ok else ("warn" if warn else "fail"),
                       "detail": detail, "fix": "" if ok else fix})

    claim_texts = [normalize_text(c["text"]) for c in draft["claims"]]
    unsupported = [c["text"] for c in draft["claims"] if not c.get("sources") or c.get("unresolved_facts")
                   or any(f not in facts for f in c.get("facts", []))]
    factual = [s for s in sentences(f"{draft['introduction']}\n{draft['body']}")
               if re.search(r"\d", s) and not any(normalize_text(s) in ct or ct in normalize_text(s)
                                                   for ct in claim_texts if ct)]
    add("unsupported_claims", not unsupported and not factual,
        f"{len(unsupported)} claim(s) without resolvable facts, {len(factual)} factual sentence(s) without a claim",
        "Remove or rewrite these sentences so each states only facts from the research and cites them: "
        + "; ".join((unsupported + factual)[:5]))
    valid_days = set()
    for event in events.values():
        valid_days.add(date.fromisoformat(event["start_date"]))
        if event.get("end_datetime"):
            valid_days.add(date.fromisoformat(event["end_datetime"][:10]))
    wrong_dates = []
    for match in DATE_PHRASE.finditer(text):
        day, month = int(match.group(1)), MONTHS_DA.index(match.group(2).lower()) + 1
        if not any(d.day == day and d.month == month for d in valid_days):
            wrong_dates.append(match.group(0))
    add("dates", not wrong_dates, f"dates not matching the events: {wrong_dates}" if wrong_dates else "all dates match",
        f"Correct or remove: {', '.join(wrong_dates)}. Event dates are "
        + ", ".join(sorted(d.isoformat() for d in valid_days)))
    valid_times = {e["start_datetime"][11:16] for e in events.values()
                   if e.get("time_precision") != "date" and "T" in e["start_datetime"]}
    valid_times |= {f["value"] for k, f in facts.items() if k.endswith(":time") and f.get("verified")}
    wrong_times = [f"{m.group(1)}.{m.group(2)}" for m in TIME_PHRASE.finditer(text)
                   if f"{int(m.group(1)):02d}:{m.group(2)}" not in valid_times]
    add("times", not wrong_times, f"times not matching the events: {wrong_times}" if wrong_times else "all times match",
        f"Correct or remove the times {wrong_times}; valid start times: {sorted(valid_times) or 'none known'}")
    expected = {e["venue_name"] for e in events.values() if e.get("venue_name")}
    missing = [v for v in expected if v.lower() not in lower]
    foreign = [v for v in other_venue_names if v and v not in expected and len(v) > 4
               and re.search(rf"\b{re.escape(v.lower())}\b", lower)]
    add("venue_names", not missing and not foreign,
        f"missing venues {missing}, unrelated venues mentioned {foreign}",
        f"Name the venue exactly as {sorted(expected)} and remove references to {foreign}")
    score, other = similarity
    add("duplicate_content", score < 0.4, f"highest overlap {score:.0%} with {other}" if other else "no overlap",
        f"Rewrite with a different angle; {score:.0%} of the text overlaps content {other}", warn=score < 0.6)
    add("missing_sources", bool(draft["source_refs"]) and all(c.get("sources") for c in draft["claims"]),
        f"{len(draft['source_refs'])} source reference(s)", "Attach the research sources to every claim")
    attached = [i for i in images if i.get("attached")]
    unclear = [i["url"] for i in attached if i.get("rights_status") != "licensed"]
    add("image_rights", not unclear, f"{len(attached)} attached image(s), {len(unclear)} without licence evidence"
        if attached else "no image attached (allowed; flagged for the image desk)",
        f"Detach images without documented licence: {unclear}")
    cliches = [c for c in CLICHES if c in lower]
    # Fact lists ("- Dato: …") repeat their labels by design; only running text counts as repetitive.
    starts = [" ".join(s.split()[:3]).lower() for s in sentences(draft["body"]) if not s.startswith("- ")]
    limit = 3 if content_type == "event_article" else 4
    repeated = sorted({s for s in starts if starts.count(s) >= limit and len(s.split()) == 3})
    add("repetitive_language", not cliches and not repeated,
        f"clichés {cliches}, repeated openings {repeated}",
        f"Replace clichés {cliches} with concrete facts and vary the sentence openings {repeated}",
        warn=len(cliches) <= 1 and not repeated)
    supported_popularity = any(k.endswith(":sold_out") for k in facts)
    popularity = [p for p in POPULARITY if re.search(rf"\b{re.escape(p)}", lower)]
    if supported_popularity:
        popularity = [p for p in popularity if p not in ("udsolgt", "sold out")]
    add("popularity_claims", not popularity, f"popularity wording {popularity}",
        f"Remove {popularity}: no verified source supports popularity or sell-out claims")
    process = [p for p in PROCESS_WORDS if p in lower]
    add("process_language", not process, f"process wording {process}",
        f"Write the facts directly; remove {process}")
    words = len(re.findall(r"\w+", draft["introduction"] + " " + draft["body"]))
    minimum = 120 if content_type == "event_article" else 20 * max(1, len(events))
    answers = {"when": bool(DATE_PHRASE.search(text)), "where": bool(expected) and not missing,
               "what": bool(draft["headline"].strip())}
    add("editorial_value", words >= minimum and len(draft["sections"]) >= 2 and all(answers.values()),
        f"{words} words, {len(draft['sections'])} sections, answers {answers}",
        f"Give readers more concrete value: at least {minimum} words, two sections, and clear what/where/when")
    from ..intelligence.production import quote_problems
    quotes = quote_problems(draft, excerpts or {})
    add("fabricated_quotes", not quotes, "; ".join(quotes) if quotes else "no quotes, or every quote is verbatim from "
        "a stored source", "Remove the quotes or cite them verbatim from a stored source excerpt; never invent quotes "
        "or expert statements")
    return checks


def verdict_from_checks(checks: list[dict]) -> tuple[str, list[dict]]:
    failed = [c for c in checks if c["status"] == "fail"]
    feedback = [{"check": c["check"], "problem": c["detail"], "fix": c["fix"]} for c in failed]
    return ("approve" if not failed else "revise"), feedback


# -- SEO and GEO -------------------------------------------------------------------------------------------------

def seo_analysis(draft: dict, *, entity: str, related: list[dict]) -> tuple[str, list[dict], dict]:
    findings = []
    headline = draft["headline"]

    def note(name: str, ok: bool, detail: str, severity: str = "minor") -> None:
        findings.append({"check": name, "ok": ok, "detail": detail, "severity": "none" if ok else severity})

    note("headline_length", 30 <= len(headline) <= 75, f"{len(headline)} characters (30–75 recommended)")
    note("headline_entity", normalize_text(entity) in normalize_text(headline) if entity else True,
         f"main entity '{entity}' in headline", "major")
    description = draft["introduction"]
    if len(description) > 158:
        description = description[:155].rsplit(" ", 1)[0] + "…"
    note("meta_description", 70 <= len(description) <= 160, f"{len(description)} characters (70–160 recommended)")
    note("structure", len(draft["sections"]) >= 2, f"{len(draft['sections'])} sections with headings")
    intent = "event information (when, where, tickets)" if draft["event_ids"] else "informational"
    links = [{"content_id": r["content_id"], "headline": r["headline"], "reason": r["reason"]} for r in related[:5]]
    note("internal_links", True, f"{len(links)} internal link candidate(s)")
    major = [f for f in findings if f["severity"] == "major"]
    proposed = {"meta_title": headline[:60], "meta_description": description, "slug": slugify(headline),
                "search_intent": intent, "primary_query": entity, "internal_links": links}
    return ("revise" if major else "advisory"), findings, proposed


def geo_analysis(draft: dict, *, events: dict[str, dict], venues: dict[str, dict],
                 facts: dict[str, dict]) -> tuple[str, list[dict], dict]:
    findings = []
    text = f"{draft['headline']}\n{draft['introduction']}\n{draft['body']}".lower()

    def note(name: str, ok: bool, detail: str, severity: str = "minor") -> None:
        findings.append({"check": name, "ok": ok, "detail": detail, "severity": "none" if ok else severity})

    for event in events.values():
        title = event.get("display_title") or event["canonical_title"]
        note(f"entity:{event['event_id']}", title.lower() in text or normalize_text(title) in normalize_text(text),
             f"event named: {title}")
    note("direct_answer_when", bool(DATE_PHRASE.search(text)), "answers when")
    note("direct_answer_where", any((e.get("venue_name") or "").lower() in text for e in events.values()),
         "answers where")
    note("source_attribution", bool(draft["source_refs"]), f"{len(draft['source_refs'])} sources attached", "major")
    inconsistent = [c["text"] for c in draft["claims"] if any(f not in facts for f in c.get("facts", []))]
    note("factual_consistency", not inconsistent, f"{len(inconsistent)} claim(s) cite unknown facts", "major")
    structured = []
    for event in events.values():
        eid = event["event_id"]
        venue = venues.get(event.get("venue_id") or "", {})

        def fact(key: str) -> Any:
            return facts.get(f"{eid}:{key}", {}).get("value")

        start = fact("date")
        if fact("time") and start:
            start = f"{start}T{fact('time')}"
        item = {"@context": "https://schema.org", "@type": "Event", "name": fact("title"), "startDate": start,
                "eventStatus": "https://schema.org/EventCancelled" if fact("status") == "cancelled"
                else "https://schema.org/EventScheduled",
                "location": {"@type": "Place", "name": fact("venue"),
                             "address": {"@type": "PostalAddress", "streetAddress": fact("address"),
                                         "addressLocality": fact("city"),
                                         "postalCode": venue.get("postal_code"), "addressCountry": "DK"}},
                "url": fact("official_url")}
        structured.append(item)
    major = [f for f in findings if f["severity"] == "major"]
    proposed = {"entities": [{"type": "Event", "name": e.get("display_title") or e["canonical_title"]}
                             for e in events.values()]
                + [{"type": "Place", "name": v.get("name")} for v in venues.values()],
                "faq": [{"question": "Hvornår?", "answer_from": "introduction"},
                        {"question": "Hvor?", "answer_from": "section:Hvor"}],
                "structured_data": structured}
    return ("revise" if major else "advisory"), findings, proposed
