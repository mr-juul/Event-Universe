"""Agent implementations. Each agent sees the system only through its ToolBox and (optionally) an AI provider via
its context. Deterministic logic is used wherever it is sufficient; AI is used only when a provider is configured
and the agent's definition allows it, and AI output is always validated and checked like any other draft."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable
from urllib.parse import urlsplit

from ..normalize import normalize_text
from .editorial import (DRAFT_SCHEMA, FEATURE_MIN_CHARS, MONTHS_DA, RECOMMENDATION_TO_TYPE, about_sentences, compose,
                        draft_from_ai, fact_bundle, feature_material, score_event, verdict_from_checks)
from .providers import LimitReached, ProviderManager, ProviderRequest, ProviderUnavailable, ProviderFailed
from .registry import AgentDefinition
from .research import (CANCEL_WORDS, SOLD_OUT_WORDS, contains_date, contains_time, json_ld_events, near_title,
                       stated_start_time, ticket_links, title_coverage)
from .schema import validate
from .tools import ToolBox, ToolError

RESELLERS = ("ticketmaster", "billetlugen", "billetto", "ticketportal", "eventim", "tix.dk", "ticketco", "ticmate")
OFFICIAL_KINDS = ("venue", "organizer", "ticketing", "government")


@dataclass
class AgentContext:
    definition: AgentDefinition
    task: dict
    tools: ToolBox
    manager: ProviderManager
    now: datetime
    run_id: str
    approved_over_limit: bool = False
    ai_calls: int = 0
    usage: dict = field(default_factory=lambda: {"requests": 0, "input_tokens": 0, "output_tokens": 0,
                                                 "usage_units": 0.0})
    decisions: list[str] = field(default_factory=list)
    output_refs: list[str] = field(default_factory=list)
    model: str | None = None
    owner_ai: bool = False  # the owner switched this agent to AI in the Control Center

    @property
    def input(self) -> dict:
        return self.task["input"]

    def tool(self, name: str, **args: Any) -> Any:
        return self.tools(name, **args)

    @property
    def use_ai(self) -> bool:
        """AI is used only when the definition allows it and a real provider is configured.
        A configured but unavailable provider makes ai() raise, so the task waits instead of faking output."""
        if self.definition.execution == "deterministic":
            return False
        if self.manager.deterministic:
            if self.definition.execution == "ai_required":
                raise ProviderUnavailable("this agent requires an AI provider; none is configured")
            return False
        return True

    def ai(self, task: str, data: dict, schema: dict) -> dict:
        if self.ai_calls >= self.definition.limits["max_ai_calls"]:
            raise LimitReached(f"{self.definition.agent_id} reached its AI call limit")
        request = ProviderRequest(self.definition.agent_id, self.definition.version, self.definition.instructions,
                                  task, data, schema, self.definition.provider.get("model"),
                                  self.definition.provider.get("max_ai_credits"))
        response, reused = self.manager.call(request, task_id=self.task["task_id"], run_id=self.run_id,
                                             workflow_id=self.task["workflow_id"],
                                             override_workflow_limits=self.approved_over_limit)
        self.ai_calls += 1
        self.model = response.model or self.manager.provider.model
        if not reused:
            self.usage["requests"] += response.requests
            self.usage["input_tokens"] += response.input_tokens or 0
            self.usage["output_tokens"] += response.output_tokens or 0
            self.usage["usage_units"] += response.usage_units or 0
        errors = validate(response.output, schema)
        if errors:
            raise ProviderFailed(f"model output violates the schema: {errors[:3]}")
        return response.output

    def decide(self, text: str) -> None:
        self.decisions.append(text)

    def try_ai(self, task: str, data: dict, schema: dict) -> dict | None:
        """AI when the owner switched it on for this agent and it is available; None means "use the rules". An
        optional AI step never blocks the agent: budget, limits or a bad answer fall back to the rules."""
        try:
            if not self.use_ai:
                return None
            return self.ai(task, data, schema)
        except (ProviderUnavailable, LimitReached, ProviderFailed) as exc:
            if self.definition.execution == "ai_required":
                raise
            self.decide(f"AI ikke brugt ({str(exc)[:120]}); reglerne bruges")
            return None


# -- Event Research ------------------------------------------------------------------------------------------

def _source_kind(record: dict) -> str:
    if record["kind"] in OFFICIAL_KINDS:
        return "official"
    if record["kind"] == "aggregator":
        return "unverified"
    return "secondary"


def _page_kind(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return "secondary" if any(r in host for r in RESELLERS) else "official"


PAGE_CHECK_SCHEMA = {"type": "object", "required": ["title_quote", "date_quote"],
                     "properties": {"title_quote": {"type": "string"}, "date_quote": {"type": "string"}}}


def _ai_page_check(ctx: AgentContext, title: str, start: date, text: str) -> dict[str, str]:
    """AI looks for the event's title and date on its official page where the rules could not (other wording, other
    date formats). It must quote the page; a quote that is not literally on the page is ignored."""
    out = ctx.try_ai("Find eventets titel og dato på siden. Svar med et ordret citat fra sidens tekst for hver "
                     "(højst 150 tegn), eller en tom streng hvis det ikke står der. Datoen skal være netop denne dato.",
                     {"event_title": title, "event_date": start.isoformat(), "page_text": text[:5000]},
                     PAGE_CHECK_SCHEMA)
    page = " ".join(text.split()).casefold()
    found = {}
    for key, field_name in (("title", "title_quote"), ("date", "date_quote")):
        quote = " ".join(str((out or {}).get(field_name) or "").split())
        if len(quote) >= 4 and quote.casefold() in page and (key != "date" or str(start.day) in quote):
            found[key] = quote
    return found


def research_event(ctx: AgentContext, event_id: str, *, ttl_days: int) -> tuple[str, str, list, bool]:
    event = ctx.tool("event.get", event_id=event_id)
    existing = None if ctx.input.get("force") else ctx.tool("research.find", subject_key=f"event:{event_id}",
                                                            newer_than=event["updated_at"])
    if existing:
        ctx.decide(f"reused research {existing['research_id']} for {event_id}")
        return existing["research_id"], existing["findings"][0]["verification"], [], True
    title = event.get("display_title") or event["canonical_title"]
    start = date.fromisoformat(event["start_date"])
    timed = event.get("time_precision") != "date" and "T" in event["start_datetime"]
    hhmm = event["start_datetime"][11:16] if timed else None
    sources: list[dict] = []
    facts: dict[str, dict] = {}
    claims: list[dict] = []
    findings: list[dict] = []

    def confirm(key: str, value: Any, ref: str, basis: str) -> None:
        fact = facts.setdefault(key, {"value": value, "sources": [], "basis": []})
        if fact["value"] == value and ref not in fact["sources"]:
            fact["sources"].append(ref)
            fact["basis"].append(basis)

    for index, record in enumerate(ctx.tool("event.sources", event_id=event_id), start=1):
        ref, kind = f"r{index}", _source_kind(record)
        fields = record["fields"]
        sources.append({"ref": ref, "url": record.get("source_url") or fields.get("official_event_url"),
                        "title": record.get("source_title"), "publisher": record["source_id"], "kind": kind,
                        "observed_at": record["last_seen_at"], "excerpt": f"listing by {record['source_id']}"})
        reported = {"title": record.get("source_title"), "date": (fields.get("start_datetime") or "")[:10],
                    "time": (fields.get("start_datetime") or "")[11:16] if fields.get("time_precision") != "date"
                    and "T" in (fields.get("start_datetime") or "") else None,
                    "venue": fields.get("venue_name"), "official_url": fields.get("official_event_url"),
                    "ticket_url": fields.get("ticket_url")}
        for key, value in reported.items():
            if not value:
                continue
            canonical = {"title": title, "date": event["start_date"], "time": hhmm, "venue": event.get("venue_name"),
                         "official_url": event.get("official_event_url"), "ticket_url": event.get("ticket_url")}[key]
            if kind == "official" and (value == canonical or key == "title"):
                confirm(key, canonical if key != "title" else title, ref,
                        f"listed by official source {record['source_id']}"
                        + (f" as '{value}'" if key == "title" and value != title else ""))
            else:
                claims.append({"field": key, "value": value, "sources": [ref],
                               "reason": f"reported by {kind} source {record['source_id']}"})
    url = event.get("official_event_url")
    page_status = "no official URL"
    if url:
        try:
            page = ctx.tool("web.read_page", url=url)
        except ToolError as exc:
            page_status = f"page unavailable: {exc}"
        else:
            ref, kind = "p1", _page_kind(page["final_url"])
            text = f"{page['title']}\n{page['text']}"
            sources.append({"ref": ref, "url": page["final_url"], "title": page["title"],
                            "publisher": urlsplit(page["final_url"]).hostname, "kind": kind,
                            "observed_at": page["fetched_at"], "content_hash": page["content_hash"],
                            "excerpt": page["text"][:600]})
            coverage = title_coverage(title, text)
            ld = json_ld_events(page["json_ld"])
            ld_dates = {str(e.get("startDate") or "")[:10] for e in ld if e.get("startDate")}
            checks = {"title": coverage >= 0.6, "date": contains_date(text, start) or start.isoformat() in ld_dates,
                      "time": bool(hhmm) and (contains_time(text, hhmm) or any(
                          str(e.get("startDate") or "")[11:16] == hhmm for e in ld)),
                      "venue": bool(event.get("venue_name")) and title_coverage(event["venue_name"], text) >= 0.6}
            values = {"title": title, "date": event["start_date"], "time": hhmm, "venue": event.get("venue_name")}
            for key, ok in checks.items():
                if ok and kind == "official":
                    confirm(key, values[key], ref, "stated on the official event page")
                elif ok:
                    claims.append({"field": key, "value": values[key], "sources": [ref],
                                   "reason": "stated on a ticket reseller page"})
            if ctx.owner_ai and kind == "official" and not (checks["title"] and checks["date"]):
                for key, quote in _ai_page_check(ctx, title, start, page["text"]).items():
                    if not checks.get(key):
                        confirm(key, values[key], ref, f"AI read the official page: “{quote[:120]}”")
            if kind == "official":
                confirm("official_url", url, ref, "official event page reachable")
                stated = stated_start_time(page["text"]) if not hhmm and checks["date"] else None
                if stated:
                    confirm("time", stated, ref, "start time stated on the official event page")
            # Only structured data or the page's own title count: listing widgets on event pages put other
            # events' status labels next to this title (seen on real VEGA pages).
            own_title = f"{page['title']} {page['meta'].get('og:title', '')}"
            cancelled = near_title(own_title, title, CANCEL_WORDS, venue=event.get("venue_name")) or [
                e for e in ld if "Cancelled" in e["eventStatus"] or "Postponed" in e["eventStatus"]]
            sold_out = near_title(own_title, title, SOLD_OUT_WORDS, venue=event.get("venue_name"))
            tickets = ticket_links(page["links"], title)
            if sold_out:
                claims.append({"field": "sold_out", "value": True, "sources": [ref],
                               "reason": "the page mentions sold out near the title; not confirmed for this date"})
            if ld_dates and start.isoformat() not in ld_dates:
                findings.append({"kind": "date_conflict", "page_dates": sorted(ld_dates)[:10],
                                 "event_date": event["start_date"]})
            findings.append({"kind": "page_media", "page": page["final_url"], "meta_image": page["meta"].get("og:image"),
                             "json_ld_images": [e["image"] for e in ld if e.get("image")],
                             "images": page["images"][:8], "license_links": page["license_links"],
                             "json_ld": [i for i in page["json_ld"] if "ImageObject" in str(i.get("@type"))][:5]})
            if kind == "official" and checks["title"]:
                # The organiser's own description of the event: the material for an article and the event page.
                candidates = [page["text"], page["meta"].get("og:description", ""), page["meta"].get("description", "")]
                candidates += [str(i.get("description") or "") for i in page["json_ld"] if isinstance(i, dict)]
                about = max((about_sentences(t) for t in candidates), key=lambda s: len(" ".join(s)))
                if about:
                    findings.append({"kind": "organiser_text", "page": page["final_url"], "text": " ".join(about)})
            page_status = f"read ({kind}); title coverage {coverage:.0%}; checks {checks}"
            if cancelled and event["event_status"] != "cancelled":
                result = ctx.tool("event.propose_update", event_id=event_id, field="event_status", value="cancelled",
                                  reason=f"official page indicates cancellation/postponement near the title ({url})")
                if result["created"]:
                    ctx.decide(f"proposed cancellation for {event_id}")
            if tickets and kind == "official" and not event.get("ticket_url"):
                confirm("ticket_url", tickets[0], ref, "ticket link on the official event page")
                ctx.tool("event.propose_update", event_id=event_id, field="ticket_url", value=tickets[0],
                         reason=f"ticket link found on the official event page {url}")
    if "title" in facts and "date" in facts:
        verification = "verified"
    elif "title" in facts or "date" in facts:
        verification = "partially_verified"
    else:
        verification = "unverified"
    if any(f["kind"] == "date_conflict" for f in findings):
        verification = "conflict"
    if event.get("venue_name") and "venue" not in facts:
        claims.append({"field": "venue", "value": event["venue_name"], "sources": [s["ref"] for s in sources][:1],
                       "reason": "venue not confirmed by an official source"})
    for fact in facts.values():
        fact["basis"] = "; ".join(fact["basis"])
    # A secondary report of a value an official source already confirmed adds nothing to review.
    claims = [c for c in claims if not (c["field"] in facts and facts[c["field"]]["value"] == c["value"])]
    findings.insert(0, {"verification": verification, "page": page_status,
                        "official_sources": sum(s["kind"] == "official" for s in sources)})
    confidence = {"verified": 0.9, "partially_verified": 0.6, "unverified": 0.3, "conflict": 0.2}[verification]
    research_id = ctx.tool(
        "research.store", ttl_days=ttl_days, subject_key=f"event:{event_id}", subject=title,
        related_event_ids=[event_id],
        questions=["Is the title correct?", "Is the date and time correct?", "Is the venue correct?",
                   "Is the event cancelled or changed?", "Where are official and ticket pages?"],
        findings=findings, verified_facts=facts, unverified_claims=claims, confidence=confidence, sources=sources)
    host = urlsplit(url).hostname if url else None
    if host:
        ctx.tool("knowledge.write", kind="source_reliability", subject_key=f"host:{host}",
                 content={"host": host, "last_result": page_status[:200], "verification": verification},
                 ttl_days=90, sources=[research_id])
    return research_id, verification, [], False


def event_research(ctx: AgentContext) -> dict:
    ttl = int(ctx.input.get("ttl_days", 7))
    research_ids, verification, reused = [], {}, []
    for event_id in ctx.input["event_ids"]:
        research_id, status, _, was_reused = research_event(ctx, event_id, ttl_days=ttl)
        research_ids.append(research_id)
        verification[event_id] = status
        if was_reused:
            reused.append(research_id)
        ctx.output_refs.append(f"research:{research_id}")
    return {"research_ids": research_ids, "verification": verification, "reused": reused}


# -- Enrichment ----------------------------------------------------------------------------------------------

CATEGORY_WORDS = {
    "sport": ("fodbold", "håndbold", "basketball", "superliga", "landskamp", " fc", "f.c.", " if", "boldklub"),
    "music": ("koncert", "concert", "julekoncert", "dj", "live", "tour", "orkester", "kor "),
    "stage": ("teater", "forestilling", "musical", "opera", "ballet", "comedy", "standup", "stand-up", "revy"),
    "market": ("julemarked", "marked", "loppemarked"),
    "film": ("film", "cph:dox", "festival for film", "biograf"),
    "exhibition": ("udstilling", "museum", "kunst"),
}


def infer_category(title: str, venue: str | None) -> tuple[str | None, str]:
    text = f" {title.lower()} "
    for category, words in CATEGORY_WORDS.items():
        hit = next((w for w in words if w in text), None)
        if hit:
            return category, f"title contains '{hit.strip()}'"
    if venue and any(v in venue.lower() for v in ("vega", "loppen", "pumpehuset", "rust", "stengade", "amager bio",
                                                   "ideal bar", "alice", "huset", "royal arena")):
        return "music", f"venue {venue} is a music venue"
    return None, "no category signal"


def performers_from_title(title: str, category: str | None, venue: str | None = None) -> list[str]:
    if venue:  # "Gilla Band på Loppen" -> "Gilla Band"
        title = re.sub(rf"\s+(på|i|at)\s+{re.escape(venue)}\s*$", "", title, flags=re.IGNORECASE)
    if category == "sport":
        parts = re.split(r"\s+[–-]\s+|(?<=\w)-(?=[A-ZÆØÅ])", re.sub(r"^[^:]+:\s*", "", title))
        return [p.strip() for p in parts if len(p.strip()) > 2][:2]
    base = re.split(r"\s+[–-]\s+|:", title)[0]
    parts = re.split(r"\s+\+\s+|\s+&\s+|\s+feat\.?\s+|\s+support:?\s+", base, flags=re.IGNORECASE)
    return [p.strip() for p in parts if len(p.strip()) > 1][:4]


EVENT_TEXT_SCHEMA = {"type": "object", "required": ["text"], "properties": {"text": {"type": "string"}}}


def event_enrichment(ctx: AgentContext) -> dict:
    event_id = ctx.input["event_id"]
    event = ctx.tool("event.get", event_id=event_id)
    research = ctx.tool("research.find", subject_key=f"event:{event_id}")
    text = _event_text(ctx, event, research)
    title = event.get("display_title") or event["canonical_title"]
    category, basis = infer_category(title, event.get("venue_name"))
    performers = performers_from_title(title, category, event.get("venue_name"))
    at_venue = ctx.tool("event.list_upcoming", days=120, venue_id=event["venue_id"], limit=1000) \
        if event.get("venue_id") else []
    same_venue = [e["event_id"] for e in at_venue if e["event_id"] != event_id]
    keys = {normalize_text(p) for p in performers if len(normalize_text(p)) > 3}
    candidates = ctx.tool("event.list_upcoming", days=120, title_contains=sorted(keys), limit=1000) if keys else []
    same_performer = [e["event_id"] for e in candidates if e["event_id"] != event_id and any(
        k in normalize_text(e.get("display_title") or e["canonical_title"]) for k in keys)]
    provenance = [research["research_id"]] if research else []
    enrichment = {"category": category, "category_basis": basis, "performers": performers,
                  "performers_basis": "inference from the title", "same_venue_upcoming": len(same_venue),
                  "related_event_ids": sorted(set(same_performer))[:20]}
    ctx.tool("knowledge.write", kind="event_relation", subject_key=f"event:{event_id}", content=enrichment,
             ttl_days=30, sources=provenance)
    if event.get("venue_id"):
        venue = ctx.tool("venue.get", venue_id=event["venue_id"])
        ctx.tool("knowledge.write", kind="venue", subject_key=f"venue:{venue['venue_id']}",
                 content={"name": venue["name"], "city": venue["city"], "address": venue["address"],
                          "coordinate_status": venue["coordinate_status"], "upcoming_events": len(same_venue) + 1},
                 ttl_days=7, sources=[f"venue:{venue['venue_id']}"])
    proposals = []
    if category and not event.get("category") and basis.startswith("title"):
        result = ctx.tool("event.propose_update", event_id=event_id, field="category", value=category,
                          reason=f"category inferred because the {basis}")
        proposals.append({"field": "category", "value": category, "created": result["created"]})
    ctx.output_refs.append(f"knowledge:event:{event_id}")
    return {"event_id": event_id, "enrichment": enrichment, "proposals": proposals, "text": text}


def _event_text(ctx: AgentContext, event: dict, research: dict | None = None) -> str | None:
    """The event page's text. With AI: a short Danish text in the house style from the event's own data and the
    organiser's description. Without AI: the organiser's own description read from the official page."""
    if event["event_status"] == "cancelled":
        return None
    organiser = " ".join(feature_material(event, research))
    if not ctx.use_ai:
        if len(organiser) < 80 or (event.get("description") or "").strip():
            return None  # the page already shows the listing's own description
        ctx.tool("event.write_text", event_id=event["event_id"], text=organiser, generation="rules")
        return organiser
    facts = {k: event.get(k) for k in ("canonical_title", "display_title", "start_datetime", "end_datetime",
                                        "time_precision", "venue_name", "city", "category", "organizer_name",
                                        "description", "price_text")}
    facts["organiser_description"] = organiser
    out = ctx.try_ai("Skriv 2-3 sætninger (højst 420 tegn) på dansk, der præsenterer eventet for en besøgende, i "
                     "samme nøgterne stil som det gamle eventcph.dk: først hvem, hvor og hvornår (fx 'Ideal Bar har "
                     "programsat Junior Brown onsdag 9. december 2026.'), derefter hvad eventet er ud fra "
                     "arrangørens egen beskrivelse. Brug KUN de givne oplysninger. Ingen opfundne detaljer, ingen "
                     "priser medmindre de står i data, ingen klichéer eller superlativer om popularitet.", facts,
                     EVENT_TEXT_SCHEMA)
    if not out or not str(out.get("text", "")).strip():
        if len(organiser) >= 80 and not (event.get("description") or "").strip():
            ctx.tool("event.write_text", event_id=event["event_id"], text=organiser, generation="rules")
            return organiser
        return None
    text = " ".join(str(out["text"]).split())[:600]
    ctx.tool("event.write_text", event_id=event["event_id"], text=text, model=ctx.model or "")
    return text


# -- Editorial Director ------------------------------------------------------------------------------------------

def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _selected_this_week(ctx: AgentContext) -> int:
    since = (ctx.now - timedelta(days=7)).isoformat(timespec="seconds")
    return len(ctx.tool("opportunity.list", status="selected", since=since)) + \
        len(ctx.tool("opportunity.list", status="covered", since=since))


def assess_event(ctx: AgentContext) -> list[dict]:
    event_id = ctx.input["event_id"]
    event = ctx.tool("event.get", event_id=event_id)
    research = ctx.tool("research.find", subject_key=f"event:{event_id}")
    coverage = ctx.tool("content.coverage", event_ids=[event_id])
    cluster = next((o for o in coverage["opportunities"].get(event_id, [])
                    if o["recommendation"] != "individual_article" and o["status"] in ("selected", "covered")), None)
    title_key = normalize_text(event.get("display_title") or event["canonical_title"])
    same_title = [e for e in ctx.tool("event.list_upcoming", days=365, title_key=title_key, limit=1000)
                  if normalize_text(e.get("display_title") or e["canonical_title"]) == title_key]
    start = date.fromisoformat(event["start_date"])
    if cluster is None and start.weekday() >= 4:
        friday = start - timedelta(days=start.weekday() - 4)
        nearby = ctx.tool("event.list_upcoming", days=365, start_from=friday.isoformat(),
                          start_to=(friday + timedelta(days=2)).isoformat(), limit=1000)
        weekend = [e for e in nearby if e["event_id"] != event_id and e["site_links"]]
        if len(weekend) >= 2:
            cluster = {"recommendation": "weekend_guide", "title": f"weekend {friday.isoformat()}",
                       "standout_allowed": True}
    relation = ctx.tool("knowledge.read", kind="event_relation", subject_key=f"event:{event_id}")
    editorial_source = str(event.get("display_title_source") or "").startswith("source:")
    sources = (research or {}).get("sources", [])
    independent = len({s["publisher"] for s in sources if s["kind"] in ("official", "secondary")}) or 1
    site = event.get("site") or {}
    settings = ctx.tool("settings.read")
    common = dict(today=ctx.now.date(), research=research, sources=independent, editorial_source=editorial_source,
                  distance_km=site.get("distance_km"), same_title_dates=len(same_title),
                  covered=bool(coverage["content"].get(event_id)), similar_recent=0)
    score, dims, recommendation, reason = score_event(
        event, **common, in_cluster=f"{cluster['recommendation']} '{cluster['title']}'" if cluster else None)
    if cluster and cluster.get("standout_allowed") and recommendation == "no_article":
        alone = score_event(event, **common, in_cluster=None)
        if alone[2] == "individual_article" and alone[0] >= float(settings["standout_threshold"]):
            score, dims, recommendation = alone[0], alone[1], alone[2]
            reason = f"standout event (score {score}) despite the weekend cluster"
    threshold = float(settings["individual_article_threshold"])
    if recommendation == "individual_article" and score < threshold:
        recommendation, reason = "no_article", f"score {score} is below the threshold {threshold}"
    material = len(" ".join(feature_material(event, research)))
    if recommendation == "individual_article" and material < FEATURE_MIN_CHARS:
        # An article is a real piece about a bigger event; a short listing is served by the event's own page.
        recommendation, reason = "no_article", (f"the organiser's description has {material} usable characters "
                                                f"(an article needs {FEATURE_MIN_CHARS}); the event page covers it")
    record = ctx.tool("opportunity.record", key=f"event:{event_id}", recommendation=recommendation,
                      title=event.get("display_title") or event["canonical_title"], event_ids=[event_id], score=score,
                      dimensions=dims, reasoning=reason + (f"; performers {relation['content']['performers']}"
                                                           if relation else ""))
    status = "declined"
    if recommendation == "individual_article":
        cap = int(settings["max_selected_opportunities_per_week"])
        if _selected_this_week(ctx) >= cap:
            status, reason = "proposed", f"weekly cap of {cap} selected stories reached; kept as proposal"
        else:
            status = "selected"
    if status != "proposed":
        ctx.tool("opportunity.decide", opportunity_id=record["opportunity_id"], status=status, reason=reason)
    ctx.output_refs.append(f"opportunity:{record['opportunity_id']}")
    ctx.decide(f"{event_id}: {recommendation} ({status}) - {reason}")
    return [{"opportunity_id": record["opportunity_id"], "recommendation": recommendation, "status": status,
             "score": score, "reason": reason}]


def select_opportunities(ctx: AgentContext) -> list[dict]:
    candidates = [ctx.tool("opportunity.get", opportunity_id=o) for o in ctx.input.get("opportunity_ids", [])]
    # Stories deferred earlier (weekly cap, research still missing) are reconsidered, never forgotten.
    known = {c["opportunity_id"] for c in candidates}
    candidates += [o for o in ctx.tool("opportunity.list", status="proposed", limit=15)
                   if o["opportunity_id"] not in known and o["recommendation"] != "no_article"]
    today = ctx.now.date().isoformat()
    # Theme articles ("Julemarkeder i København") are the site's real articles: they go before plain roundups.
    candidates = sorted([c for c in candidates if c["status"] == "proposed"],
                        key=lambda c: (c["recommendation"] != "thematic_guide", -c["score"]))
    cap = int(ctx.tool("settings.read")["max_selected_opportunities_per_week"])
    already_selected = _selected_this_week(ctx)
    selected_now: list[dict] = []
    decisions = []
    for position, opp in enumerate(candidates):
        # Each candidate costs two lookups per event plus a decision; what does not fit stays proposed and is
        # reconsidered by the next scan instead of failing the whole selection.
        if ctx.tools.remaining < 2 * len(opp["event_ids"]) + 2:
            ctx.decide(f"{len(candidates) - position} candidate(s) left proposed for the next selection (tool budget)")
            break
        events = [ctx.tool("event.get", event_id=e) for e in opp["event_ids"]]
        if events and all(e["start_date"] < today or e["event_status"] == "cancelled" for e in events):
            ctx.tool("opportunity.decide", opportunity_id=opp["opportunity_id"], status="declined",
                     reason="all events are past or cancelled")
            continue
        verified = 0
        for event_id in opp["event_ids"]:
            research = ctx.tool("research.find", subject_key=f"event:{event_id}")
            if research and research["findings"][0]["verification"] in ("verified", "partially_verified"):
                verified += 1
        share = verified / len(opp["event_ids"]) if opp["event_ids"] else 0
        needed = 1 if opp["recommendation"] == "individual_article" else 2
        overlap = next((s for s in selected_now if len(set(s["event_ids"]) & set(opp["event_ids"]))
                        > 0.5 * min(len(s["event_ids"]), len(opp["event_ids"]))), None)
        if overlap:
            status, reason = "superseded", f"overlaps more than half with '{overlap['title']}'"
        elif verified < needed or share < 0.6:
            # Deferred, not declined: research is still catching up and a later scan may select it.
            status, reason = "proposed", f"deferred: {verified} of {len(opp['event_ids'])} events have verified research"
        elif already_selected + len(selected_now) >= cap:
            status, reason = "proposed", f"weekly cap of {cap} reached"
        else:
            status, reason = "selected", f"score {opp['score']}, {verified} verified events"
            selected_now.append(opp)
        if status != "proposed":
            ctx.tool("opportunity.decide", opportunity_id=opp["opportunity_id"], status=status, reason=reason)
        decisions.append({"opportunity_id": opp["opportunity_id"], "recommendation": opp["recommendation"],
                          "status": status, "score": opp["score"], "reason": reason})
        ctx.decide(f"{opp['title']}: {status} - {reason}")
    return decisions


def editorial_director(ctx: AgentContext) -> dict:
    if ctx.task["task_type"] == "assess_event":
        return {"decisions": assess_event(ctx)}
    return {"decisions": select_opportunities(ctx)}


# -- Trend Intelligence ----------------------------------------------------------------------------------------

# (key, headline theme, words in title or category, minimum events, events in the article)
_THEMES = (
    ("julemarkeder", "Julemarkeder", ("julemarked", "christmas market", "julebasar", "juleby", "julemesse"), 3, 12),
    ("koncerter", "Koncerter", ("koncert", "musik", "pop", "rock", "jazz", "hiphop", "metal", "elektronisk", "soul",
                                "folk", "klassisk", "singer", "indie", "punk", "blues"), 8, 15),
    ("teater", "Teater og forestillinger", ("teater", "forestilling", "musical", "opera", "ballet"), 4, 10),
    ("standup", "Stand-up og comedy", ("stand-up", "standup", "comedy", "komik"), 3, 10),
    ("udstillinger", "Udstillinger", ("udstilling", "fernisering", "exhibition"), 3, 10),
    ("familie", "For børn og familier", ("familie", "børn", "barn", "kids"), 4, 10),
)


def _theme_match(event: dict, words: tuple[str, ...]) -> bool:
    text = normalize_text(f"{event.get('display_title') or event['canonical_title']} {event.get('category') or ''}")
    return any(normalize_text(w) in text for w in words)


def trend_intelligence(ctx: AgentContext) -> dict:
    window = int(ctx.input.get("window_days") or ctx.tool("settings.read")["trend_window_days"])
    events = [e for e in ctx.tool("event.list_upcoming", days=window, limit=5000) if e["site_links"] > 0]
    today = ctx.now.date()
    signals, ids = [], []
    candidates: list[tuple[str, str, str, list[dict], str]] = []

    def propose(key: str, recommendation: str, title: str, members: list[dict], reason: str) -> None:
        if len(members) >= 2:
            candidates.append((key, recommendation, title, members, reason))

    friday = today + timedelta(days=(4 - today.weekday()) % 7)
    weekend = [e for e in events if friday <= date.fromisoformat(e["start_date"]) <= friday + timedelta(days=2)]
    if len(weekend) >= 3:
        propose(f"weekend:{friday.isoformat()}", "weekend_guide", f"Weekenden {friday.isoformat()}", weekend[:12],
                f"{len(weekend)} events between Friday and Sunday")
    monday = _week_start(today) + timedelta(days=7)
    week = [e for e in events if monday <= date.fromisoformat(e["start_date"]) < monday + timedelta(days=7)]
    if len(week) >= 5:
        propose(f"week:{monday.isoformat()}", "weekly_roundup", f"Ugen fra {monday.isoformat()}", week[:15],
                f"{len(week)} events next week")
    by_venue: dict[str, list[dict]] = {}
    for event in events:
        if event.get("venue_id"):
            by_venue.setdefault(event["venue_id"], []).append(event)
    for venue_id, members in sorted(by_venue.items(), key=lambda kv: -len(kv[1]))[:3]:
        if len(members) >= 4:
            name = members[0].get("venue_name") or "venue"
            propose(f"venue:{venue_id}:{_week_start(today).isoformat()}", "venue_feature", name, members[:10],
                    f"{len(members)} upcoming events at {name} within {window} days")
    performers: dict[str, list[dict]] = {}
    relations = {k["subject_key"]: k["content"] for k in ctx.tool(
        "knowledge.read", kind="event_relation", subject_keys=[f"event:{e['event_id']}" for e in events])}
    for event in events:
        relation = relations.get(f"event:{event['event_id']}", {})
        if relation.get("category") == "sport":
            continue  # teams are not artists; matches are covered by guides and roundups
        for performer in relation.get("performers", []):
            if len(performer) > 3:
                performers.setdefault(performer, []).append(event)
    for performer, members in performers.items():
        dates = {m["start_date"] for m in members}
        if len(dates) >= 2:
            propose(f"artist:{normalize_text(performer)}:{_week_start(today).isoformat()}", "artist_feature",
                    performer, members[:10],
                    f"{performer} appears on {len(dates)} dates (counted, not a popularity claim)")
    if today.month in (11, 12):
        seasonal = [e for e in events if re.search(r"\bjul", (e.get("display_title") or e["canonical_title"]).lower())]
        if len(seasonal) >= 3:
            propose(f"theme:jul:{today.year}", "thematic_guide", "Julens arrangementer", seasonal[:12],
                    f"{len(seasonal)} Christmas-themed events in the window (seasonal pattern)")
    # Theme articles like the old site's "Koncerter i København og omegn": several events, one real article.
    for key, title, words, minimum, size in _THEMES:
        members = [e for e in events if _theme_match(e, words)]
        if key == "koncerter":
            month = today if today.day <= 20 else (today.replace(day=1) + timedelta(days=32)).replace(day=1)
            members = [e for e in members if e["start_date"][:7] == month.isoformat()[:7]]
            title = f"Koncerter i {MONTHS_DA[month.month - 1]}"
        if len(members) >= minimum:
            richest = sorted(members, key=lambda e: -len(e.get("long_description") or e.get("description") or ""))
            chosen = sorted(richest[:size], key=lambda e: (e["start_date"], e.get("start_datetime") or ""))
            propose(f"theme:{key}:{today.strftime('%Y-%m')}", "thematic_guide", title, chosen,
                    f"{len(members)} events in the theme '{title}' within {window} days")

    # One coverage lookup for every candidate (was one per candidate), then the strongest candidates are recorded
    # first so a busy period can never exhaust the tool budget before the activity signal and the scan are saved.
    member_ids = sorted({m["event_id"] for c in candidates for m in c[3]})
    coverage = ctx.tool("content.coverage", event_ids=member_ids)["content"] if candidates else {}
    scored = []
    for order, (key, recommendation, title, members, reason) in enumerate(candidates):
        uncovered = sum(1 for m in members if not coverage.get(m["event_id"]))
        days = (min(date.fromisoformat(m["start_date"]) for m in members) - today).days
        dims = {"cluster_size": {"score": round(min(1.0, len(members) / 8), 2), "weight": 0.35,
                                 "reason": f"{len(members)} events counted in the event database"},
                "timeliness": {"score": 1.0 if 2 <= days <= 14 else 0.5 if days < 2 else 0.6, "weight": 0.25,
                               "reason": f"first event in {days} days"},
                "existing_coverage": {"score": round(uncovered / len(members), 2), "weight": 0.25,
                                      "reason": f"{uncovered} of {len(members)} events have no draft"},
                "usefulness": {"score": 0.8, "weight": 0.15, "reason": reason}}
        score = round(sum(d["score"] * d["weight"] for d in dims.values()), 3)
        scored.append((-score, order, key, recommendation, title, members, reason, dims, score))
    scored.sort(key=lambda s: (s[0], s[1]))
    deferred = []
    for _, _, key, recommendation, title, members, reason, dims, score in scored:
        if ctx.tools.remaining <= 2:  # event.activity + knowledge.write
            deferred.append(key)
            continue
        record = ctx.tool("opportunity.record", key=key, recommendation=recommendation, title=title,
                          event_ids=[m["event_id"] for m in members], score=score, dimensions=dims, reasoning=reason)
        ids.append(record["opportunity_id"])
        signals.append({"key": key, "recommendation": recommendation, "events": len(members), "score": score})
    if deferred:
        signals.append({"key": "deferred", "count": len(deferred), "keys": deferred[:20]})
        ctx.decide(f"{len(deferred)} lower-scoring candidate(s) left for the next scan (tool budget)")
    activity = ctx.tool("event.activity", days=7)
    recent = sum(r["created"] for r in activity["recent"])
    previous = sum(r["created"] for r in activity["previous"])
    signals.append({"key": "activity", "recent_new_events": recent, "previous_new_events": previous,
                    "change": recent - previous})
    ctx.tool("knowledge.write", kind="trend", subject_key=f"scan:{today.isoformat()}",
             content={"signals": signals, "window_days": window}, ttl_days=14, sources=["events"])
    ctx.output_refs.extend(f"opportunity:{i}" for i in ids)
    return {"opportunity_ids": ids, "signals": signals}


# -- Journalist ---------------------------------------------------------------------------------------------

# The house style of the old eventcph.dk, which the owner wants on every site.
JOURNALIST_STYLE = (
    "Du skriver for et dansk eventsite i samme stil som det gamle eventcph.dk: nøgternt, konkret og troværdigt, som "
    "en lokal kulturredaktion ('Af redaktionen'). Første sætning giver det vigtigste fakta: hvem, hvor og hvornår "
    "(fx 'VEGA har programsat Chelsea Wolfe i Store VEGA onsdag 25. november 2026.'). Beskriv derefter eventet ud fra "
    "arrangørens egen omtale (feltet 'about') og tilskriv den ('VEGA beskriver koncerten som …'). Afslut med en "
    "praktisk liste med linjer der starter med '- ' (Dato, Tid, Sted, Billetter). Ingen klichéer, ingen superlativer, "
    "ingen påstande om popularitet eller udsolgt, ingen opfundne detaljer, citater eller priser. "
    "content_type 'event_article' er en rigtig artikel om ét større event: 250-450 ord i 3-4 afsnit med "
    "mellemrubrikker; nævn ikke andre events. Guides (alle andre typer) er temaartikler: en indledning på 2-3 "
    "sætninger om temaet og derefter ét afsnit pr. event med overskrift = eventets titel, 1-2 sætninger om eventet "
    "og en kort praktisk liste. Overskrifter skal være naturlige, fx 'Julemarkeder i København' eller "
    "'Chelsea Wolfe i Store VEGA' – ikke datoer i overskriften.")


def journalist(ctx: AgentContext) -> dict:
    content_id = ctx.input["content_id"]
    item = ctx.tool("content.get", content_id=content_id)
    opportunity = ctx.tool("opportunity.get", opportunity_id=ctx.input["opportunity_id"])
    bundles = []
    for event_id in opportunity["event_ids"]:
        event = ctx.tool("event.get", event_id=event_id)
        if event["event_status"] == "cancelled" or event["start_date"] < ctx.now.date().isoformat():
            ctx.decide(f"left out {event_id}: cancelled or past")
            continue
        research = ctx.tool("research.find", subject_key=f"event:{event_id}")
        if research is None or research["findings"][0]["verification"] not in ("verified", "partially_verified"):
            ctx.decide(f"left out {event_id}: no verified research")
            continue
        venue = ctx.tool("venue.get", venue_id=event["venue_id"]) if event.get("venue_id") else None
        bundles.append(fact_bundle(event, research, venue))
    if not bundles:
        raise ToolError("no verified events left to write about")
    feedback = ctx.input.get("feedback", [])
    previous = item["draft"]
    content_type = item["content_type"]
    duplicate = any(f["check"] == "duplicate_content" for f in feedback)
    output = ctx.try_ai(JOURNALIST_STYLE + " Svar som JSON. Angiv fakta-id'er (event_id:nøgle) for hver påstand.",
                        {"content_type": content_type, "language": item["language"], "theme": opportunity["title"],
                         "facts": bundles, "feedback": feedback,
                         "previous_headline": previous["headline"] if previous else None}, DRAFT_SCHEMA)
    if output is not None:
        draft, generation = draft_from_ai(output, bundles), "ai"
    else:
        variant = 1 if duplicate else 0
        draft, generation = compose(content_type, bundles, theme=opportunity["title"], variant=variant), \
            "deterministic"
    if previous:
        draft["image_refs"] = previous["image_refs"]
    # Article structure from the research dossiers: underrubrik and a fact box of confirmed facts only.
    from ..intelligence.production import fact_box, subheadline
    dossiers = ctx.tool("dossier.facts", event_ids=draft["event_ids"])
    theme = opportunity["title"] if content_type != "event_article" and not re.search(r"\d", opportunity["title"]) \
        else ""
    draft["subheadline"] = subheadline(content_type, dossiers, theme)
    draft["fact_box"] = fact_box(dossiers)
    note = "initial draft" if not feedback else "revision addressing: " + ", ".join(f["check"] for f in feedback)
    revision = ctx.tool("draft.write", content_id=content_id, draft=draft, generation=generation, change_note=note)
    ctx.output_refs.append(f"content:{content_id}@{revision}")
    return {"content_id": content_id, "revision": revision, "headline": draft["headline"], "generation": generation}


# -- Image Research ------------------------------------------------------------------------------------------

def _license_name(url: str) -> str:
    match = re.search(r"creativecommons\.org/(licenses|publicdomain)/([a-z-]+)/([\d.]+)?", url)
    if not match:
        return "unknown"
    return "CC0" if match.group(2) == "zero" else f"CC {match.group(2).upper()} {match.group(3) or ''}".strip()


def image_research(ctx: AgentContext) -> dict:
    content_id = ctx.input["content_id"]
    draft = ctx.tool("content.get", content_id=content_id)["draft"]
    images, flags = [], []
    for event_id in draft["event_ids"][:4]:
        event = ctx.tool("event.get", event_id=event_id)
        title_tokens = {t for t in normalize_text(event.get("display_title") or event["canonical_title"]).split()
                        if len(t) >= 4} - set(normalize_text(event.get("venue_name") or "").split())
        research = ctx.tool("research.find", subject_key=f"event:{event_id}")
        media = next((f for f in (research or {}).get("findings", []) if f.get("kind") == "page_media"), None)
        if media is None:
            flags.append({"event_id": event_id, "flag": "no official page media in research"})
            continue
        licensed = {}
        for item in media.get("json_ld", []):
            url = item.get("contentUrl") or item.get("url")
            if isinstance(url, str) and item.get("license"):
                licensed[url] = str(item["license"])
        candidates = []
        if media.get("meta_image"):
            candidates.append((media["meta_image"], "official promotional image (og:image)"))
        candidates += [(u, "image in the event's structured data") for u in media.get("json_ld_images", [])]
        candidates += [(i["url"], f"page image: {i.get('alt') or 'no alt text'}") for i in media.get("images", [])[:4]]
        seen = set()
        for url, why in candidates:
            if not isinstance(url, str) or not url.startswith("https://") or url in seen:
                continue
            seen.add(url)
            unsuitable = re.search(r"logo|icon|sprite|favicon|placeholder|\.svg($|\?)", url.lower())
            label = normalize_text(f"{url} {why}").replace("_", " ")
            unrelated = why.startswith("page image") and title_tokens and not any(
                t in label or t in label.replace(" ", "") for t in title_tokens)
            if unrelated:
                unsuitable, why = True, "page image that appears to belong to other content on the page"
            if url in licensed and "/by-nc" not in licensed[url] and "/by-nd" not in licensed[url]:
                rights, lic, evidence = "licensed", _license_name(licensed[url]) if "creativecommons" in licensed[url] \
                    else licensed[url], f"ImageObject.license in JSON-LD on {media['page']}"
            elif url in licensed:
                rights, lic, evidence = "restricted", licensed[url], f"licence {licensed[url]} forbids commercial/derivative use"
            else:
                rights, lic, evidence = "unknown", None, None
            note = ""
            if rights == "unknown" and media.get("license_links"):
                note = f"page links {media['license_links'][:2]}; not proven to cover this image"
            ctx.tool("image.record", content_id=content_id, event_id=event_id, url=url, source_page=media["page"],
                     origin="official_page", rights_status=rights, license=lic, license_evidence=evidence,
                     attribution=None, suitability=f"unsuitable: {why}" if unsuitable else why, notes=note)
            images.append({"url": url, "event_id": event_id, "rights_status": rights,
                           "attached": rights == "licensed" and not unsuitable})
    usable = [i for i in images if i["attached"]]
    if not usable:
        flags.append({"flag": "no image with documented rights; publish without image or obtain permission"})
    ctx.tool("review.record", content_id=content_id, revision=draft["revision"], verdict="advisory",
             findings=images, feedback=flags, metadata={"image_refs": [{"url": i["url"], "rights_status": "licensed"}
                                                                       for i in usable]})
    return {"content_id": content_id, "images": images, "usable": len(usable), "flags": flags}


# -- SEO / GEO -------------------------------------------------------------------------------------------------

SEO_AI_SCHEMA = {"type": "object", "required": ["meta_title", "meta_description"],
                 "properties": {"meta_title": {"type": "string"}, "meta_description": {"type": "string"}}}


def _analysis_review(ctx: AgentContext, tool_name: str) -> dict:
    content_id = ctx.input["content_id"]
    draft = ctx.tool("content.get", content_id=content_id)["draft"]
    result = ctx.tool(tool_name, content_id=content_id)
    if tool_name == "seo.analyze":
        better = ctx.try_ai("Skriv en dansk SEO-titel (højst 60 tegn) og meta-beskrivelse (120-155 tegn) til "
                            "artiklen. Kun fakta fra teksten; nævn hovedemnet tidligt.",
                            {"headline": draft["headline"], "introduction": draft["introduction"],
                             "primary_query": result["proposed"].get("primary_query")}, SEO_AI_SCHEMA)
        if better and 10 <= len(better["meta_title"]) <= 70 and 70 <= len(better["meta_description"]) <= 170:
            result["proposed"] = {**result["proposed"], "meta_title": better["meta_title"].strip(),
                                  "meta_description": better["meta_description"].strip(), "generation": "ai"}
    feedback = [{"check": f["check"], "problem": f["detail"], "fix": f"Improve {f['check']}"}
                for f in result["findings"] if f["severity"] == "major"]
    ctx.tool("review.record", content_id=content_id, revision=draft["revision"], verdict=result["verdict"],
             findings=result["findings"], feedback=feedback, metadata=result["proposed"])
    return {"content_id": content_id, "verdict": result["verdict"], "findings": result["findings"],
            "proposed": result["proposed"]}


def seo_agent(ctx: AgentContext) -> dict:
    return _analysis_review(ctx, "seo.analyze")


def geo_agent(ctx: AgentContext) -> dict:
    return _analysis_review(ctx, "geo.analyze")


# -- Editor-in-Chief --------------------------------------------------------------------------------------------

EIC_AI_SCHEMA = {"type": "object", "required": ["verdict", "feedback"],
                 "properties": {"verdict": {"type": "string", "enum": ["approve", "revise", "reject"]},
                                "feedback": {"type": "array"},
                                "needs_human_judgement": {"type": "string"}}}


def editor_in_chief(ctx: AgentContext) -> dict:
    content_id = ctx.input["content_id"]
    item = ctx.tool("content.get", content_id=content_id)
    draft = item["draft"]
    if draft["author_agent"] == ctx.definition.agent_id:
        raise ToolError("the Editor-in-Chief cannot review its own draft")
    checks = ctx.tool("editorial.check", content_id=content_id)
    verdict, feedback = verdict_from_checks(checks)
    for review in ctx.tool("content.reviews", content_id=content_id, revision=draft["revision"]):
        if review["kind"] in ("seo", "geo") and review["verdict"] == "revise":
            feedback.extend(review["feedback"])
            verdict = "revise" if verdict == "approve" else verdict
    events = [ctx.tool("event.get", event_id=e) for e in draft["event_ids"]]
    if events and all(e["event_status"] == "cancelled" or e["start_date"] < ctx.now.date().isoformat()
                      for e in events):
        verdict = "reject"
        feedback.append({"check": "relevance", "problem": "all events are cancelled or past", "fix": "none"})
    human_judgement = ""
    opinion = ctx.try_ai("Independently review this draft against the mandatory checks; list concrete problems. "
                         "Set needs_human_judgement only for matters a person must decide.",
                         {"draft": {k: draft[k] for k in ("headline", "introduction", "body", "claims")},
                          "checks": checks}, EIC_AI_SCHEMA) if verdict == "approve" else None
    if opinion is not None:
        # AI review can only make the decision stricter; it can never approve over failed checks.
        human_judgement = str(opinion.get("needs_human_judgement") or "")
        if opinion["verdict"] != "approve":
            verdict = opinion["verdict"]
            feedback.extend({"check": "editorial_judgement", "problem": str(f)[:500], "fix": "address this point"}
                            for f in opinion["feedback"][:5])
    ctx.tool("review.record", content_id=content_id, revision=draft["revision"], verdict=verdict, findings=checks,
             feedback=feedback)
    stalled = False
    if verdict == "revise" and draft["revision"] > 1:
        previous = ctx.tool("content.get", content_id=content_id, revision=draft["revision"] - 1)["draft"]
        stalled = previous["body"] == draft["body"] and previous["headline"] == draft["headline"]
        if stalled:
            ctx.decide("revision is identical to the previous one; sent to the unresolved queue for a person")
    status = ctx.tool("content.decide", content_id=content_id, revision=draft["revision"], verdict=verdict,
                      stalled=stalled, human_judgement=human_judgement)
    if status in ("rejected", "unresolved"):
        ctx.tool("knowledge.write", kind="rejected_content", subject_key=f"content:{content_id}",
                 content={"headline": draft["headline"], "status": status, "reasons": [f["check"] for f in feedback]},
                 sources=[f"content:{content_id}@{draft['revision']}"])
    ctx.decide(f"{content_id}@{draft['revision']}: {verdict} -> {status}")
    return {"content_id": content_id, "verdict": verdict, "checks": checks, "feedback": feedback, "status": status}


# -- Platform Director -----------------------------------------------------------------------------------------

def platform_director(ctx: AgentContext) -> dict:
    ops = ctx.tool("operations.summary", hours=int(ctx.input.get("window_hours", 24)))
    quality = ctx.tool("quality.report")
    open_by_agent: dict[str, int] = {}
    for row in ops["tasks_by_agent"]:
        open_by_agent[row["agent_id"]] = open_by_agent.get(row["agent_id"], 0) + row["n"]
    bottlenecks = [{"agent": a, "open_tasks": n} for a, n in sorted(open_by_agent.items(), key=lambda kv: -kv[1])
                   if n >= 5][:5]
    waiting = sum(r["n"] for r in ops["waiting_reasons"])
    failed = sum(r["n"] for r in ops["failed_recent"])
    recommendations = []
    for reason in ops["waiting_reasons"][:3]:
        recommendations.append(f"{reason['n']} task(s) waiting: {reason['wait_reason']}")
    if failed:
        recommendations.append(f"Investigate {failed} failed agent run(s) in the last day (agents tasks --status failed)")
    if quality["checks"].get("unverified_venues"):
        recommendations.append(f"Verify venue coordinates ({quality['checks']['unverified_venues']} unverified)")
    if quality["checks"].get("pending_reviews"):
        recommendations.append(f"Resolve {quality['checks']['pending_reviews']} pending review item(s)")
    health = "blocked" if waiting and not ops["runs_recent"] else "degraded" if failed or waiting > 10 or \
        ops["alerts"] else "healthy"
    summary = (f"{sum(r['n'] for r in ops['runs_recent'])} agent runs in the window, {failed} failed, {waiting} "
               f"waiting; content {({r['status']: r['n'] for r in ops['content']})}")
    ctx.tool("knowledge.write", kind="operational_summary", subject_key=f"ops:{ctx.now.date().isoformat()}",
             content={"summary": summary, "health": health, "bottlenecks": bottlenecks}, ttl_days=30,
             sources=["operations.summary", "quality.report"])
    return {"summary": summary, "health": health, "bottlenecks": bottlenecks, "recommendations": recommendations[:5],
            "metrics": {"waiting": waiting, "failed": failed, "quality": quality["checks"]}}


# -- Geographic Distribution ------------------------------------------------------------------------------------------

def geo_distribution(ctx: AgentContext) -> dict:
    """Keeps every upcoming event on the right sites: a full coordinate-based recalculation (bulk imports), town-level
    placement of events without coordinates, and a report of what still lands nowhere (coverage gaps)."""
    refreshed = ctx.tool("distribution.refresh")
    town = ctx.tool("distribution.place_by_town")
    left = ctx.tool("distribution.unplaced")
    counts = ctx.tool("distribution.coverage")
    recommendations = []
    for gap in left["outside_sites"][:3]:
        if gap["events"] >= 5:
            recommendations.append(f"{gap['events']} kommende events ved {gap['town']} rammer ingen sites: overvej et "
                                   f"site eller en større radius (fx {', '.join(gap['examples'][:2])})")
    unmatched = [g for g in left["without_coordinates"] if not g["town"]]
    if unmatched:
        recommendations.append(f"{sum(g['events'] for g in unmatched)} events uden koordinater har en by, der ikke "
                               f"kendes ({', '.join(g['city'] for g in unmatched[:3])}): ret byen eller stedets "
                               "koordinater")
    idle = [c["name"] or c["domain"] for c in counts if c["active"] and not c["upcoming"]]
    if idle:
        recommendations.append(f"Aktive sites uden kommende events: {', '.join(idle[:5])}")
    summary = (f"{refreshed['linked']} links tilføjet og {refreshed['unlinked']} fjernet efter koordinater; "
               f"{town['linked']} events placeret efter by; "
               f"{sum(g['events'] for g in left['outside_sites'])} events uden for alle sites")
    ctx.decide(summary)
    ctx.tool("knowledge.write", kind="operational_summary", subject_key=f"distribution:{ctx.now.date().isoformat()}",
             content={"summary": summary, "recommendations": recommendations[:5]}, ttl_days=14,
             sources=["distribution.refresh", "distribution.place_by_town", "distribution.unplaced"])
    return {"summary": summary, "refreshed": refreshed, "town_placement": town, "unplaced": left,
            "sites": counts, "recommendations": recommendations[:5]}


# -- Site Design ------------------------------------------------------------------------------------------------------

def site_design_agent(ctx: AgentContext) -> dict:
    """Keeps every site on the house style (the EventCPH editorial design) and reports what needs a person."""
    before = ctx.tool("design.audit")
    fixable = sum(1 for s in before["sites"] for f in s["findings"] if f["fix"])
    changes = ctx.tool("design.apply", site_id=ctx.input.get("site_id")) if fixable or \
        before["global"]["design"] != before["house_design"] else []
    after = ctx.tool("design.audit") if changes else before
    advisories = [f"{s['name'] or s['domain']}: {f['detail']}" for s in after["sites"] for f in s["findings"]
                  if not f["fix"]]
    remaining = [f"{s['name'] or s['domain']}: {f['detail']}" for s in after["sites"] for f in s["findings"]
                 if f["fix"]]
    summary = (f"{len(after['sites'])} sites kontrolleret; {len(changes)} rettelse(r)"
               + (f"; {len(remaining)} kunne ikke rettes" if remaining else ""))
    ctx.decide(summary)
    return {"summary": summary, "changes": changes, "remaining": remaining, "advisories": advisories[:10],
            "house_design": after["house_design"]}


# -- Autopilot agents -------------------------------------------------------------------------------------------------

def source_scout(ctx: AgentContext) -> dict:
    """Finds new event sources: organisers of known events and a seed list of Danish venues, probed for structured
    event data; a website becomes a source when it publishes upcoming events inside a site's area."""
    result = ctx.tool("sources.scout")
    summary = (f"{len(result['added'])} nye kilder fundet"
               + (f" ({', '.join(a['source_id'] for a in result['added'][:3])})" if result["added"] else "")
               + f"; {len(result['rejected'])} websites uden brugbare events")
    ctx.decide(summary)
    return {"summary": summary, "added": result["added"], "rejected": result["rejected"][:20]}


def source_watch(ctx: AgentContext) -> dict:
    """Pauses web sources that keep failing or have gone empty and reports failing built-in scrapers."""
    result = ctx.tool("sources.watch")
    summary = (f"{result['active']} aktive webkilder, {result['healthy']} sunde"
               + (f"; {len(result['paused'])} sat på pause" if result["paused"] else ""))
    ctx.decide(summary)
    return {"summary": summary, **result}


SAME_SCHEMA = {"type": "object", "required": ["same"], "properties": {"same": {"type": "array",
                                                                             "items": {"type": "integer"}}}}


def data_steward(ctx: AgentContext) -> dict:
    """Takes the decisions that used to wait in the review queue: duplicates, field proposals, held drafts and
    ticket links."""
    ai_same: list[int] = []
    if ctx.owner_ai:
        pairs = ctx.tool("steward.borderline")
        if pairs:
            out = ctx.try_ai("Afgør for hvert par, om de to beskrivelser er det SAMME event (samme optræden, samme "
                             "dag). Forskellige forestillinger, tidspunkter eller kunstnere er ikke det samme. Svar "
                             "med candidate_id for de par, der er samme event.", {"pairs": pairs}, SAME_SCHEMA)
            known = {p["candidate_id"] for p in pairs}
            ai_same = [i for i in (out or {}).get("same", []) if i in known]
    duplicates = ctx.tool("steward.duplicates", ai_same=ai_same)
    proposals = ctx.tool("steward.proposals")
    drafts = ctx.tool("steward.held_drafts")
    tickets = ctx.tool("steward.tickets", limit=8)
    summary = (f"{duplicates['merged']} dubletter lagt sammen, {duplicates['kept_apart']} holdt adskilt; "
               f"{proposals['accepted']} rettelser godkendt, {proposals['rejected']} afvist; "
               f"{drafts['approved']} holdte artikler udgivet, {drafts['closed']} med faktafejl lukket; "
               f"{proposals.get('venues_accepted', 0)} steder godkendt; {tickets['verified']} billetlinks bekræftet")
    ctx.decide(summary)
    return {"summary": summary, "duplicates": duplicates, "proposals": proposals, "held_drafts": drafts,
            "tickets": tickets}


def image_rights_agent(ctx: AgentContext) -> dict:
    """Decides image rights so the sites get pictures without anyone approving them."""
    harvested = ctx.tool("images.harvest")
    decided = ctx.tool("images.decide")
    summary = (f"{harvested.get('created', 0)} pressebilleder fundet; {decided['usable']} billeder godkendt, "
               f"{decided['not_used']} fravalgt")
    ctx.decide(summary)
    return {"summary": summary, "harvested": harvested, "decided": decided}


POSTS_AI_SCHEMA = {"type": "object", "required": ["posts"], "properties": {"posts": {"type": "array", "items": {
    "type": "object", "required": ["id", "message"], "properties": {"id": {"type": "string"},
                                                                   "message": {"type": "string"}}}}}}


def social_media_agent(ctx: AgentContext) -> dict:
    """Writes the day's posts for each connected Facebook page and Instagram account."""
    messages = {}
    candidates = ctx.tool("posts.candidates") if ctx.use_ai else []
    if candidates:
        out = ctx.try_ai(
            "Du er en erfaren dansk SoMe-redaktør for et lokalt eventmedie. Omskriv hvert opslag, så det fanger "
            "læseren: en stærk første linje (krog) der vækker nysgerrighed eller lyst, derefter hvad/hvornår/hvor, en "
            "tydelig opfordring (fx 'Sikr dig billetter' eller 'Se hele programmet') og 2-4 relevante emojis. "
            "Facebook: 300-500 tegn, gerne et spørgsmål til læseren. Instagram: lidt mere personligt, 3-6 relevante "
            "hashtags til sidst. Brug KUN fakta fra teksten (titel, dato, tid, sted, beskrivelse); find ikke på "
            "priser, udsolgt, 'mest populære' eller citater. Linket tilføjes automatisk; skriv ikke selve URL'en.",
            {"posts": [{"id": c["key"], "network": c["network"], "type": c["subject_type"], "text": c["message"]}
                       for c in candidates[:20]]}, POSTS_AI_SCHEMA)
        known = {c["key"] for c in candidates}
        messages = {p["id"]: p["message"].strip()[:1500] for p in (out or {}).get("posts", [])
                    if p.get("id") in known and str(p.get("message", "")).strip()}
    result = ctx.tool("posts.plan", messages=messages)
    live = sum(1 for c in result["channels"] if c["live"])
    summary = (f"{result['queued']} opslag klar til {len(result['channels'])} kanal(er)"
               + (f", {live} live" if result["channels"] else "; ingen kanaler forbundet"))
    ctx.decide(summary)
    return {"summary": summary, **result}


# -- AI for every agent -------------------------------------------------------------------------------------------

# Agents whose work is rule-based by nature: with AI switched on, the model reads the result and explains it in plain
# Danish with concrete advice for the owner (shown on the orchestration page). It never changes data.
GENERIC_AI = frozenset({"platform-director", "editorial-director", "trend-intelligence", "image-research", "geo",
                        "geo-distribution", "site-design", "source-scout", "source-watch", "image-rights"})
NOTE_SCHEMA = {"type": "object", "required": ["summary", "advice"],
               "properties": {"summary": {"type": "string"}, "advice": {"type": "array", "items": {"type": "string"}}}}


def ai_note(ctx: AgentContext, output: dict) -> dict | None:
    data = json.dumps(output, ensure_ascii=False, default=str)[:6000]
    out = ctx.try_ai(f"Du er {ctx.definition.name} i et automatisk eventmedie. Læs resultatet af din kørsel og "
                     "skriv på dansk: en kort opsummering (højst 2 sætninger) til ejeren og højst 3 konkrete råd, der "
                     "kan give flere events, flere læsere eller færre fejl. Kun ud fra data; find ikke på tal.",
                     {"result": data}, NOTE_SCHEMA)
    if not out:
        return None
    return {"summary": str(out.get("summary", ""))[:400],
            "advice": [str(a)[:200] for a in (out.get("advice") or [])[:3]], "model": ctx.model}


IMPLEMENTATIONS: dict[str, Callable[[AgentContext], dict]] = {
    "platform-director": platform_director,
    "editorial-director": editorial_director,
    "event-research": event_research,
    "event-enrichment": event_enrichment,
    "trend-intelligence": trend_intelligence,
    "journalist": journalist,
    "image-research": image_research,
    "seo": seo_agent,
    "geo": geo_agent,
    "editor-in-chief": editor_in_chief,
    "geo-distribution": geo_distribution,
    "site-design": site_design_agent,
    "source-scout": source_scout,
    "source-watch": source_watch,
    "data-steward": data_steward,
    "image-rights": image_rights_agent,
    "social-media": social_media_agent,
}
