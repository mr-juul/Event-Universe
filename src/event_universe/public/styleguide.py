"""Component showcase of the editorial design system (Design D1, extended in D2), served by the public engine at
/_design on the local server and in preview only. Every component of public/editorial.py is shown with name,
description, function, variants, tokens, a usage example and a live demonstration, where relevant also inside a
375 px frame. The content is synthetic and labelled: no database content, no external resources, no scripts or
inline styles (the public CSP applies unchanged)."""
from __future__ import annotations

import base64
from contextvars import ContextVar
from datetime import date, timedelta
from typing import Any, Mapping

from .. import design_system as ds, design_tokens as dt
from . import components as c, editorial as ed

e = c.e
SECTIONS = (("sg-overview", "Komponentoversigt"), ("sg-principles", "Principper"), ("sg-colors", "Farver og accenter"),
            ("sg-type", "Typografi"), ("sg-navigation", "A · Navigation"), ("sg-hero", "B · Hero"),
            ("sg-events", "C · Eventkomponenter"), ("sg-editorial", "D · Redaktionelle komponenter"),
            ("sg-discovery", "E · Discovery"), ("sg-utilities", "F · Utility"),
            ("sg-images", "Billeder og Media Engine"), ("sg-layout", "Layout og responsivitet"),
            ("sg-tokens", "Alle tokens"))
PRINCIPLES = (
    ("Indhold før ramme", "Typografi, billeder og luft bærer siden. Rammer, skygger og kasser er undtagelsen."),
    ("Én stemme, mange byer", "Alle sites deler komponenter og tokens. Et brand ændrer palet, skrift og radius – "
                              "aldrig strukturen."),
    ("Rytme frem for gentagelse", "Hver sektion har sin egen komposition og kortvariant. Ingen side er ét ensartet "
                                  "kortgitter."),
    ("Ærlige oplysninger", "Kun bekræftede data vises. Ukendte tidspunkter siges højt; manglende data giver ingen "
                           "tomme felter; syntetisk indhold og demo-data mærkes."),
    ("Tilgængelig som standard", "WCAG AA-kontrast er en valideringsregel, touch-mål er 48 px, og alt virker uden "
                                 "JavaScript."),
    ("Færdig uden billeder", "Den typografiske hero, plakat-heroen og de designede fallbacks ser færdige ud, indtil "
                             "billedrettigheder er dokumenteret."),
    ("Energi uden nye farver", "D2.1: skala, kontrast, fotografi og bånd i blæk og brandets accentfarve giver liv – "
                               "aldrig en ny farve, og højst ét accentbånd ad gangen."),
)
SCENES = ("koncertsal", "havnefront", "galleri", "teatertæppe", "byrum", "markedsplads")
SAMPLE_ACCENT = "#2f5d50"


# -- synthetic content -----------------------------------------------------------------------------------------------

def _svg(scene: int, v: Mapping[str, str]) -> str:
    """Abstract illustration in the site's own palette (no photograph, no external file)."""
    paper, deep, ink, stone = v["color.paper"], v["color.paper-deep"], v["color.ink"], v["color.stone"]
    accent, strong, muted = v["color.accent"], v["color.accent-strong"], v["color.text-muted"]
    label, art = paper, ""
    if scene == 0:
        bg = ink
        art = (f'<circle cx="800" cy="1180" r="560" fill="{accent}"/>'
               + "".join(f'<ellipse cx="800" cy="1180" rx="{640 + i * 120}" ry="{580 + i * 95}" fill="none" '
                         f'stroke="{stone}" stroke-width="3" opacity=".55"/>' for i in range(5))
               + "".join(f'<circle cx="{130 + i * 150}" cy="{140 + (i % 3) * 34}" r="7" fill="{paper}"/>'
                         for i in range(10)))
    elif scene == 1:
        bg, label = paper, ink
        art = (f'<circle cx="1060" cy="560" r="170" fill="{accent}"/><rect y="600" width="1600" height="400" '
               f'fill="{ink}"/>' + "".join(f'<rect x="{860 + (i % 2) * 60}" y="{650 + i * 48}" width="{400 - i * 34}"'
                                         f' height="6" fill="{stone}"/>' for i in range(7)))
    elif scene == 2:
        bg, label = deep, ink
        art = (f'<rect y="760" width="1600" height="240" fill="{stone}" opacity=".35"/>'
               f'<rect x="260" y="330" width="300" height="380" fill="none" stroke="{ink}" stroke-width="14"/>'
               f'<rect x="650" y="290" width="320" height="420" fill="{accent}"/>'
               f'<rect x="1060" y="360" width="260" height="320" fill="none" stroke="{ink}" stroke-width="14"/>')
    elif scene == 3:
        bg = accent
        art = ("".join(f'<rect x="{i * 160}" width="80" height="1000" fill="{strong}"/>' for i in range(10))
               + f'<rect y="820" width="1600" height="180" fill="{ink}"/><ellipse cx="800" cy="830" rx="420" '
                 f'ry="60" fill="{paper}" opacity=".85"/>')
    elif scene == 4:
        bg, label = paper, ink
        heights = (420, 560, 360, 640, 480, 300, 520, 440)
        art = "".join(f'<rect x="{80 + i * 185}" y="{1000 - h}" width="160" height="{h}" '
                      f'fill="{ink if i % 3 else stone}"/>' for i, h in enumerate(heights))
        art += "".join(f'<rect x="{110 + i * 185}" y="{1000 - heights[i] + 60 + r * 70}" width="30" height="34" '
                       f'fill="{paper}"/>' for i in range(0, 8, 2) for r in range(3))
    else:
        bg, label = paper, ink
        palette = (accent, stone, ink, muted)
        art = "".join(f'<circle cx="{160 + col * 210}" cy="{420 + row * 200}" r="74" '
                      f'fill="{palette[(row + col) % 4]}"/>' for row in range(3) for col in range(7))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 1000" width="1600" height="1000" '
            f'preserveAspectRatio="xMidYMid slice"><rect width="1600" height="1000" fill="{bg}"/>{art}'
            f'<text x="800" y="240" text-anchor="middle" font-family="system-ui, sans-serif" font-size="30" '
            f'letter-spacing="8" fill="{label}" opacity=".85">SYNTETISK ILLUSTRATION</text></svg>')


def _uri(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def sample_image(scene: int, values: Mapping[str, str]) -> dict:
    """Image dict in the Media Engine's shape (alt text, dimensions, credit) for a synthetic illustration."""
    uri = _uri(_svg(scene, values))
    return {"url": uri, "hero_url": uri, "alt": f"Syntetisk illustration: {SCENES[scene]}", "width": 1600,
            "height": 1000, "attribution": "Syntetisk illustration", "caption": "", "srcset": "", "srcset_webp": "",
            "local": True}


def sample_logo(values: Mapping[str, str], name: str) -> str:
    """A synthetic wide image logo (data URI) to demonstrate image logos in the masthead."""
    text = e(name.upper())
    return _uri(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 64" width="480" height="64">'
                f'<rect width="64" height="64" fill="{values["color.accent"]}"/><text x="88" y="45" '
                f'font-family="Georgia, serif" font-size="36" letter-spacing="6" fill="{values["color.ink"]}">{text}'
                "</text></svg>")


_EVENTS = (  # title, category, venue, town, days ahead, time, days long, description, scene, cancelled, ticket
    ("Vinterkoncert med Kvartet Nord", "Klassisk", "Havnesalen (fiktiv)", "", 3, "19:30", 0,
     "Fire strygere spiller Haydn og nyere nordisk musik i en sal, hvor man kan høre buen ramme strengen.", 0, False,
     True),
    ("Lys over vand – ny udstilling", "Kunst", "Kunsthal Eksempel", "", 5, None, 0,
     "Malerier og fotografier om lyset over havnen i de mørke måneder.", 2, False, False),
    ("Sen jazz i kælderen", "Jazz", "Kælderscenen (fiktiv)", "", 2, "21:00", 0,
     "En trio, et flygel og et publikum på tyve. Uden mikrofoner.", None, False, True),
    ("Huset ved fjorden", "Teater", "Teater Prøve", "Roskilde (fiktiv)", 8, "20:00", 0,
     "Et nyt dansk drama om tre søskende, der mødes for at sælge barndomshjemmet.", 3, False, False),
    ("Julemarked på pladsen", "Marked", "Torvet (fiktivt)", "", 10, None, 0,
     "Lokale producenter, gløgg og håndværk fra egnen.", 5, False, False),
    ("Foredrag: Byens skjulte arkitektur", "Foredrag", "Biblioteket Eksempel", "", 12, "17:00", 0,
     "En byvandring i ord og billeder gennem de huse, vi går forbi hver dag.", 4, False, False),
    ("Et usædvanligt langt eventnavn, der tester linjeskift, orddeling og balance i overskrifter på små skærme",
     "Festival", "Det Gamle Pakhus ved Inderhavnen, Store Sal og Gårdrummet (fiktivt) – indgang fra kajen",
     "Helsingør (fiktiv)", 15, "12:00", 2, "Tre dage med musik, mad og samtaler. Testtitel og -sted til typografien.",
     1, False, True),
    ("Morgenyoga ved stranden", "Sundhed", "Stranden (fiktiv)", "", 4, "08:00", 0,
     "Aflyst eksempel: viser hvordan aflysninger markeres.", None, True, False),
)
_ARTICLES = (  # headline, introduction, scene, minutes, type, subheadline
    ("Weekendguide: ti rolige oplevelser i {city}", "Fra morgenkoncert til sen jazz – redaktionens udvalg til en "
     "weekend, hvor der også er tid til at gå en tur langs vandet.", 1, 6, "weekend_guide", "Redaktionens udvalg"),
    ("Sådan finder du vinterens bedste koncerter", "Tre ting, vi kigger efter, når vi vælger koncerter – og fem, vi "
     "glæder os til.", 0, 4, "thematic_guide", ""),
    ("Fem steder, hvor byen er stille om søndagen", "Biblioteker, kirkerum og et værksted med åben dør.", None, 3,
     "local_news", ""),
    ("Kunst for begyndere: start med ét værk", "Du behøver ikke se hele udstillingen. Vælg ét billede, og bliv "
     "stående.", 2, 5, "thematic_guide", ""),
    ("Den lille guide til egnens markeder", "Hvor, hvornår og hvad du skal have med hjem.", 5, 4, "weekend_guide", ""),
)


def sample_events(today: date, values: Mapping[str, str]) -> list[dict]:
    out = []
    for i, (title, cat, venue, town, days, time, length, text, scene, cancelled, ticket) in enumerate(_EVENTS):
        day = today + timedelta(days=days)
        start = f"{day.isoformat()}T{time}:00" if time else day.isoformat()
        end = f"{(day + timedelta(days=length)).isoformat()}T23:00:00" if length and time else None
        out.append({"id": f"sg-{i}", "url": "#sg-events", "title": title, "category": cat, "venue": venue,
                    "city": town, "start": start, "start_date": day.isoformat(), "end": end,
                    "time_known": bool(time), "time": time, "description": text, "distance_km": 1.5 + i * 2.3,
                    "address": "Kajgaden 12 (fiktiv)" if i == 0 else None, "postal_code": "1000" if i == 0 else None,
                    "image": sample_image(scene, values) if scene is not None else None, "cancelled": cancelled,
                    "demo": False, "synthetic": True, "ticket_url": "#sg-events" if ticket else None})
    return out


def sparse_event(today: date) -> dict:
    """Only what every event has: a title and a date. Everything else is missing."""
    day = (today + timedelta(days=6)).isoformat()
    return {"id": "sg-sparse", "url": "#sg-events", "title": "Event med minimale data", "start": day,
            "start_date": day, "time_known": False, "synthetic": True}


def sample_articles(today: date, city: str, values: Mapping[str, str]) -> list[dict]:
    return [{"id": f"sg-a{i}", "url": "#sg-editorial", "headline": headline.format(city=city), "introduction": intro,
             "image": sample_image(scene, values) if scene is not None else None, "byline": "Redaktionen",
             "approved_at": (today - timedelta(days=i + 1)).isoformat(), "reading_minutes": minutes, "type": kind,
             "subheadline": sub, "synthetic": True}
            for i, (headline, intro, scene, minutes, kind, sub) in enumerate(_ARTICLES)]


# -- token stylesheet for the style guide ----------------------------------------------------------------------------

def legacy_accent(brand: Mapping[str, Any]) -> str | None:
    """The site's current (1.x) brand colour, used only for previews (never stored as a token)."""
    value = ((brand or {}).get("colors") or {}).get("primary")
    return value.lower() if isinstance(value, str) and len(value) == 7 and value.startswith("#") else None


def resolve(version: str, brand: Mapping[str, Any], sources: Mapping[str, str] | None, *, defaults: bool,
            accent: str = "") -> dt.Resolved:
    """Tokens shown by the style guide: the site's brand or the global defaults, optionally previewed with the
    site's current brand colour as accent (``accent=legacy``; nothing is stored)."""
    base = {} if defaults else dict(brand)
    sources = None if defaults else dict(sources or {})
    primary = legacy_accent(brand) if accent == "legacy" else None
    if primary:
        base["tokens"] = {**(base.get("tokens") or {}), "color.accent": primary}
        sources = {**(sources or {}), "tokens.color.accent": "preview: sitets nuværende brandfarve"}
    return dt.resolve(version, base, brand_sources=sources)


def phone_css(resolved: dt.Resolved) -> str:
    """Inside a .sg-phone frame the fluid tokens take their phone values (the lower bound of each clamp())."""
    scale = float(resolved.settings["type.scale"])
    lines = []
    for name, token in dt.TOKENS.items():
        if isinstance(token.default, str) and token.default.startswith("clamp("):
            low = token.default[6:].split(",", 1)[0].strip()
            lines.append(f"{token.var}: {f'calc({low} * {scale:g})' if name.startswith('font-size.') and scale != 1 else low};")
    return ".sg-phone {" + "".join(lines) + "}\n"


def accent_samples(version: str, brand: Mapping[str, Any]) -> list[tuple[str, str, dt.Resolved]]:
    samples = [("default", "Global standard (terrakotta)", dt.resolve(version, {}))]
    primary = legacy_accent(brand)
    if primary:
        samples.append(("site", f"Sitets nuværende brandfarve {primary}",
                        dt.resolve(version, {"tokens": {"color.accent": primary}})))
    samples.append(("sample", f"Eksempel: dyb grøn {SAMPLE_ACCENT}",
                    dt.resolve(version, {"tokens": {"color.accent": SAMPLE_ACCENT}})))
    return samples


def tokens_stylesheet(resolved: dt.Resolved, brand: Mapping[str, Any]) -> str:
    return (dt.css(resolved) + phone_css(resolved)
            + "".join(dt.css(r, f".sg-accent--{key}", aliases=False)
                      for key, _, r in accent_samples(resolved.design_version, brand)))


# -- page building blocks --------------------------------------------------------------------------------------------

def _source(source: str) -> str:
    if source == "derived":
        return "Afledt"
    if source.startswith("design "):
        return "Standard" + (" (fallback)" if "fallback" in source else "")
    if source.startswith("preview"):
        return "Preview (gemmes ikke)"
    prefix, _, ident = source.partition(":")
    return {"global": "Global", "group": f"Gruppe {ident}", "site": "Site", "brand": "Brand"}.get(prefix, source)


def _section(anchor: str, title: str, kicker: str, intro: str, body: str, cls: str = "") -> str:
    return (f'<section class="ed-section {cls}" id="{anchor}"><div class="ed-container">'
            f'{ed.section_head(title, kicker=kicker, intro=intro)}{body}</div></section>')


def _variant(text: str) -> str:
    return f'<p class="ed-label sg-variant">{e(text)}</p>'


def _block(label: str, html: str) -> str:
    return f'<div class="sg-block">{_variant(label)}{html}</div>'


def _phone(html: str) -> str:
    return f'<div class="sg-phone"><div class="sg-phone-screen">{html}</div></div>'


_CATALOGUE: ContextVar[list[tuple[str, str, str, str]]] = ContextVar("styleguide_catalogue")


def _entry(group: str, anchor: str, name: str, description: str, demo: str, *, function: str,
           variants: tuple[str, ...] = (), tokens: tuple[str, ...] = (), usage: str = "", phone: str = "") -> str:
    _CATALOGUE.get().append((group, name, function, anchor))
    rows = [("Funktion", f"<code>{e(function)}</code>"),
            ("Varianter", " ".join(f"<code>{e(v)}</code>" for v in variants)),
            ("Tokens", " ".join(f"<code>{e(t)}</code>" for t in tokens))]
    usage_html = (f'<details class="sg-usage"><summary>Eksempel på brug</summary><pre><code>{e(usage)}</code></pre>'
                  "</details>" if usage else "")
    if phone:
        body = (f'<div class="sg-demo-pair"><div class="sg-demo"><p class="ed-label">Desktop / bred</p>{demo}</div>'
                f'<div><p class="ed-label">Mobil · 375 px</p>{_phone(phone)}</div></div>')
    else:
        body = f'<div class="sg-demo">{demo}</div>'
    return (f'<article class="sg-entry" id="{anchor}"><header class="sg-entry-head"><h3 class="ed-title-lg">{e(name)}'
            f'</h3><p class="sg-note">{e(description)}</p></header><div class="sg-entry-meta">{ed.facts(rows)}'
            f"{usage_html}</div>{body}</article>")


# -- foundations -----------------------------------------------------------------------------------------------------

def _swatch(name: str, r: dt.Resolved, *, small: bool = False) -> str:
    value = r.values[name]
    ratio = ds.contrast(value, r.values["color.paper"])
    return (f'<div class="sg-swatch"><div class="sg-chip{" sg-chip--small" if small else ""} sg-chip--'
            f'{e(name.replace(".", "-"))}"></div><p class="ed-title-sm">{e(name.split(".", 1)[1])}</p>'
            f'<code>{e(value)} · {ratio}:1 på paper · {e(_source(r.sources[name]))}</code>'
            f'<p class="ed-caption">{e(dt.TOKENS[name].description)}</p></div>')


def _accent_demo(events: list[dict], brand: Mapping[str, Any], version: str) -> str:
    cards = []
    for key, label, r in accent_samples(version, brand):
        problems = [p["message"] for p in r.problems]
        note = (f'<p class="ed-caption">Opfylder ikke kontrastkravene; standardpaletten bruges: {e(problems[0])}</p>'
                if problems else f'<p class="ed-caption">Accent {e(r.values["color.accent"])} · knaptekst '
                                 f'{ds.contrast(r.values["color.on-accent"], r.values["color.accent"])}:1 · på paper '
                                 f'{ds.contrast(r.values["color.accent"], r.values["color.paper"])}:1</p>')
        cards.append(f'<div class="sg-accent sg-accent--{key}"><p class="ed-kicker">{e(label)}</p>{note}'
                     f'<div class="ed-actions">{ed.button("Køb billet", "#sg-colors", "accent")}'
                     f'{ed.button("Find events", "#sg-colors")}{ed.link("Læs guiden", "#sg-colors")}</div>'
                     f'{ed.event_card(events[2], "standard", level="h3")}</div>')
    return f'<div class="ed-grid ed-cards">{"".join(cards)}</div>'


def _colors(r: dt.Resolved, events: list[dict], brand: Mapping[str, Any]) -> str:
    base = "".join(_swatch(n, r) for n in dt.BASE_COLOURS)
    derived = "".join(f"<div>{_swatch(n, r, small=True)}</div>" for n in dt.DERIVED)
    checks = "".join(
        f'<tr><td>{e(what)}</td><td><code>{e(fg)}</code> på <code>{e(bg)}</code></td>'
        f'<td>{ds.contrast(r.values[fg], r.values[bg])}:1</td><td>{minimum}:1</td><td>'
        + ('<span class="sg-ok">OK</span>' if ds.contrast(r.values[fg], r.values[bg]) >= minimum
           else '<span class="sg-warn">Under minimum</span>') + "</td></tr>"
        for fg, bg, minimum, what, _ in dt.CONTRAST_RULES)
    return (f'<div class="sg-block"><div class="sg-palette">{base}</div></div>'
            + _block("Accentfarver: samme komponenter med tre accenter (afledte farver beregnes for hver)",
                     _accent_demo(events, brand, r.design_version)
                     + '<p class="sg-note">Global standard er terrakotta #a44c3f. Et site beholder sin egen farve '
                       'ved en eksplicit token-override (fx EventCPH: color.accent = #234fdb). Sitets nuværende '
                       'brandfarve vises her kun som preview og gemmes ikke.</p>')
            + '<div class="sg-block"><h3 class="ed-title-lg">Afledte farver</h3><p class="sg-note">Beregnes af '
              'grundpaletten, så en brand-override aldrig giver ulæselige kombinationer. Stone er kun til streger og '
              'stor tekst; lille tekst bruger den automatisk mørkere text-muted.</p>'
            + f'<div class="ed-grid ed-cards ed-cards--four">{derived}</div></div>'
            + '<div class="sg-block"><h3 class="ed-title-lg">Kontrastregler (WCAG AA)</h3><div class="sg-table-wrap">'
              '<table class="sg-table"><thead><tr><th>Brug</th><th>Par</th><th>Kontrast</th><th>Minimum</th><th>'
              f"Status</th></tr></thead><tbody>{checks}</tbody></table></div></div>")


def _type(r: dt.Resolved, city: str, events: list[dict]) -> str:
    def spec(name: str, use: str, token: str, sample: str) -> str:
        return (f'<div class="sg-specimen"><div><p class="ed-label">{e(name)}</p><p class="ed-caption">{e(use)}</p>'
                f'<code>{e(token)}</code></div><div>{sample}</div></div>')
    rows = (
        spec("Display XL", "Hero- og cover-overskrifter", "font-size.display-xl · font.display",
             f'<p class="ed-display-xl">Det sker i {e(city)}</p>'),
        spec("Display", "Side- og artikeltitler, lille hero", "font-size.display", '<p class="ed-display">Weekendguide</p>'),
        spec("Sektionsoverskrift", "Afsnit på forsider og lister", "font-size.heading",
             '<p class="ed-heading">Denne weekend</p>'),
        spec("Undertitel", "Under hero- og artikeltitler (serif kursiv)", "font-size.title-lg",
             '<p class="ed-hero-subtitle">Redaktionens udvalg til en rolig weekend</p>'),
        spec("Eventtitel, stor", "Feature-, editorial- og eventsider", "font-size.title-lg",
             f'<p class="ed-title-lg">{e(events[0]["title"])}</p>'),
        spec("Event- og artikeltitel", "Standardkort", "font-size.title", f'<p class="ed-title">{e(events[2]["title"])}</p>'),
        spec("Titel, lille", "Lister og kompakte kort", "font-size.title-sm",
             f'<p class="ed-title-sm">{e(events[3]["title"])}</p>'),
        spec("Manchet / introtekst", "Standfirst og intro med valgfrit initial", "font-size.lede",
             ed.intro("Fra morgenkoncert til sen jazz – redaktionens udvalg til en weekend med tid til at gå en tur "
                      "langs vandet.", dropcap=True)),
        spec("Brødtekst", "Artikler (sans-serif, 66 tegn pr. linje)", "font-size.body-long · font.text",
             '<div class="ed-prose"><p>Brødteksten er sat i en moderne sans-serif med rolig linjeafstand. Den er '
             'skrevet til at blive læst på telefonen i toget og på en stor skærm om aftenen. <a href="#sg-type">'
             'Links</a> er understreget i accentfarven.</p><p>Afsnit adskilles af luft, ikke af indrykning.</p></div>'),
        spec("Billedtekst", "Billedtekster og kreditering", "font-size.caption",
             '<p class="ed-caption">Syntetisk illustration af en koncertsal · Foto: Eksempel</p>'),
        spec("Metadata", "Dato, tid, sted, by, afstand", "font-size.small · color.text-muted",
             ed.event_meta(events[3], city=city)),
        spec("Label og kicker", "Kategorier og sektionsmærker", "font-size.label · letter-spacing.label",
             '<p class="ed-kicker">Klassisk musik</p><p class="ed-label">Uge 47 · København</p>'),
    )
    fonts = "".join(f'<tr><td><code>{e(n)}</code></td><td>{e(r.settings[n])}</td><td><code>{e(r.values[n])}</code>'
                    f'</td><td>{e(_source(r.sources[n]))}</td></tr>' for n in ("font.display", "font.text"))
    return ("".join(rows) + '<div class="sg-block"><h3 class="ed-title-lg">Skrifter</h3><p class="sg-note">'
            'Systemskrifter uden ekstern fonttjeneste: serif med optiske størrelser til overskrifter (Iowan Old Style '
            'på Apple, Sitka på Windows), moderne sans-serif til tekst (Segoe UI Variable, San Francisco, Roboto).</p>'
            '<div class="sg-table-wrap"><table class="sg-table"><thead><tr><th>Token</th><th>Stak</th><th>Familier'
            f"</th><th>Kilde</th></tr></thead><tbody>{fonts}</tbody></table></div></div>")


# -- A navigation ----------------------------------------------------------------------------------------------------

def _navigation(brand: Mapping[str, Any], values: Mapping[str, str], name: str) -> str:
    nav = [("Forside", "#sg-navigation"), ("Events", "#sg-events"), ("Guides", "#sg-editorial"),
           ("Weekend", "#sg-discovery")]
    secondary = [("Om sitet", "#sg-navigation"), ("Kontakt", "#sg-navigation"), ("Nyhedsbrev", "#sg-navigation")]
    image_brand = {**brand, "logo_url": sample_logo(values, name)}
    long_brand = {**brand, "logo_text": "Kulturkalenderen for Hovedstadsområdet og Nordsjælland"}
    split = ed.masthead(brand, nav, "#sg-events", secondary=secondary, search="#sg-discovery", home="#sg-top",
                        search_id="sg-menu-q1")
    phone_open = ed.masthead(brand, nav, "#sg-events", secondary=secondary, search="#sg-discovery", home="#sg-top",
                             compact=True, search_id="sg-menu-q2").replace('<details class="ed-nav-mobile">',
                                                                            '<details class="ed-nav-mobile" open>')
    social = [("instagram", "#sg-navigation"), ("facebook", "#sg-navigation"), ("tiktok", "#sg-navigation")]
    foot = ed.footer(brand, name, nav, year=2026, tagline="Syntetisk sidefod til designgennemgang.", home="#sg-top",
                     secondary=[("Privatliv", "#sg-navigation"), ("Om oplysningerne", "#sg-navigation")],
                     social=social, contact_email="redaktion@eksempel.invalid")
    crumbs = ed.breadcrumbs([("Forside", "#sg-top"), ("Events", "#sg-events"), ("Klassisk", "#sg-events"),
                             ("Vinterkoncert med Kvartet Nord", "")])
    return "".join((
        _entry("A Navigation", "c-header", "Header (desktop og mobil)",
               "Wordmark og primær navigation; sekundær navigation og søgning over/ved siden af. Under 900 px, eller "
               "altid med compact, bliver navigationen en fold-ud-menu, der virker uden JavaScript.",
               _block("Split (standard) med sekundær navigation og søgning", split)
               + _block("Centreret (klassisk magasinhoved)", ed.masthead(brand, nav, "#sg-events", layout="centered",
                                                                          home="#sg-top"))
               + _block("Logoformater: billedlogo · monogram · meget langt navn",
                        ed.masthead(image_brand, nav[:2], home="#sg-top")
                        + ed.masthead(brand, nav[:2], home="#sg-top", monogram=True)
                        + ed.masthead(long_brand, nav[:2], home="#sg-top", compact=True))
               + _block("Mørk header (D2.1, tone=\"ink\") med søgning som accentknap",
                        ed.masthead(brand, nav, "#sg-events", search="#sg-discovery", home="#sg-top", tone="ink",
                                    search_id="sg-menu-q3")),
               function="ed.masthead(brand, nav, active, secondary=…, search=…, layout=…, compact=…, monogram=…, "
                        "tone=…)",
               variants=("split", "centered", "compact", "tekstlogo", "billedlogo", "monogram", "ink"),
               tokens=("component.header-height", "component.logo-height", "component.touch-target",
                       "font-size.label", "color.rule"),
               usage='ed.masthead(ctx.brand, [("Events", "/events")], "/events", secondary=[("Om", "/om")], '
                     'search="/events")',
               phone=ed.masthead(brand, nav, "#sg-events", home="#sg-top", compact=True, tone="ink")),
        _entry("A Navigation", "c-mobile-nav", "Mobilnavigation",
               "Fold-ud-menu med store serif-punkter, sekundære links og et søgefelt. Bygget på <details>, så den "
               "virker uden JavaScript og med tastatur (Enter/mellemrum åbner).",
               _variant("Vist åben i rammen til højre") + '<p class="sg-note">Prøv også at gøre vinduet smallere end '
                                                          '900 px: headeren øverst skifter til samme menu.</p>',
               function="ed.masthead(…, compact=True)  # eller automatisk under breakpoint.md",
               variants=("lukket", "åben"), tokens=("component.touch-target", "font-size.title-lg", "color.rule"),
               usage="ed.masthead(brand, nav, active, compact=True)", phone=phone_open),
        _entry("A Navigation", "c-breadcrumbs", "Breadcrumbs",
               "Stien til den aktuelle side. Sidste punkt er ikke et link og har aria-current. Bruges sammen med "
               "BreadcrumbList-schema fra SEO-modulet.",
               crumbs, function="ed.breadcrumbs(items)", variants=("standard", "på mørkt bånd"),
               tokens=("font-size.label", "color.text-muted", "color.stone"),
               usage='ed.breadcrumbs([("Forside", "/"), ("Events", "/events"), (event["title"], "")])',
               phone=crumbs),
        _entry("A Navigation", "c-footer", "Footer med sociale links",
               "Mørkt bånd med wordmark, tagline, kontakt, navigation og sekundære links. Sociale links vises kun, "
               "når de er konfigureret (https), som tekstlinks uden ikonfonte eller tredjepartswidgets.",
               foot, function="ed.footer(brand, site_name, nav, year=…, tagline=…, social=…, secondary=…, "
                              "contact_email=…)",
               variants=("med sociale links", "uden"), tokens=("color.inverse", "color.on-inverse-muted",
                                                              "space.8", "component.touch-target"),
               usage='ed.footer(brand, site.name, nav, year=2026, tagline=settings["tagline"], '
                     'social=[("instagram", "https://instagram.com/…")])'),
    ))


# -- B heroes --------------------------------------------------------------------------------------------------------

def _heroes(events: list[dict], city: str, today: date, values: Mapping[str, str]) -> str:
    feature, no_image = events[0], events[2]
    brief = '<div class="ed-stack">' + "".join(ed.event_card(x, "brief", level="h4") for x in events[1:4]) + "</div>"

    def wide(html: str) -> str:
        return f'<div class="sg-bleed">{html}</div>'
    editorial = ed.hero("editorial", kicker="Tema · Vinter", title="Byen i det lave lys", level="h3",
                        subtitle="Redaktionens guide til årets mørkeste uger",
                        lede="Koncerter, udstillinger og steder, hvor man kan sidde længe.",
                        image=sample_image(0, values), cta=("Læs temaet", "#sg-hero"),
                        secondary_cta=("Se alle events", "#sg-hero"), meta_html=ed.meta(["12 anbefalinger", "6 min."]))
    editorial_left = ed.hero("editorial", kicker="Tema", title="Teatersæsonen begynder", level="h3",
                             lede="Fem premierer, vi glæder os til.", image=sample_image(3, values),
                             image_position="left", cta=("Se premiererne", "#sg-hero"))
    editorial_none = ed.hero("editorial", kicker="Tema", title="Når der ikke er et billede", level="h3",
                             lede="Uden godkendt billede bliver den redaktionelle hero automatisk typografisk.",
                             cta=("Læs mere", "#sg-hero"))
    event_cover = ed.event_hero(feature, city=city, level="h3")
    event_split = ed.event_hero(events[3], layout="split", city=city, level="h3", size="small")
    event_poster = ed.event_hero(no_image, city=city, level="h3")
    typo = ed.hero("typographic", kicker="Redaktionens uge", title="Ti rolige oplevelser, før julen tager over",
                   level="h3", issue=(f"Uge {today.isocalendar()[1]}", city, c.date_long(today.isoformat())),
                   subtitle="Et udvalg uden støj", lede="Når der ikke findes et godkendt billede, bærer typografien.",
                   cta=("Læs guiden", "#sg-hero"), secondary_cta=("Hele kalenderen", "#sg-hero"), aside_html=brief)
    typo_small = ed.hero("typographic", kicker="Kalender", title=f"Det sker i {city}", level="h3", size="small",
                         lede="Lille overskrift til undersider og temaer.")
    overlays = "".join(
        _block(f"Cover · overlay {o}" + (" · mobil: stablet" if o == "gradient" else ""),
               ed.hero("cover", kicker="Udvalgt", title="Vinterkoncert med Kvartet Nord", level="h3", size="small",
                       image=sample_image(i, values), overlay=o, mobile="stack" if o == "gradient" else "overlay",
                       lede="Lys tekst på billede kræver toning: gradient, fuld toning eller et mørkt panel.",
                       cta=("Se eventet", "#sg-hero")))
        for i, o in ((0, "gradient"), (4, "full"), (5, "panel")))
    tonight = ed.collection("I aften", events[:3], layout="rows", level="h4", anchor="sg-hero-tonight", city=city)
    xl_cover = ed.hero("cover", kicker="Guide", title="Byen i det lave lys", size="xl", level="h3",
                       lede="Koncerter, udstillinger og steder, hvor man kan sidde længe.", image=sample_image(0, values),
                       cta=("Læs guiden", "#sg-hero"), secondary_cta=("Alle events", "#sg-hero"), aside_html=tonight)
    xl_ink = ed.hero("typographic", kicker="Kalender", title=f"Det sker i {city}", size="xl", tone="ink", level="h3",
                     lede="Intro til eventoversigten: nøgletal og søgning på et mørkt bånd.",
                     meta_html=ed.stats([(128, "kommende events"), (31, "spillesteder"), (12, "kategorier")]),
                     aside_html=ed.search_field(action="#sg-hero", field_id="sg-q-hero"))
    xl_accent = ed.hero("typographic", kicker="Tema", title="Weekend i byen", size="xl", tone="accent", level="h3",
                        lede="Accentbåndet bruges højst én gang ad gangen.", cta=("Se weekenden", "#sg-hero"))
    crumbs = [("Forside", "#sg-top"), ("Events", "#sg-events"), (feature["title"], "")]
    stage_event = ed.event_hero(feature, layout="stage", city=city, level="h3", kicker="", crumbs=crumbs,
                                image_position="left")
    stage_plain = ed.hero("stage", kicker="Tema", title="Når der ikke er et billede", tone="accent", level="h3",
                          size="xl", lede="Stage-heroen står som et rent farvepanel.", cta=("Læs mere", "#sg-hero"))
    stage_sparse = ed.event_hero(sparse_event(today), layout="stage", level="h3", kicker="")
    return "".join((
        _entry("B Hero", "c-hero-editorial", "Editorial hero",
               "Stort billede med en overlappende tekstblok (magasinopslag). Billedplacering højre eller venstre. "
               "Uden godkendt billede bliver den typografisk – aldrig et tomt felt.",
               wide(editorial) + _block("Billede til venstre", wide(editorial_left))
               + _block("Uden billede", wide(editorial_none)),
               function='ed.hero("editorial", kicker=…, title=…, subtitle=…, lede=…, image=…, cta=…, '
                        'secondary_cta=…, image_position=…)',
               variants=("billede højre", "billede venstre", "uden billede", "large", "small"),
               tokens=("ratio.wide", "font-size.display-xl", "space.9", "color.paper"),
               usage='ed.hero("editorial", kicker="Tema", title=article["headline"], image=article["image"], '
                     'cta=("Læs temaet", article["url"]))'),
        _entry("B Hero", "c-hero-event", "Featured event hero",
               "Bygges direkte af et event: kategori, titel, beskrivelse, metadata, primær handling og – kun når "
               "billetlinket er verificeret – billetter som sekundær handling. Med billede: cover eller split; uden: "
               "en plakat med datoen som stort tal.",
               _block("Cover med billede (mobil: billedet stables over teksten)", wide(event_cover))
               + _block("Split, lille overskrift", wide(event_split))
               + _block("Uden billede: plakat", wide(event_poster)),
               function="ed.event_hero(event, layout=…, city=…, size=…, overlay=…, mobile=…)",
               variants=("cover", "split", "plakat (uden billede)", "large", "small"),
               tokens=("font-size.display-xl", "color.accent", "component.hero-min-height", "ratio.wide"),
               usage="ed.event_hero(event, city=site.city)"),
        _entry("B Hero", "c-hero-typographic", "Typografisk hero",
               "Udgavelinje, kicker, stor eller lille overskrift, undertitel, manchet, to handlinger og et sidefelt. "
               "Standard, når billedrettigheder mangler.",
               wide(typo) + _block("Lille overskrift", wide(typo_small)),
               function='ed.hero("typographic", kicker=…, title=…, issue=…, subtitle=…, lede=…, size=…)',
               variants=("large", "small", "med sidefelt"), tokens=("font-size.display-xl", "font-size.display",
                                                                     "border.hairline", "layout.measure-title"),
               usage='ed.hero("typographic", kicker="Kalender", title=f"Det sker i {city}", size="small")'),
        _entry("B Hero", "c-hero-cover", "Cover og split (D1) med overlay-valg",
               "Billede som baggrund. Overlay: gradient (standard), fuld toning (68 %, til lyse billeder) eller "
               "panel (mørk tekstboks, billedet uden toning). Mobil: overlay eller stablet. Split: asymmetrisk 5/7.",
               overlays + _block("Split (D1)", wide(ed.hero("split", kicker="Kalender", title=f"Det sker i {city}",
                                                            level="h3", image=sample_image(1, values),
                                                            cta=("Find events", "#sg-hero")))),
               function='ed.hero("cover" | "split", …, overlay=…, mobile=…)',
               variants=("cover", "split", "gradient", "full", "panel", "mobile=stack"),
               tokens=("component.hero-min-height", "color.inverse", "ratio.landscape"),
               usage='ed.hero("cover", kicker="Udvalgt", title=…, image=img, overlay="panel")'),
        _entry("B Hero", "c-hero-xl", "Xl-hero og farvede bånd (D2.1)",
               "Megatypografi (display-xxl, trinvist mindre ved lange overskrifter), kategori som chip og et sidefelt "
               "med »i aften« på et blækpanel. Uden billede bærer et bånd i blæk eller accentfarven heroen.",
               wide(xl_cover) + _block("Typografisk xl på blæk med nøgletal og søgning", wide(xl_ink))
               + _block("Typografisk xl i accentfarven", wide(xl_accent)),
               function='ed.hero("cover" | "typographic", …, size="xl", tone="ink" | "accent", aside_html=…)',
               variants=("cover xl", "aside", "tone ink", "tone accent"),
               tokens=("font-size.display-xxl", "line-height.tight", "letter-spacing.tight",
                       "component.hero-stage-min-height", "color.accent", "color.on-accent"),
               usage='ed.hero("cover", kicker="Guide", title=guide["headline"], image=img, size="xl", '
                     'aside_html=ed.collection("I aften", tonight, layout="rows"))',
               phone=ed.hero("cover", kicker="Guide", title="Byen i det lave lys", size="xl", level="h3",
                             image=sample_image(0, values), cta=("Læs guiden", "#sg-hero"))),
        _entry("B Hero", "c-hero-stage", "Stage hero (D2.1)",
               "Fotoet ved siden af et farvet panel (5/12 og 7/12 fra 900 px, billedet øverst på mobil): brødkrummer, "
               "datostempel, kategori-chip, titel i megatypografi, metadata og tydelige handlinger – verificerede "
               "billetter som accentknap. Uden godkendt billede står panelet alene.",
               wide(stage_event) + _block("Uden billede, accentpanel", wide(stage_plain))
               + _block("Event med minimale data", wide(stage_sparse)),
               function='ed.event_hero(event, layout="stage", crumbs=…, official=…, tone=…) · ed.hero("stage", …)',
               variants=("med billede", "billede venstre", "uden billede", "tone ink", "tone accent"),
               tokens=("component.hero-stage-min-height", "font-size.display-xxl", "component.stamp",
                       "color.accent-on-inverse"),
               usage='ed.event_hero(event, layout="stage", city=site.city, kicker="", link=False, official=True, '
                     'crumbs=crumbs)',
               phone=ed.event_hero(events[3], layout="stage", city=city, level="h3", kicker="")),
    ))


# -- C events --------------------------------------------------------------------------------------------------------

def _event_cards(events: list[dict], sparse: dict, city: str) -> str:
    def cards(variant: str, items: list[dict], cls: str = "ed-cards") -> str:
        return (f'<div class="ed-grid {cls}">'
                + "".join(ed.event_card(x, variant, city=city, level="h4") for x in items) + "</div>")
    ev = events
    specs = (
        ("c-event-feature", "Featured event", "feature", ("featured",), "Lead-kort: 16:9-billede, stor titel, "
         "manchet, metadata og billetlink. Vandret med horizontal=True.",
         '<div class="ed-grid ed-split"><div class="ed-split-main">'
         + ed.event_card(ev[0], "featured", city=city, level="h4") + '</div><div class="ed-split-aside ed-stack">'
         + "".join(ed.event_card(x, "compact", level="h4") for x in ev[1:4]) + "</div></div>"
         + _block("Vandret", ed.event_card(ev[3], "feature", horizontal=True, city=city, level="h4")),
         ("ratio.wide", "font-size.title-lg", "font-size.lede")),
        ("c-event-standard", "Standard event", "standard", (), "Datolabel, titel, sted, by og afstand. Med "
         "designet fallback, når der ikke er et godkendt billede.",
         cards("standard", [ev[1], ev[2], ev[5]], "ed-cards ed-cards--stagger"),
         ("ratio.landscape", "font-size.title", "font-size.label")),
        ("c-event-compact", "Compact event", "compact", (), "Kvadratisk miniature og titel til sidekolonner og "
         "lister.", '<div class="ed-grid ed-cards">' + "".join(
             f'<div class="ed-stack">{ed.event_card(x, "compact", level="h4")}</div>' for x in ev[:3]) + "</div>",
         ("component.thumb", "ratio.square", "font-size.title-sm")),
        ("c-event-editorial", "Editorial event", "editorial", (), "Portrætbillede med stor titel og manchet – til "
         "redaktionelle udvalg.", cards("editorial", [ev[3], ev[0], ev[6]]),
         ("ratio.portrait", "font-size.title-lg", "layout.measure-lede")),
        ("c-event-horizontal", "Horizontal event", "horizontal", (), "Billede ved siden af teksten. Iboende "
         "responsiv: stables automatisk, når beholderen er smal (se mobilrammen).",
         '<div class="ed-stack">' + "".join(ed.event_card(x, "horizontal", city=city, level="h4")
                                             for x in (ev[3], ev[6])) + "</div>",
         ("ratio.landscape", "grid.gap")),
        ("c-event-image", "Image-led event", "image", ("image-led",), "Billedet bærer; titlen står på et mørkt panel "
         "(ingen gradient), så teksten altid er læselig.", cards("image", [ev[0], ev[4], ev[7]]),
         ("ratio.portrait", "color.inverse", "space.8")),
        ("c-event-portrait", "Portrait event (D1)", "portrait", (), "4:5-billede, kategori og titel.",
         cards("portrait", [ev[4], ev[0], ev[6], ev[2]], "ed-cards ed-cards--four"), ("ratio.portrait",)),
        ("c-event-brief", "Brief event (D1)", "brief", (), "Typografisk, uden billede – til tætte oversigter.",
         cards("brief", ev[1:5], "ed-cards ed-cards--four"), ("border.hairline", "font-size.title-sm")),
        ("c-event-row", "Kalenderrække (D1)", "row", (), "Datokolonne, titel, metadata, kategori, markeringer og "
         "billetlink. Med lang titel og langt stednavn.",
         '<div class="ed-rows">' + "".join(ed.event_card(x, "row", city=city, level="h4")
                                          for x in (ev[2], ev[6], ev[7], ev[4])) + "</div>",
         ("component.date-column", "font-size.numeral")),
        ("c-event-poster", "Poster event (D2.1)", "poster", (), "Titlen sat på fotoet over en funktionel toning, "
         "datostempel og kategori-chip. Uden godkendt billede: en plakat i blæk eller accentfarven med datoen som "
         "stort tal. Til udvalgte events, rails og spotlight – almindelige events vises som rækker.",
         cards("poster", [ev[0], ev[2], ev[6]]) + _block("På blækbånd", '<div class="ed-inverse sg-pad">'
                                                         + cards("poster", [ev[3], ev[1], ev[7]]) + "</div>"),
         ("ratio.portrait", "component.stamp", "color.accent", "color.inverse", "font-size.display-xl")),
    )
    out = []
    for anchor, name, variant, aliases, text, demo, tokens in specs:
        phone = (ed.event_card(ev[6], variant, city=city, level="h4")
                 if variant in ("standard", "horizontal", "image", "feature", "editorial", "poster") else "")
        out.append(_entry("C Eventkomponenter", anchor, name, text, demo, function=f'ed.event_card(event, "{variant}", '
                          "city=…, level=…)", variants=(variant, *aliases), tokens=tokens,
                          usage=f'ed.event_card(event, "{variant}", city=site.city)', phone=phone))
    timed = '<div class="ed-rows">' + "".join(ed.event_card(x, "row", city=city, level="h4", column="time")
                                              for x in (ev[0], ev[1], ev[6], ev[7])) + "</div>"
    out.append(_entry(
        "C Eventkomponenter", "c-event-timed", "Agendarække med tid (D2.1)",
        "Under en dagoverskrift er datoen kendt: kolonnen viser starttiden – og intet, når tiden er ukendt.",
        timed, function='ed.event_card(event, "row", column="time")', variants=("date", "time"),
        tokens=("component.stamp", "component.date-column", "font-size.title-lg"),
        usage='ed.event_card(event, "row", column="time", level="h4")',
        phone='<div class="ed-rows">' + ed.event_card(ev[0], "row", city=city, level="h4", column="time") + "</div>"))
    out.append(_entry(
        "C Eventkomponenter", "c-practical", "Praktisk boks (D2.1)",
        "Eventsidens praktiske boks på blæk med accentstreg: dato og tid, sted og verificeret adresse, afstand og "
        "handlinger – verificerede billetter som accentknap, arrangørens officielle side (https) som anden handling. "
        "Øverst på mobil, klæbende i sidekolonnen på desktop. Ingen priser.",
        '<div class="ed-grid ed-cards">' + ed.event_practical(ev[0], city=city, level="h4", anchor="sg-practical-1")
        + ed.event_practical(sparse, city=city, level="h4", anchor="sg-practical-2") + "</div>",
        function="ed.event_practical(event, city=…, note=…, official=…)", variants=("fuld", "minimale data"),
        tokens=("border.bar", "color.inverse", "color.accent-on-inverse", "font-size.title-lg"),
        usage='ed.event_practical(event, city=site.city, note="Kilde: arrangørens officielle side.")',
        phone=ed.event_practical(ev[3], city=city, level="h4", anchor="sg-practical-3")))
    missing = "".join(f'<div>{_variant(v)}{ed.event_card(sparse, v, level="h4")}</div>'
                      for v in ("standard", "horizontal", "row", "image", "poster"))
    out.append(_entry(
        "C Eventkomponenter", "c-event-missing", "Manglende data",
        "Kun titel og dato: ingen tom kategori, intet tomt sted, ingen falsk tid, ingen billetknap. Billedet "
        "erstattes af den designede fallback.",
        f'<div class="ed-grid ed-cards ed-cards--four">{missing}</div>',
        function="ed.event_card(event, …)", variants=ed.EVENT_VARIANTS, tokens=("color.paper-deep", "color.rule"),
        usage="# Felter, der mangler i data-laget, udelades automatisk"))
    return "".join(out)


# -- D editorial -----------------------------------------------------------------------------------------------------

def _editorial(articles: list[dict], events: list[dict], city: str, values: Mapping[str, str]) -> str:
    a = articles
    gallery_imgs = [{**sample_image(i, values), "caption": f"Syntetisk billede {i + 1}"} for i in (0, 2, 3, 5)]
    stops = [{"heading": "Start ved havnen", "text": "Syntetisk guidetekst: tag en varm drik med, og gå mod lyset.",
              "event": events[0]},
             {"heading": "Et stille værk", "text": "Ét billede er nok. Bliv stående, før du går videre.",
              "event": events[1]},
             {"heading": "Slut i kælderen", "text": "Kun tekst: et stop behøver ikke være et event."}]
    lead = ('<div class="ed-grid ed-split ed-split--wide-aside"><div class="ed-split-main">'
            + ed.story_card(a[0], "lead", level="h4") + '</div><div class="ed-split-aside ed-stack">'
            + ed.story_card(a[2], "text", level="h4") + ed.story_card(a[1], "text", level="h4") + "</div></div>")
    article_body = ('<div class="sg-article"><div class="ed-prose">'
                    + ed.intro("Det mørke halvår er byens bedste tid til musik i små rum.", dropcap=True)
                    + "<p>Brødtekst i læsebredde med luft mellem afsnittene. Komponenterne nedenfor kan placeres "
                      "frit i teksten.</p>"
                    + ed.pull_quote("Man kan høre buen ramme strengen, før tonen kommer.", "Syntetisk citat")
                    + "<p>Et redaktionelt billede i tekstbredde med billedtekst og kreditering:</p>"
                    + ed.figure({**sample_image(0, values), "caption": "Koncertsalen før publikum kommer"})
                    + "</div>" + ed.fact_box("Fakta", [("Hvor", "Havnesalen (fiktiv)"), ("Hvornår", "Hver fredag"),
                                                       ("Pris", "Se arrangørens side")], level="h4",
                                             note="Priser vises aldrig af Event Universe.") + "</div>")
    return "".join((
        _entry("D Redaktionelle komponenter", "c-article-card", "Article card",
               "Standardkort med billede (eller fallback), label efter artikeltype, titel og manchet.",
               '<div class="ed-grid ed-cards">' + "".join(ed.story_card(x, "standard", level="h4")
                                                         for x in (a[3], a[2], a[4])) + "</div>",
               function='ed.story_card(article, "standard")', variants=("standard", "compact"),
               tokens=("ratio.landscape", "font-size.title"), usage='ed.story_card(article, "standard")',
               phone=ed.story_card(a[3], "standard", level="h4")),
        _entry("D Redaktionelle komponenter", "c-article-featured", "Featured article",
               "Lead med 21:9-billede (16:9 på mobil), display-titel og manchet, ved siden af tekstkort.",
               lead + _block("Vandret", ed.story_card(a[3], "lead", horizontal=True, level="h4")),
               function='ed.story_card(article, "lead", horizontal=…)', variants=("lead", "lead vandret", "text"),
               tokens=("ratio.panorama", "ratio.wide", "font-size.heading"),
               usage='ed.story_card(articles[0], "lead")'),
        _entry("D Redaktionelle komponenter", "c-article-list", "Article list",
               "Nummereret liste (ol), tekstliste eller kompakt liste (ul).",
               '<div class="ed-grid ed-cards ed-cards--two"><div>' + _variant("Nummereret")
               + ed.article_list(a[:4], level="h4") + "</div><div>" + _variant("Kompakt")
               + ed.article_list(a[:4], variant="compact", level="h4") + "</div></div>",
               function='ed.article_list(articles, variant="numbered" | "text" | "compact")',
               variants=("numbered", "text", "compact"), tokens=("font-size.numeral", "color.stone"),
               usage='ed.article_list(most_read, variant="numbered")'),
        _entry("D Redaktionelle komponenter", "c-article-hero", "Article hero",
               "Brødkrummer, label, titel, undertitel, introtekst og byline; derefter coverbillede med billedtekst – "
               "eller en typografisk åbning uden billede.",
               ed.article_hero(a[0], crumbs=[("Forside", "#sg-top"), ("Guides", "#sg-editorial"), (a[0]["headline"],
                                                                                                    "")], level="h3")
               + _block("Uden billede", ed.article_hero(a[2], level="h3"))
               + _block("Cover (D2.1, guides): fotoet bag overskriften, intro med initial under",
                        f'<div class="sg-bleed">{ed.article_hero(a[1], layout="cover", label="Guide", level="h3")}</div>')
               + _block("Stage (D2.1, eventartikler og portrætter)",
                        f'<div class="sg-bleed">{ed.article_hero(a[3], layout="stage", level="h3")}</div>')
               + _block("Cover uden billede: accentbånd", f'<div class="sg-bleed">'
                        f'{ed.article_hero(a[2], layout="cover", tone="accent", level="h3")}</div>'),
               function='ed.article_hero(article, crumbs=…, layout="standard" | "cover" | "stage", tone=…)',
               variants=("med cover", "uden billede", "cover", "stage"),
               tokens=("font-size.display", "font-size.display-xxl", "ratio.panorama", "border.rule",
                       "component.hero-stage-min-height"),
               usage='ed.article_hero(article, crumbs=[("Forside", "/"), ("Guides", "/articles")], layout="cover")'),
        _entry("D Redaktionelle komponenter", "c-article-body", "Introtekst, pull quote, editorial image og "
                                                               "fact box",
               "Byggesten i artikelteksten: intro med initial, citat (streg eller centreret), billede i tekstbredde, "
               "bred eller fuld bredde, og en faktaboks.",
               article_body + _block("Centreret citat", ed.pull_quote("Det bedste ved byen er de små sale.",
                                                                      "Syntetisk citat", variant="centered"))
               + _block("Billede i bred størrelse, 21:9", ed.figure(sample_image(2, values), size="wide",
                                                                    ratio="panorama", caption="Galleriet")),
               function="ed.intro(…), ed.pull_quote(…), ed.figure(image, size=…, ratio=…), ed.fact_box(title, rows)",
               variants=("intro", "intro med initial", "citat rule", "citat centered", "figure text/wide/full",
                         "fact box"),
               tokens=("font-size.lede", "border.rule", "layout.measure", "radius.surface"),
               usage='ed.figure(article["images"][1], size="wide")'),
        _entry("D Redaktionelle komponenter", "c-gallery", "Image gallery",
               "Kun godkendte billeder, med billedtekst og kreditering. Grid (forskudte formater), feature eller "
               "mosaik (D2.1: asymmetrisk zigzag bred–høj–høj–bred, to kolonner på mobil).",
               ed.gallery(gallery_imgs) + _block("Feature", ed.gallery(gallery_imgs[:3], layout="feature"))
               + _block("Mosaik (D2.1)", ed.gallery(gallery_imgs, layout="mosaic")),
               function='ed.gallery(images, layout="grid" | "feature" | "mosaic")',
               variants=("grid", "feature", "mosaic"),
               tokens=("grid.gap", "ratio.landscape", "ratio.portrait"), usage='ed.gallery(article["images"])',
               phone=ed.gallery(gallery_imgs, layout="mosaic", label="Billedgalleri (mobil)")),
        _entry("D Redaktionelle komponenter", "c-guide", "Guide: nummererede stop og statement-citat (D2.1)",
               "En guide er en ordnet liste af stop: stort accenttal, overskrift, tekst og – når stoppet er et "
               "event – et vandret eventkort. Et statement-citat på accentbåndet bryder rækken; start fortsætter "
               "nummereringen bagefter. Adskiller guides visuelt fra almindelige eventartikler.",
               ed.guide_list(stops, city=city, level="h4")
               + '<div class="ed-on-accent sg-pad">' + ed.pull_quote(
                   "December i byen handler om lys – i parkerne, på torvene og i koncertsalene.", "Syntetisk citat",
                   variant="statement") + "</div>" + ed.guide_list(stops[:1], start=3, city=city, level="h4"),
               function='ed.guide_list(stops, start=…, city=…) · ed.pull_quote(text, cite, variant="statement")',
               variants=("med event", "kun tekst", "start", "statement"),
               tokens=("font-size.display-xl", "border.bar", "color.accent", "font-size.display"),
               usage='ed.guide_list([{"heading": "…", "text": "…", "event": ev}], city=site.city)',
               phone=ed.guide_list(stops[:1], city=city, level="h4")),
        _entry("D Redaktionelle komponenter", "c-related", "Related articles og related events",
               "Afsluttende sektioner med egen overskrift; vises slet ikke, når der intet relateret indhold er.",
               ed.related_articles(a[1:4], level="h4", anchor="sg-related-a")
               + ed.related_events(events[:4], city=city, level="h4", anchor="sg-related-e"),
               function="ed.related_articles(articles), ed.related_events(events, city=…)",
               variants=("text", "standard", "compact"), tokens=("space.section-tight",),
               usage="ed.related_events(data.related(conn, site_id, event, today), city=site.city)"),
        _entry("D Redaktionelle komponenter", "c-section-heading", "Section heading",
               "2 px streg, kicker, serif-overskrift, intro og et videre-link til højre fra 900 px.",
               ed.section_head("Denne weekend", kicker="Kalender", intro="Det næste, der sker i byen.",
                               more_link=("Hele weekenden", "#sg-editorial"), level="h4"),
               function="ed.section_head(title, kicker=…, intro=…, more_link=…, level=…)",
               variants=("med intro", "med link"), tokens=("border.rule", "font-size.heading"),
               usage='ed.section_head("Denne weekend", more_link=("Hele weekenden", "/weekend"))'),
    ))


# -- E discovery -----------------------------------------------------------------------------------------------------

def _discovery(events: list[dict], city: str, values: Mapping[str, str], today: date) -> str:
    cats = [("Klassisk", 14), ("Jazz", 9), ("Kunst", 7), ("Teater", 6), ("Marked", 4), ("Foredrag", 3)]
    imgs = {"Klassisk": sample_image(0, values), "Kunst": sample_image(2, values)}
    quick = [("I aften", "#sg-discovery"), ("Denne weekend", "#sg-discovery"), ("Næste 7 dage", "#sg-discovery")]
    listing_filters = ed.event_filters(categories=cats, action="#sg-discovery", field_prefix="sg-f4", collapsed=True,
                                       periods=True, summary="Filtrér")
    return "".join((
        _entry("E Discovery", "c-category-tiles", "Category tiles",
               "Kategorier fra databasen med antal, som links til den eksisterende listefiltrering (?category=). "
               "Typografiske; med billede, når et godkendt billede findes.",
               ed.category_tiles(cats, active="Jazz") + _block("Med billeder",
                                                               ed.category_tiles(cats[:3], images=imgs))
               + _block("Chips (D2.1): kompakt række til filterbånd, scroller sidelæns på mobil",
                        ed.category_tiles(cats, layout="chips", active="Jazz")),
               function="ed.category_tiles(data.categories(…), images=…, active=…, layout=\"tiles\" | \"chips\")",
               variants=("typografisk", "med billede", "aktiv", "chips"), tokens=("font-size.title-lg", "border.rule"),
               usage="ed.category_tiles(data.categories(conn, site_id, today, days))",
               phone=ed.category_tiles(cats[:4]) + ed.category_tiles(cats, layout="chips")),
        _entry("E Discovery", "c-featured-categories", "Featured categories",
               "De største kategorier som asymmetrisk komposition: én stor, op til tre mindre.",
               ed.featured_categories(cats, images=imgs), function="ed.featured_categories(items, images=…)",
               variants=("med billede", "fallback"), tokens=("ratio.wide", "font-size.heading"),
               usage="ed.featured_categories(cats[:4], images=category_images)"),
        _entry("E Discovery", "c-search", "Search field",
               "GET-formular til den eksisterende søgning (?q=). Stor på forsider, inline i menuer.",
               ed.search_field(action="#sg-discovery", field_id="sg-q1") + _block(
                   "Inline", ed.search_field(action="#sg-discovery", size="inline", field_id="sg-q2")),
               function='ed.search_field(action="/events", value=q, size="large" | "inline")',
               variants=("large", "inline"), tokens=("component.input-height", "color.control"),
               usage='ed.search_field(value=params.get("q", ""))',
               phone=ed.search_field(action="#sg-discovery", field_id="sg-q3")),
        _entry("E Discovery", "c-date-selection", "Date selection",
               "Perioder fra den eksisterende listelogik (?when=today|weekend|week|month). Aktiv periode markeres "
               "med aria-current; andre filtre bevares.",
               ed.date_selection("weekend", base="#sg-discovery", params={"category": "Jazz"}),
               function="ed.date_selection(active, base=…, params=…)", variants=tuple(ed.data.WHEN),
               tokens=("component.touch-target", "radius.control"),
               usage='ed.date_selection(when, params={"category": category})'),
        _entry("E Discovery", "c-filters", "Event filters",
               "Listens filterformular (søg, kategori, periode, sortering) med de eksisterende GET-parametre. Virker "
               "uden JavaScript.",
               ed.event_filters(categories=cats, category="Jazz", when="weekend", action="#sg-discovery",
                                field_prefix="sg-f1")
               + _block("Foldet bag en knap (D2.1, collapsed=True; åbner selv og viser antal, når et filter er aktivt)",
                        ed.event_filters(categories=cats, action="#sg-discovery", field_prefix="sg-f3",
                                         collapsed=True, summary="Filtrér", sort="title"))
               + _block("Med periodechips (periods=True): perioderne først, valgt periode følger formularen",
                        ed.event_filters(categories=cats, action="#sg-discovery", field_prefix="sg-f5",
                                         periods=True, when="weekend")),
               function="ed.event_filters(categories=…, category=…, q=…, when=…, sort=…, collapsed=…, periods=…, "
                        "summary=…)",
               variants=("med søgning", "uden periode", "collapsed", "periods"),
               tokens=("component.input-height", "border.hairline", "radius.control"),
               usage="ed.event_filters(categories=cats, category=category, q=q, when=when, sort=sort)",
               phone=ed.event_filters(categories=cats[:3], action="#sg-discovery", field_prefix="sg-f2")),
        _entry("E Discovery", "c-location", "Location information",
               "Sted, kun verificeret adresse (ellers by) og afstand fra sitets centrum. Intet kort uden godkendelse "
               "af en korttjeneste.",
               '<div class="ed-grid ed-cards"><div class="ed-panel">' + ed.location_info(events[0], city=city)
               + '</div><div class="ed-panel">' + ed.location_info(events[3], city=city) + "</div></div>",
               function="ed.location_info(event, city=…)", variants=("med adresse", "kun by"),
               tokens=("font-size.label", "border.hairline"), usage="ed.location_info(event, city=site.city)"),
        _entry("E Discovery", "c-collections", "Event collections",
               "Navngivne grupper af events: grid, rail (vandret scroll uden JavaScript), rækker eller mosaik. Tom "
               "samling viser en tom-tilstand eller intet.",
               ed.collection("Denne weekend", events[:6], kicker="Rail", layout="rail", level="h4", city=city,
                             more_link=("Hele weekenden", "#sg-discovery"))
               + ed.collection("Senere i kalenderen", events[2:6], kicker="Rækker", layout="rows", level="h4", city=city)
               + ed.collection("Udvalgt", events[:5], kicker="Mosaik", layout="mosaic", level="h4", city=city)
               + ed.collection("Gratis i aften", [], kicker="Tom", level="h4",
                               empty_text="Ingen gratis events i aften. Prøv weekenden."),
               function='ed.collection(title, events, layout="grid" | "rail" | "rows" | "mosaic", empty_text=…)',
               variants=ed.COLLECTION_LAYOUTS[:4], tokens=("grid.gap", "space.section"),
               usage='ed.collection("Denne weekend", weekend, layout="rail", more_link=("Se alle", "/weekend"))'),
        _entry("E Discovery", "c-collections-d21", "Spotlight, plakat-rail, agenda og dagkolonner (D2.1)",
               "Udvalgte events som plakater (spotlight: stor liggende plakat, en høj ved siden af, korte omtaler "
               "under), en rail af plakater, en agenda grupperet efter dag med starttid til lange lister – hver ny "
               "dag starter med en kraftig streg over hele bredden og datoen som stort tal – og "
               "weekendens dage i kolonner med store dagnavne (stablet på mobil).",
               ed.collection("Ugens udvalgte", events[:6], kicker="Spotlight", layout="spotlight", level="h4",
                             city=city, size="display", anchor="sg-col-spotlight")
               + ed.collection("Plakater", events[:6], kicker="Rail · poster", layout="rail", card="poster",
                               level="h4", city=city, anchor="sg-col-posters")
               + ed.collection("Kalender", events, kicker="Agenda", layout="agenda", level="h4", city=city,
                               today=today, anchor="sg-col-agenda")
               + ed.collection("Weekenden", events[:5], kicker="Dage", layout="days", level="h4", city=city,
                               today=today, anchor="sg-col-days"),
               function='ed.collection(title, events, layout="spotlight" | "agenda" | "days", card=…, size=…, '
                        'today=…)',
               variants=ed.COLLECTION_LAYOUTS[4:] + ("card=poster", "size=display"),
               tokens=("border.bar", "component.stamp", "font-size.display", "grid.gap"),
               usage='ed.collection("Alle events", events, layout="agenda", today=today, size="display")',
               phone=ed.collection("Kalender", events[:4], layout="agenda", level="h4", city=city, today=today,
                                   anchor="sg-col-agenda-phone")),
        _entry("E Discovery", "c-quick-stats", "Genvejsknapper og nøgletal (D2.1)",
               "Store genvejsknapper til listens eksisterende perioder (I aften, Denne weekend, Næste 7 dage) – på "
               "accentbåndet i båndets knapfarver – og nøgletal som store tal.",
               '<div class="ed-on-accent sg-pad">' + ed.quick_links(quick) + "</div>"
               + _block("På papir", ed.quick_links(quick, label="Genveje (papir)"))
               + _block("Nøgletal", ed.stats([(128, "kommende events"), (31, "spillesteder"), (0, "aflyste"),
                                               (None, "skjules uden værdi")])),
               function="ed.quick_links(items, label=…) · ed.stats(items)", variants=("accentbånd", "papir", "nøgletal"),
               tokens=("component.button-height", "font-size.body", "font-size.display", "color.on-accent"),
               usage='ed.quick_links([("I aften", "/events?when=today"), ("Denne weekend", "/events?when=weekend"), '
                     '("Næste 7 dage", "/events?when=week")])',
               phone='<div class="ed-on-accent sg-pad">' + ed.quick_links(quick, label="Genveje (mobil)") + "</div>"),
        _entry("E Discovery", "c-page-head", "Kompakt sidetop med filterknap (D2.1)",
               "Toppen af en oversigt: en sidetitel i display-størrelse (langt under heroens), én linje med antal og "
               "en »Filtrér«-knap (øverst til højre fra 600 px), der folder perioder, kategori, søgning og sortering "
               "ud. Revision 2: som bånd i fuld bredde i blæk eller accent – med et godkendt billede dæmpet mod blæk "
               "bag teksten og kreditering; uden billede bliver båndet typografisk.",
               ed.page_head("Events i byen", level="h3", tools_html=listing_filters,
                            meta_html=ed.meta(["<strong>128</strong> kommende events", "<strong>31</strong> spillesteder"]))
               + _block("Bånd med billede (revision 2)", ed.page_head(
                   "Events i byen", level="h3", image=sample_image(0, values),
                   meta_html=ed.meta(["<strong>128</strong> kommende events"]),
                   tools_html=ed.event_filters(categories=cats, action="#sg-discovery", field_prefix="sg-f7",
                                               collapsed=True, periods=True, summary="Filtrér")))
               + _block("Bånd uden billede, accent", ed.page_head("Koncerter", level="h3", tone="accent",
                                                                  meta_html=ed.meta(["<strong>42</strong> koncerter"]))),
               function="ed.page_head(title, meta_html=…, tools_html=ed.event_filters(…, collapsed=True, periods=True, "
                        "summary=\"Filtrér\"), tone=…, image=…)",
               variants=("med filterknap", "uden", "tone=ink", "tone=accent", "image"),
               tokens=("font-size.display", "component.touch-target", "color.inverse", "space.9"),
               usage='ed.page_head("Events i København", meta_html=ed.meta([…]), tone="ink", image=image, '
                     'tools_html=ed.event_filters(categories=cats, collapsed=True, periods=True, summary="Filtrér"))',
               phone=ed.page_head("Events i byen", level="h3", image=sample_image(0, values),
                                  meta_html=ed.meta(["<strong>128</strong> events"]),
                                  tools_html=ed.event_filters(categories=cats[:3], action="#sg-discovery",
                                                              field_prefix="sg-f6", collapsed=True, periods=True,
                                                              summary="Filtrér"))),
    ))


# -- F utilities -----------------------------------------------------------------------------------------------------

def _utilities(events: list[dict], sparse: dict, city: str, values: Mapping[str, str]) -> str:
    timed, dateonly, festival = events[0], events[1], events[6]
    labels = [("Kort", ed.date_label(timed)), ("Lang", ed.date_label(timed, "long")),
              ("Kun dato", ed.date_label(dateonly)), ("Flere dage", ed.date_label(festival)),
              ("Blok", ed.date_label(timed, "block")), ("Stempel (D2.1)", ed.date_label(timed, "stamp"))]
    buttons = (ed.button("Find events", "#sg-utilities") + ed.button("Køb billet", "#sg-utilities", "accent")
               + ed.button("Alle koncerter", "#sg-utilities", "outline") + ed.button("Læs guiden", "#sg-utilities", "text")
               + ed.button("Lille knap", "#sg-utilities", small=True))
    fallbacks = "".join(f'<div class="ed-card">{ed.media({"start": None if r == "square" else festival["start"], "category": "Teater"}, ratio=r)}'
                        f'<p class="ed-caption">Fallback · {e(r)}</p></div>' for r in ("landscape", "portrait", "square"))
    toned = "".join(f'<div class="ed-card">{ed.media({"start": festival["start"], "category": "Koncert"}, ratio="portrait", tone=t)}'
                    f'<p class="ed-caption">Fallback · tone {e(t)} (D2.1)</p></div>' for t in ed.TONES)
    band_demo = (f'<p class="ed-kicker">Kicker</p><p class="ed-title-lg">Overskrift på bånd</p>'
                 + ed.event_meta(timed, city=city) + '<div class="ed-tags">' + ed.tag("Kategori", solid=True)
                 + ed.tag("Tag", "#sg-utilities") + "</div>" + '<div class="ed-actions">'
                 + ed.button("Primær", "#sg-utilities") + ed.button("Outline", "#sg-utilities", "outline")
                 + ed.link("Link", "#sg-utilities") + "</div>")
    bands = "".join(f'<div class="{cls} sg-pad ed-stack">{_variant(label)}{band_demo}</div>'
                    for cls, label in (("ed-inverse", "Blæk (.ed-inverse)"), ("ed-on-accent", "Accent (.ed-on-accent)")))
    ads = (ed.ad_slot("sg-billboard", provider="adsense", preview=True)
           + _block("Inline – mellem dagene i agendaen", ed.ad_slot("sg-inline", format="inline",
                                                                    provider="tradedoubler", preview=True))
           + _block("Rectangle og halfpage – sidekolonne (halfpage 300 × 600 fra 1200 px)",
                    '<div class="ed-grid ed-cards ed-cards--two">'
                    + ed.ad_slot("sg-rectangle", format="rectangle", provider="adsense", preview=True)
                    + ed.ad_slot("sg-halfpage", format="halfpage", provider="tradedoubler", preview=True) + "</div>")
           + _block("Stay22-kort – fuld kolonnebredde", ed.ad_slot("sg-map", format="map", provider="stay22",
                                                                  label="Annonce · Overnatning i nærheden",
                                                                  preview=True))
           + f'<div class="ed-inverse sg-pad">{_variant("Leaderboard på blæk")}'
           + ed.ad_slot("sg-leaderboard", format="leaderboard", preview=True) + "</div>")
    return "".join((
        _entry("F Utility", "c-metadata", "Metadata",
               "Én rolig linje: dato, tid, sted, by (kun når den adskiller sig fra sitets by) og afstand. "
               "Separatorer kommer fra CSS; tomme felter udelades.",
               ed.event_meta(events[3], city=city) + ed.event_meta(sparse) + ed.event_meta(festival, city=city),
               function="ed.event_meta(event, city=…), ed.meta(items)", variants=("fuld", "minimal", "lang tekst"),
               tokens=("font-size.small", "color.text-muted"), usage="ed.event_meta(event, city=site.city)"),
        _entry("F Utility", "c-date-labels", "Date labels",
               "Altid et <time>-element med maskinlæsbar dato. Ukendt tid vises aldrig som 'kl. 00:00'.",
               ed.facts(labels), function='ed.date_label(event, "short" | "long" | "block" | "stamp")',
               variants=("short", "long", "range", "block", "stamp"),
               tokens=("font-size.numeral", "font-size.label", "component.stamp"),
               usage='ed.date_label(event, "block")'),
        _entry("F Utility", "c-venue", "Venue information og location labels",
               "Stednavn og – kun når data-laget har verificeret den – adresse. Lokationslabel med by og afstand.",
               ed.venue_info(timed) + ed.venue_info(festival) + f'<p>{ed.location_label(events[3], city)}</p>',
               function="ed.venue_info(event), ed.location_label(event, city)",
               variants=("med adresse", "kun sted", "lokation"), tokens=("font-weight.strong", "color.text-muted"),
               usage="ed.venue_info(event)"),
        _entry("F Utility", "c-tags", "Tags og markeringer",
               "Kategorier som tags (links med 48 px touch-mål), aktiv tag med aria-current. Markeringer for aflyst, "
               "syntetisk og demo-data.",
               '<div class="ed-tags">' + "".join(ed.tag(x, "#sg-utilities", current=x == "Jazz")
                                                 for x in ("Klassisk", "Jazz", "Kunst", "Teater")) + "</div>"
               + _block("Kategori-chips (D2.1, solid)", '<div class="ed-tags">' + "".join(
                   ed.tag(x, "#sg-utilities" if i else "", solid=True) for i, x in enumerate(("Koncert", "Teater",
                                                                                              "Sport"))) + "</div>")
               + ed.flags({"cancelled": True}) + ed.flags({"synthetic": True}) + ed.flags({"demo": True}),
               function="ed.tag(text, href, current=…, solid=…), ed.flags(item)",
               variants=("tag", "aktiv", "chip", "flag"),
               tokens=("radius.control", "color.control", "color.accent"), usage='ed.tag(cat, f"/events?category={cat}")'),
        _entry("F Utility", "c-buttons", "Buttons og links",
               "Primær (ink), accent (højst én pr. visning), outline, tekst og lille. Eksterne links får ↗ og en "
               "skjult tekst. Usikre adresser (javascript:, http:) bliver aldrig links.",
               f'<div class="ed-actions">{buttons}</div>'
               + f'<div class="ed-inverse sg-pad"><div class="ed-actions">{buttons}</div></div>'
               + '<div class="ed-prose"><p>Et link i brødtekst: <a href="#sg-utilities">læs vores guide</a>. '
               + ed.link("Selvstændigt link", "#sg-utilities") + " · " + ed.more("Se alle events", "#sg-utilities")
               + "</p></div>",
               function='ed.button(text, href, variant, external=…), ed.link(…), ed.more(…)',
               variants=ed.BUTTON_VARIANTS + ("small", "external"),
               tokens=("component.button-height", "radius.control", "color.focus"),
               usage='ed.button("Billetter", event["ticket_url"], "accent", external=True)'),
        _entry("F Utility", "c-dividers", "Dividers",
               "Hårstreg, kraftig streg og ornament.",
               ed.divider() + ed.divider("rule") + ed.divider("ornament"),
               function='ed.divider("hairline" | "rule" | "ornament")', variants=("hairline", "rule", "ornament"),
               tokens=("border.hairline", "border.rule", "color.stone"), usage='ed.divider("ornament")'),
        _entry("F Utility", "c-empty", "Empty states",
               "Typografisk tom-tilstand med valgfri handling – ingen illustration, intet der afhænger af indlæsning.",
               ed.empty_state("Ingen events matcher dine valg", "Prøv en anden kategori eller periode.",
                              action=("Se alle events", "#sg-utilities")),
               function="ed.empty_state(title, text, action=…)", variants=("med handling", "uden"),
               tokens=("font-size.title-lg", "border.hairline"), usage='ed.empty_state("Ingen events i weekenden")'),
        _entry("F Utility", "c-fallbacks", "Indlæsningsuafhængige fallbacks",
               "Server-renderet fallback i alle billedformater: dato, kategori, hårstreg. Siden er komplet uden "
               "JavaScript og uden at et billede indlæses. D2.1: eventkort og artikler får en plakat i blæk eller "
               "accentfarven (tonen vælges deterministisk pr. element).",
               f'<div class="ed-grid ed-cards ed-cards--four">{fallbacks}{toned}</div>',
               function="ed.media(item, ratio=…, tone=…) / ed.fallback(item, tone=…)",
               variants=ed.RATIOS + ed.TONES,
               tokens=("color.paper-deep", "color.rule", "color.stone", "color.inverse", "color.accent"),
               usage='ed.media(event, ratio="portrait", tone=ed.tone_for(event))'),
        _entry("F Utility", "c-bands", "Farvebånd (D2.1)",
               "Sektioner i blæk eller brandets accentfarve. Alle tekster, chips, knapper, links og fokusringe "
               "skifter til de afledte farver, der holder WCAG AA på båndet – også når et site har sin egen accent.",
               f'<div class="ed-grid ed-cards ed-cards--two">{bands}</div>',
               function='<section class="ed-section ed-inverse"> · <section class="ed-section ed-on-accent">',
               variants=("ed-inverse", "ed-on-accent", "ed-section--strip"),
               tokens=("color.inverse", "color.on-inverse", "color.accent", "color.on-accent",
                       "color.accent-on-inverse"),
               usage='f\'<section class="ed-section ed-on-accent">{ed.quick_links(links)}</section>\''),
        _entry("F Utility", "c-ads", "Annoncepladser (revision 2)",
               "Reserveret, mærket plads til AdSense, Stay22 og Tradedoubler i standardstørrelser pr. skærmbredde, "
               "så siden ikke hopper, når annoncen indlæses. Mærket »Annonce« vises altid. Komponenten henter intet "
               "selv: placering, format og udbyder er data-attributter til den senere integration. Forhåndsvisningen "
               "viser formatet og størrelsen ved den aktuelle bredde.",
               ads, function='ed.ad_slot(placement, format="billboard" | …, provider=…, label="Annonce", preview=…)',
               variants=tuple(ed.AD_FORMATS) + tuple(ed.AD_PROVIDERS),
               tokens=("color.paper-deep", "color.control", "font-size.label", "space.2"),
               usage='ed.collection("Alle events", events, layout="agenda", insert_every=3, inserts=['
                     'ed.ad_slot("events-agenda-1", format="inline", provider="adsense")])',
               phone='<div class="ed-stack">' + ed.ad_slot("sg-billboard-phone", provider="adsense", preview=True)
               + ed.ad_slot("sg-map-phone", format="map", provider="stay22", preview=True) + "</div>"),
    ))


# -- images, layout, tokens ------------------------------------------------------------------------------------------

def _images(values: Mapping[str, str]) -> str:
    uses = {"panorama": ("Artikelcover, cover-hero, lead fra 900 px", "hero (1920 px)"),
            "wide": ("Feature-kort, editorial hero, lead på mobil", "hero / card"),
            "landscape": ("Standardkort, split-hero, horizontal", "card (960 px)"),
            "portrait": ("Portræt-, editorial- og image-led-kort", "card (960 px)"),
            "square": ("Kompakte kort, miniaturer", "thumb (480 px)")}
    tiles = "".join(
        f'<div class="ed-card">{ed.media({"image": sample_image(i % 6, values)}, ratio=ratio)}<div class="ed-card-body">'
        f'<p class="ed-title-sm">{e(ratio)} · {e(dt.TOKENS["ratio." + ratio].default)}</p>'
        f'<p class="ed-caption">{e(uses[ratio][0])}</p></div></div>' for i, ratio in enumerate(ed.RATIOS))
    rows = "".join(f'<tr><td><code>ratio.{e(r)}</code></td><td>{e(dt.TOKENS["ratio." + r].default)}</td>'
                   f'<td>{e(u)}</td><td>{e(v)}</td></tr>' for r, (u, v) in uses.items())
    rights = (("Godkendt, dokumenteret, gyldig og tilladt på sitet", "Billedet vises (WebP/JPEG, srcset, alt-tekst, "
               "kreditering)"),
              ("Ukendte rettigheder", "Data-laget leverer intet billede → designet fallback"),
              ("Afventer, afvist eller tilbagekaldt", "Intet billede → fallback"),
              ("Udløbet (udløbsdato passeret)", "Intet billede → fallback; filen serveres heller ikke"),
              ("Godkendt, men ikke til dette site", "Intet billede på dette site → fallback"))
    rights_rows = "".join(f"<tr><td>{e(a)}</td><td>{e(b)}</td></tr>" for a, b in rights)
    return (_variant("Fem formater · beskæres med object-fit: cover, motiv i midten")
            + f'<div class="ed-grid ed-cards">{tiles}</div>'
            + '<div class="sg-block"><div class="sg-table-wrap"><table class="sg-table"><thead><tr><th>Token</th>'
              '<th>Format</th><th>Bruges til</th><th>Media Engine-variant</th></tr></thead>'
            + f"<tbody>{rows}</tbody></table></div></div>"
            + '<div class="sg-block"><h3 class="ed-title-lg">Rettigheder bestemmer, hvad komponenterne får</h3>'
              '<p class="sg-note">Komponenterne vurderer aldrig rettigheder selv: data-laget (media/public.py) leverer '
              'kun billeder, der er godkendt, dokumenterede, ikke udløbet og tilladt på netop dette site – ellers '
              'None, og komponenten viser sin fallback.</p><div class="sg-table-wrap"><table class="sg-table"><thead>'
            + f"<tr><th>Rettighedsstatus</th><th>Resultat i komponenten</th></tr></thead><tbody>{rights_rows}</tbody>"
              "</table></div></div>")


def _layout(r: dt.Resolved) -> str:
    cols = "".join(f'<div class="sg-col">{i}</div>' for i in range(1, 13))
    rules = (("Mobil", "0", "4", "Én kolonne, fold-ud-menu, heroes stables, kort i fuld bredde."),
             ("sm", f'{dt.BREAKPOINTS["sm"]} px', "8", "To kort pr. række, faktalister i to kolonner."),
             ("md", f'{dt.BREAKPOINTS["md"]} px', "8", "Desktopmenu og sekundær menu, splits 5/3, editorial overlap, "
                                                    "plakat-hero 3/5, rækker med kategori til højre."),
             ("lg", f'{dt.BREAKPOINTS["lg"]} px', "12", "Splits 8/4 og 7/5, tre eller fire kort pr. række, forskudt "
                                                     "rytme, editorial hero 8/6 med overlap."),
             ("Komponent", "beholderen", "–", "Horizontal-kort, gallerier, kategorifliser, filtre og søgefelt "
                                              "tilpasser sig deres beholder (flex-wrap/auto-fit) uden breakpoints."))
    rule_rows = "".join(f"<tr><td>{e(a)}</td><td>{e(b)}</td><td>{e(n)}</td><td>{e(t)}</td></tr>" for a, b, n, t in rules)
    spaces = "".join(f'<div class="sg-space"><code>space.{n}</code><div class="sg-space-bar sg-space-bar--{n}"></div>'
                     f'</div>' for n in (*range(1, 11), "section", "gutter"))
    shapes = "".join(f'<div class="sg-shape sg-shape--{k}"><code>{e(t)}</code></div>' for k, t in (
        ("media", f'radius.media {r.values["radius.media"]}'), ("surface", f'radius.surface {r.values["radius.surface"]}'),
        ("control", f'radius.control {r.values["radius.control"]}'), ("rule", "border.rule"),
        ("focus", "border.focus")))
    components = "".join(f'<tr><td><code>{e(t.name)}</code></td><td>{e(r.values[t.name])}</td><td>{e(t.description)}'
                         "</td></tr>" for t in dt.TOKENS.values() if t.name.startswith("component."))
    return (_variant("Aktuelt breakpoint (ændr vinduets bredde)") + '<p><span class="sg-bp"></span></p>'
            + _block("Kolonner: 4 / 8 / 12", f'<div class="ed-grid sg-columns">{cols}</div>')
            + _block("Split 8/4 (lg) · 5/3 (md) · stablet på mobil",
                     '<div class="ed-grid ed-split"><div class="ed-split-main sg-box sg-box--tall">Hovedindhold</div>'
                     '<div class="ed-split-aside sg-box sg-box--tall">Sidekolonne</div></div>')
            + _block("Kortrytme: 1 / 2 / 3 pr. række, forskudt midterkolonne",
                     '<div class="ed-grid ed-cards ed-cards--stagger">'
                     + "".join(f'<div class="sg-box">Kort {i}</div>' for i in range(1, 7)) + "</div>")
            + '<div class="sg-block"><h3 class="ed-title-lg">Responsive regler</h3><div class="sg-table-wrap"><table '
              'class="sg-table"><thead><tr><th>Niveau</th><th>Fra</th><th>Kolonner</th><th>Ændringer</th></tr>'
            + f"</thead><tbody>{rule_rows}</tbody></table></div><p class=\"sg-note\">Mobilrammerne i oversigten "
              "simulerer 375 px med telefonens token-værdier; den autoritative test er en ægte 375 px-viewport.</p></div>"
            + f'<div class="sg-block"><h3 class="ed-title-lg">Afstande</h3>{spaces}</div>'
            + '<div class="sg-block"><h3 class="ed-title-lg">Radius og streger</h3><div class="ed-grid ed-cards '
              f'ed-cards--four">{shapes}</div></div>'
            + '<div class="sg-block"><h3 class="ed-title-lg">Komponentmål</h3><div class="sg-table-wrap"><table '
              'class="sg-table"><thead><tr><th>Token</th><th>Værdi</th><th>Brug</th></tr></thead>'
            + f"<tbody>{components}</tbody></table></div></div>")


def _tokens(r: dt.Resolved) -> str:
    rows = "".join(
        f'<tr><td><code>{e(t.name)}</code></td><td><code>{e(t.var)}</code></td><td><code>{e(r.values[t.name])}</code>'
        f'</td><td>{e(t.group)}</td><td>{"Ja" if t.overridable else "Nej"}</td><td>{e(_source(r.sources[t.name]))}'
        f"</td><td>{e(t.description)}</td></tr>" for t in dt.TOKENS.values())
    return ('<div class="sg-table-wrap"><table class="sg-table"><thead><tr><th>Token</th><th>CSS-variabel</th>'
            '<th>Værdi</th><th>Gruppe</th><th>Kan overskrives</th><th>Kilde</th><th>Beskrivelse</th></tr></thead>'
            f"<tbody>{rows}</tbody></table></div>")


def _overview(catalogue: list[tuple[str, str, str, str]]) -> str:
    groups: dict[str, list[tuple[str, str, str]]] = {}
    for group, name, function, anchor in catalogue:
        groups.setdefault(group, []).append((name, function, anchor))
    blocks = "".join(
        f'<div class="sg-overview-group"><h3 class="ed-title">{e(group)}</h3><ul>'
        + "".join(f'<li><a href="#{e(anchor)}">{e(name)}</a><code>{e(function.split("(")[0])}</code></li>'
                  for name, function, anchor in items) + "</ul></div>" for group, items in groups.items())
    return f'<div class="sg-overview">{blocks}</div>'


def render(*, site, brand: Mapping[str, Any], resolved: dt.Resolved, today: date, mode: str,
           assets: Mapping[str, str], accent: str = "") -> str:
    """The complete showcase. ``mode`` is "site" (the site's brand tokens) or "defaults"; ``accent`` "legacy"
    previews the site's current brand colour as accent (nothing is stored). Each render (also concurrent ones on
    the threaded server) collects its own component catalogue."""
    catalogue: list[tuple[str, str, str, str]] = []
    token = _CATALOGUE.set(catalogue)
    try:
        return _page(catalogue, site=site, brand=brand, resolved=resolved, today=today, mode=mode, assets=assets,
                     accent=accent)
    finally:
        _CATALOGUE.reset(token)


def _page(catalogue: list[tuple[str, str, str, str]], *, site, brand: Mapping[str, Any], resolved: dt.Resolved,
          today: date, mode: str, assets: Mapping[str, str], accent: str) -> str:
    name = site.name or site.domain
    city = site.city or name
    values = resolved.values
    events = sample_events(today, values)
    sparse = sparse_event(today)
    articles = sample_articles(today, city, values)
    nav = [("Forside", "#sg-top"), ("Komponenter", "#sg-overview"), ("Events", "#sg-events"),
           ("Guides", "#sg-editorial")]
    shown = ("globale defaults" if mode == "defaults" else f"{name}s brandprofil") + (
        " med sitets nuværende brandfarve som accent (preview)" if accent == "legacy" else "")
    switch = (ed.button(f"Vis med {name}s brand", "/_design", "outline" if mode == "site" and not accent else "primary",
                        small=True)
              + ed.button("Vis globale defaults", "/_design?tokens=defaults", "outline" if mode == "defaults"
                          else "primary", small=True)
              + ed.button("Preview: sitets brandfarve som accent", "/_design?accent=legacy",
                          "outline" if accent == "legacy" else "primary", small=True))
    notice = ""
    if resolved.problems:
        notice = ('<div class="sg-notice" role="status"><p class="ed-kicker">Fallback brugt</p><p>Ugyldige eller '
                  'ulæselige brandværdier er erstattet af standardværdier:</p><ul>'
                  + "".join(f"<li>{e(p['message'])}</li>" for p in resolved.problems) + "</ul></div>")
    sections = [
        ("sg-principles", "Principper", "Grundlag", "Syv regler, som alle komponenter følger.",
         '<div class="ed-grid ed-cards">' + "".join(
             f'<div class="sg-principle"><p class="ed-numeral">{i:02d}</p><h3 class="ed-title">{e(t)}</h3>'
             f'<p class="ed-body">{e(text)}</p></div>' for i, (t, text) in enumerate(PRINCIPLES, 1)) + "</div>",
         "ed-section--deep"),
        ("sg-colors", "Farver og accenter", "Grundlag", "Fem grundfarver; brandprofiler overskriver dem, resten "
                                                      "afledes.", _colors(resolved, events, brand), ""),
        ("sg-type", "Typografi", "Grundlag", "Serif til overskrifter, sans-serif til læsning og interface.",
         _type(resolved, city, events), "ed-section--surface"),
        ("sg-navigation", "Navigation", "A", "Header, mobilmenu, breadcrumbs, footer og sociale links.",
         _navigation(brand, values, name), ""),
        ("sg-hero", "Hero", "B", "Editorial, featured event, typografisk, xl og stage – alle fungerer uden billeder.",
         _heroes(events, city, today, values), "ed-section--deep"),
        ("sg-events", "Eventkomponenter", "C", "Ti varianter; titel, dato, sted, by, kategori, billede og "
                                              "verificeret billetlink.", _event_cards(events, sparse, city), ""),
        ("sg-editorial", "Redaktionelle komponenter", "D", "Byggesten til artikler og redaktionelle forsider.",
         _editorial(articles, events, city, values), "ed-section--surface"),
        ("sg-discovery", "Discovery", "E", "Find vej i kalenderen med eksisterende søge- og filterlogik.",
         _discovery(events, city, values, today), ""),
        ("sg-utilities", "Utility", "F", "Små byggesten, som alle andre komponenter bruger.",
         _utilities(events, sparse, city, values), "ed-section--deep"),
        ("sg-images", "Billeder og Media Engine", "Grundlag", "Formater fra tokens; rettigheder fra Media Engine.",
         _images(values), ""),
        ("sg-layout", "Layout og responsivitet", "Grundlag", "12-kolonne grid, asymmetriske kompositioner, luft.",
         _layout(resolved), "ed-section--surface"),
        ("sg-tokens", "Alle tokens", "Grundlag", f"{len(dt.TOKENS)} tokens med værdi og kilde for {name}.",
         _tokens(resolved), ""),
    ]
    rendered = [_section(anchor, title, kicker, intro, body, cls) for anchor, title, kicker, intro, body, cls in sections]
    toc = "".join(f'<li><a href="#{a}">{e(t)}</a></li>' for a, t in SECTIONS)
    intro_html = (f'<section class="ed-section ed-section--tight" id="sg-top"><div class="ed-container sg-intro">'
                  f'<p class="ed-kicker">Designsystem · Editorial / Premium · komponentbibliotek</p><h1 class="ed-display">'
                  f'Event Universe designsystem {e(resolved.design_version)}</h1><p class="ed-lede">Alle komponenter i '
                  f'det fælles bibliotek – her vist med {e(shown)}. Alt indhold på siden er syntetisk.</p>'
                  + ed.meta([f"Design {e(resolved.design_version)} · i udvikling", e(name), f"{len(catalogue)} komponenter",
                             '<span class="sg-bp"></span>'])
                  + f'<div class="ed-actions">{switch}</div>{notice}<ol class="sg-toc">{toc}</ol></div></section>')
    overview = _section("sg-overview", "Komponentoversigt", "Indhold", "Alle komponenter efter gruppe, med "
                        "funktion i public/editorial.py.", _overview(catalogue), "ed-section--deep")
    head = ('<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta name="robots" content="noindex, nofollow">'
            f'<title>Designsystem {e(resolved.design_version)} · {e(name)} (syntetisk indhold)</title>'
            + "".join(f'<link rel="stylesheet" href="{e(assets[k])}">' for k in ("tokens", "editorial", "styleguide")))
    images = brand.get("image_style") if brand.get("image_style") in ds.IMAGE_STYLES else "natural"
    top_nav = ed.masthead(brand, nav, "#sg-top", home="#sg-top", secondary=[("Tokens", "#sg-tokens"),
                                                                            ("Billeder", "#sg-images")])
    return (f'<!doctype html><html lang="da"><head>{head}</head><body class="ed sg images-{images}" '
            f'data-design="{e(resolved.design_version)}"><div class="sg-banner" role="note">Styleguide · syntetisk '
            'indhold · ikke offentlig · design 2.0 i udvikling</div><a class="ed-skip" href="#sg-main">Spring til '
            f'indhold</a>{top_nav}<main id="sg-main">{intro_html}{overview}{"".join(rendered)}</main>'
            + ed.footer(brand, name, nav, year=today.year, tagline="Syntetisk sidefod til designgennemgang.",
                        home="#sg-top")
            + "</body></html>")
