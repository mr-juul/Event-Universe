"""Article production engine: the structure around a draft (underrubrik, fact box, SEO fields, alt texts), the
rules for quotes, and the revision record (comments, revision reasons and source changes).

The text itself is written by the Journalist agent (deterministic composer now, AI later). Everything here is bound
to documented facts: a fact box only shows *confirmed* dossier facts, a quote is only allowed when a stored source
excerpt contains it verbatim, and nothing is generated from probability."""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter

from .. import audit
from ..db import iso, transaction, utc_now
from ..normalize import normalize_text

QUOTE = re.compile(r"[„“\"»]([^„“”\"«»\n]{12,300})[”\"«“]")
GENERIC_AI = ("i hjertet af", "en verden af", "dyk ned i", "uanset om du er", "noget for enhver smag",
              "en sand perle", "skjult perle", "lad dig forføre", "det er ingen hemmelighed", "når alt kommer til alt")
SUPERLATIVES = ("bedste", "største", "vildeste", "mest unikke", "absolut", "fantastisk", "fantastiske", "eneste")
STOP = {"og", "i", "på", "til", "med", "for", "af", "de", "det", "en", "et", "der", "som", "er", "den"}


def subheadline(content_type: str, dossiers: list[dict], theme: str = "") -> str:
    """Underrubrik from confirmed facts only; generic and number-free when nothing is confirmed."""
    if not dossiers:
        return ""
    if content_type == "event_article":
        d = dossiers[0]
        venue = d["facts"]["venue"]["value"] if d["facts"]["venue"]["status"] == "confirmed" else None
        city = d["identity"].get("city")
        place = venue or ""
        if venue and city and normalize_text(city) not in normalize_text(venue):
            place = f"{venue} i {city}"
        return f"Om eventet, dato og billetter{f' – {place}' if place else ''}"
    places = sorted({d["facts"]["venue"]["value"] for d in dossiers if d["facts"]["venue"]["status"] == "confirmed"})
    lead = theme or "Programmet"
    if len(places) == 1:
        return f"{lead}: alle arrangementer på {places[0]} med tid og sted"
    return f"{lead}: arrangementerne med tid og sted, dag for dag"


def fact_box(dossiers: list[dict]) -> dict:
    """Rows of confirmed facts with their fact ids and sources; unconfirmed facts are left out, never guessed."""
    rows = []
    for d in dossiers:
        eid, facts = d["event_id"], d["facts"]
        title = d["identity"]["title"]
        for field in ("date", "time", "venue", "address"):
            fact = facts[field]
            if fact["status"] == "confirmed" and fact["value"] not in (None, ""):
                value = str(fact["value"])
                if field == "date" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    from ..agents.editorial import da_date
                    from datetime import date as _date
                    value = da_date(_date.fromisoformat(value), year=True)
                rows.append({"event": title if len(dossiers) > 1 else "", "label": fact["label"],
                             "value": value, "fact": f"{eid}:{field}", "sources": fact["sources"]})
    omitted = sorted({f["label"] for d in dossiers for f in d["facts"].values()
                      if f["status"] in ("partial", "unknown", "conflicting", "stale")})
    return {"title": "Fakta", "rows": rows[:24], "omitted": omitted,
            "note": "Kun bekræftede oplysninger vises; øvrige fremgår af arrangørens side."} if rows else {}


def quote_problems(draft: dict, excerpts: dict[str, str]) -> list[str]:
    """Quotes must be verbatim from a stored source excerpt; invented quotes or expert statements fail."""
    corpus = {ref: normalize_text(text) for ref, text in excerpts.items() if text}
    problems = []
    for section in draft.get("sections", []):
        if not section.get("quote"):
            continue
        ref = section.get("source_ref")
        if not ref or ref not in corpus or normalize_text(section["quote"]) not in corpus[ref]:
            problems.append(f"citat uden dokumenteret kilde: “{section['quote'][:80]}”")
    text = f"{draft.get('introduction', '')}\n{draft.get('body', '')}"
    for quoted in QUOTE.findall(text):
        if not any(normalize_text(quoted) in c for c in corpus.values()):
            problems.append(f"citat i brødteksten uden kilde: “{quoted[:80]}”")
    return problems


def language_notes(draft: dict) -> dict:
    """Advisory language analysis for the studio (the mandatory checks stay in the Editor-in-Chief)."""
    text = f"{draft.get('headline', '')}\n{draft.get('introduction', '')}\n{draft.get('body', '')}".lower()
    words = [w for w in normalize_text(text).split() if w not in STOP and len(w) > 3]
    repeats = [w for w, n in Counter(words).most_common(5) if n >= 5]
    return {"generic_phrases": [p for p in GENERIC_AI if p in text],
            "superlatives": [s for s in SUPERLATIVES if re.search(rf"\b{s}\b", text)],
            "repeated_words": repeats, "words": len(words)}


def seo_proposal(draft: dict, *, entity: str = "") -> dict:
    """SEO title (≤ 60) and meta description (≤ 155) from the draft's own words; flags keyword stuffing."""
    title = draft["headline"] if len(draft["headline"]) <= 60 else draft["headline"][:57].rsplit(" ", 1)[0] + "…"
    intro = " ".join(draft.get("introduction", "").split())
    meta = intro if len(intro) <= 155 else intro[:152].rsplit(" ", 1)[0] + "…"
    tokens = [t for t in normalize_text(f"{title} {meta}").split() if t not in STOP and len(t) > 3]
    stuffed = [t for t, n in Counter(tokens).items() if n >= 3]
    return {"seo_title": title, "meta_description": meta, "keyword_stuffing": stuffed, "entity": entity}


def alt_text(event_title: str, venue: str | None) -> str:
    return f"Billede til {event_title}" + (f" på {venue}" if venue else "")


def add_comment(conn: sqlite3.Connection, content_id: str, *, author: str, body: str, kind: str = "comment",
                revision: int | None = None, now=None) -> int:
    if not body.strip():
        raise ValueError("a comment needs text")
    now = now or utc_now()
    with transaction(conn):
        cursor = conn.execute("INSERT INTO content_comments(content_id, revision, kind, author, body, created_at) VALUES "
                              "(?, ?, ?, ?, ?, ?)", (content_id, revision, kind, author, body.strip()[:4000], iso(now)))
        audit.record(conn, author, f"content.{kind}", "content", content_id, {"revision": revision}, now)
    return cursor.lastrowid


def revision_history(conn: sqlite3.Connection, content_id: str) -> list[dict]:
    """Every revision with its reason, generation, author, source changes and the comments on it. Nothing is lost."""
    revisions = [dict(r) for r in conn.execute(
        "SELECT revision, headline, change_note, generation, author_agent, source_refs_json, created_at FROM "
        "content_revisions WHERE content_id = ? ORDER BY revision", (content_id,))]
    comments = [dict(r) for r in conn.execute("SELECT * FROM content_comments WHERE content_id = ? ORDER BY comment_id",
                                              (content_id,))]
    decisions = [dict(r) for r in conn.execute("SELECT revision, status, mode, actor, reasons_json, decided_at FROM "
                                               "editorial_decisions WHERE content_id = ? ORDER BY decision_id",
                                               (content_id,))]
    previous: set[str] = set()
    out = []
    for r in revisions:
        refs = set(json.loads(r.pop("source_refs_json")))
        r["sources_added"] = sorted(refs - previous)
        r["sources_removed"] = sorted(previous - refs) if r["revision"] > 1 else []
        r["comments"] = [c for c in comments if c["revision"] == r["revision"]]
        r["decisions"] = [{**d, "reasons": json.loads(d.pop("reasons_json"))} for d in decisions
                          if d["revision"] == r["revision"]]
        previous = refs
        out.append(r)
    general = [c for c in comments if c["revision"] is None]
    if general and out:
        out[-1]["comments"] = general + out[-1]["comments"]
    return out


def word_count(text: str) -> int:
    return len(re.findall(r"\w+", text))
