"""Central design system for every Event site: shared components (versioned in code) and brand profiles (versioned
configuration per site). Components only reference design tokens (CSS custom properties); a brand supplies token
values. A component change therefore reaches every site using that design version, while a brand change reaches
only the scope it was made for. Fonts are system font stacks only: no external font service."""
from __future__ import annotations

import re
from html import escape
from typing import Any, Mapping, Sequence

COLOR_KEYS = ("primary", "secondary", "background", "surface", "text", "muted", "border")
FONT_STACKS = {
    "system": 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif',
    "humanist": '"Segoe UI", Candara, "Trebuchet MS", sans-serif',
    "geometric": 'Avenir, Montserrat, Corbel, "URW Gothic", sans-serif',
    "serif": 'Charter, "Bitstream Charter", "Sitka Text", Cambria, Georgia, serif',
    "mono": 'ui-monospace, "Cascadia Code", Consolas, monospace',
    # Editorial design 2.0 (D1): installed serif display faces with optical sizes first, then common fallbacks.
    "editorial-serif": '"Iowan Old Style", "Sitka Heading", "Sitka Text", Charter, "Bitstream Charter", '
                       '"Palatino Linotype", Palatino, ui-serif, "Noto Serif", Georgia, serif',
    "neo-grotesk": '"Segoe UI Variable Text", "Segoe UI", -apple-system, BlinkMacSystemFont, "Helvetica Neue", '
                   'Roboto, "Noto Sans", Arial, sans-serif',
}
IMAGE_STYLES = ("natural", "duotone", "monochrome")
VARIANTS = ("default", "compact", "editorial")
LAYOUT = {"hero": ("image", "split", "minimal"), "cards": ("rounded", "sharp", "outline"),
          "background": ("plain", "tinted", "pattern")}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

BASE_BRAND: dict[str, Any] = {
    "name": "Event Universe", "logo_text": "Event", "logo_url": "",
    "colors": {"primary": "#1f4fd6", "secondary": "#f2c94c", "background": "#ffffff", "surface": "#f3f5f8",
               "text": "#14202b", "muted": "#566370", "border": "#d3dae2"},
    "typography": {"body": "system", "heading": "system", "scale": 1.0},
    "image_style": "natural", "variant": "default",
    "layout": {"hero": "image", "cards": "rounded", "background": "plain"},
}

COMPONENTS = ("header", "navigation", "footer", "event_card", "event_detail", "article_card", "search_results",
              "filters", "button", "form", "layout", "typography")

# Each design version pins a version of every shared component and a token set ("legacy": brand colours and fonts
# via tokens_css; "editorial": design_tokens). "preview" versions can be enabled per site or group (staged rollout)
# before the global default moves; "development" versions are shown only in the style guide (/_design) and cannot
# be selected; "retired" versions cannot be selected.
DESIGN_VERSIONS: dict[str, dict[str, Any]] = {
    "1.0": {"status": "stable", "released": "2026-11-14", "tokens": "legacy",
            "components": {name: "1.0" for name in COMPONENTS},
            "notes": "First shared design: header, navigation, footer, event cards and detail, articles, search, "
                     "filters, buttons, forms, responsive grid."},
    "1.1": {"status": "preview", "released": "2026-11-14", "tokens": "legacy",
            "components": {**{name: "1.0" for name in COMPONENTS}, "event_card": "1.1"},
            "notes": "Event card 1.1 shows the category chip and the venue on their own line."},
    "2.0": {"status": "development", "released": "", "tokens": "editorial",
            "components": {name: "2.0" for name in COMPONENTS},
            "notes": "Editorial / Premium (Design D1 foundation): editorial token set (Ivory, White, Ink, Stone, "
                     "Accent; serif display, sans text), editorial components and style guide. Style guide only "
                     "until D2 builds the pages and moves it to preview."},
}
DEFAULT_DESIGN_VERSION = "1.0"
SELECTABLE_STATUSES = ("stable", "preview")


# -- validation ------------------------------------------------------------------------------------------------------

def _luminance(color: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return round((la + 0.05) / (lb + 0.05), 2)


def on_color(background: str, text: str) -> str:
    """Readable text colour on a filled element (buttons): white or the brand text colour."""
    return "#ffffff" if contrast("#ffffff", background) >= contrast(text, background) else text


def validate_brand(brand: Mapping[str, Any], *, partial: bool = False) -> list[dict]:
    """Errors block activation; warnings are shown. ``partial`` checks only the keys present (scope overrides);
    the merged brand of every affected site is always validated in full before activation."""
    problems: list[dict] = []

    def error(message: str) -> None:
        problems.append({"level": "error", "message": message})

    allowed = {"name", "logo_text", "logo_url", "colors", "typography", "image_style", "variant", "layout", "tokens",
               "identity"}
    for key in brand:
        if key not in allowed:
            error(f"unknown brand field {key!r}")
    if "identity" in brand:  # Site Management M1: site information on the brand profile
        from .site_management import identity
        problems += identity.validate(brand["identity"])
    layout = brand.get("layout", {})
    if not isinstance(layout, Mapping):
        error("layout must be a set of choices")
        layout = {}
    for key, value in layout.items():
        if key not in LAYOUT or value not in LAYOUT[key]:
            error(f"layout.{key} must be one of {', '.join(LAYOUT.get(key, ()))}" if key in LAYOUT
                  else f"unknown layout option {key!r}")
    for key in ("name", "logo_text"):
        if key in brand or not partial:
            value = brand.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > 60:
                error(f"{key} must be 1-60 characters")
    if "logo_url" in brand or not partial:
        url = brand.get("logo_url", "")
        if not isinstance(url, str) or len(url) > 300 or (url and not (url.startswith("/") and not url.startswith("//")
                                                                     or url.startswith("https://"))):
            error("logo_url must be empty, a site path (/…) or an https:// address")
    colors = brand.get("colors", {} if partial else None)
    if not isinstance(colors, Mapping):
        error("colors must be a set of named colours")
        colors = {}
    for key in colors:
        if key not in COLOR_KEYS:
            error(f"unknown colour {key!r}")
    for key in COLOR_KEYS:
        if key in colors or not partial:
            if not isinstance(colors.get(key), str) or not _HEX.match(colors.get(key, "")):
                error(f"colour {key} must be #rrggbb")
    typography = brand.get("typography", {} if partial else None)
    if not isinstance(typography, Mapping):
        error("typography must be a set of choices")
        typography = {}
    for key in ("body", "heading"):
        if (key in typography or not partial) and typography.get(key) not in FONT_STACKS:
            error(f"typography.{key} must be one of {', '.join(FONT_STACKS)}")
    if "scale" in typography or not partial:
        scale = typography.get("scale")
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0.85 <= scale <= 1.25:
            error("typography.scale must be between 0.85 and 1.25")
    if ("image_style" in brand or not partial) and brand.get("image_style") not in IMAGE_STYLES:
        error(f"image_style must be one of {', '.join(IMAGE_STYLES)}")
    if ("variant" in brand or not partial) and brand.get("variant") not in VARIANTS:
        error(f"variant must be one of {', '.join(VARIANTS)}")
    if "tokens" in brand:  # editorial design-token overrides (design_tokens.OVERRIDABLE)
        from . import design_tokens
        problems += design_tokens.validate_overrides(brand["tokens"])
    if not partial and not [p for p in problems if p["level"] == "error"]:
        c = brand["colors"]
        for fg, bg, minimum, what in ((c["text"], c["background"], 4.5, "text on background"),
                                      (c["text"], c["surface"], 4.5, "text on surface"),
                                      (on_color(c["primary"], c["text"]), c["primary"], 4.5, "button text on primary")):
            ratio = contrast(fg, bg)
            if ratio < minimum:
                error(f"{what} contrast {ratio}:1 is below WCAG AA {minimum}:1")
        ratio = contrast(c["muted"], c["background"])
        if ratio < 4.5:
            problems.append({"level": "warning", "message": f"muted text contrast {ratio}:1 is below 4.5:1"})
        from . import design_tokens
        problems += design_tokens.validate_palette(brand)
    return problems


def validate_design(data: Mapping[str, Any]) -> list[dict]:
    version = data.get("version")
    if set(data) != {"version"}:
        return [{"level": "error", "message": "design configuration has exactly one field: version"}]
    if version not in DESIGN_VERSIONS:
        return [{"level": "error", "message": f"unknown design version {version!r}"}]
    if DESIGN_VERSIONS[version]["status"] == "retired":
        return [{"level": "error", "message": f"design version {version} is retired"}]
    if DESIGN_VERSIONS[version]["status"] == "development":
        return [{"level": "error", "message": f"design version {version} is in development and can only be viewed "
                                              "in the style guide"}]
    if DESIGN_VERSIONS[version]["status"] == "preview":
        return [{"level": "warning", "message": f"design version {version} is a preview version"}]
    return []


# -- theme -----------------------------------------------------------------------------------------------------------

def tokens_css(brand: Mapping[str, Any], selector: str = ":root") -> str:
    """Brand token values only (the public website's shared stylesheet reads nothing else)."""
    c, t = brand["colors"], brand["typography"]

    def safe(value: str) -> str:
        return re.sub(r"[^#0-9a-zA-Z ,\-\"\.]", "", value)

    tokens = {
        "--eu-primary": c["primary"], "--eu-on-primary": on_color(c["primary"], c["text"]),
        "--eu-secondary": c["secondary"], "--eu-on-secondary": on_color(c["secondary"], c["text"]),
        "--eu-bg": c["background"], "--eu-surface": c["surface"], "--eu-text": c["text"], "--eu-muted": c["muted"],
        "--eu-border": c["border"], "--eu-font-body": FONT_STACKS[t["body"]],
        "--eu-font-heading": FONT_STACKS[t["heading"]], "--eu-scale": str(float(t["scale"])),
    }
    return f"{selector} {{" + "".join(f"{k}: {safe(v)};" for k, v in tokens.items()) + "}\n"


def token_set(design_version: str) -> str:
    return DESIGN_VERSIONS.get(design_version, {}).get("tokens", "legacy")


def theme_tokens_css(brand: Mapping[str, Any], design_version: str, selector: str = ":root") -> str:
    """A site's /assets/theme.css: the legacy brand tokens for 1.x (byte-identical to tokens_css), the editorial
    token set (plus 1.x aliases) for editorial design versions. Unknown versions fall back to the legacy tokens."""
    if token_set(design_version) == "editorial":
        from . import design_tokens
        return design_tokens.css(design_tokens.resolve(design_version, brand), selector)
    return tokens_css(brand, selector)


def theme_css(brand: Mapping[str, Any], design_version: str, scope: str) -> str:
    """Brand tokens for one site, scoped to ``scope`` (a CSS selector), followed by the shared component CSS of the
    design version. Values are validated before activation; they are escaped here again as defence in depth."""
    c = brand["colors"]
    t = brand["typography"]

    def safe(value: str) -> str:
        return re.sub(r"[^#0-9a-zA-Z ,\-\"\.]", "", value)

    tokens = {
        "--eu-primary": c["primary"], "--eu-on-primary": on_color(c["primary"], c["text"]),
        "--eu-secondary": c["secondary"], "--eu-bg": c["background"], "--eu-surface": c["surface"],
        "--eu-text": c["text"], "--eu-muted": c["muted"], "--eu-border": c["border"],
        "--eu-font-body": FONT_STACKS[t["body"]], "--eu-font-heading": FONT_STACKS[t["heading"]],
        "--eu-scale": str(float(t["scale"])),
    }
    root = f"{scope} {{" + "".join(f"{k}: {safe(v)};" for k, v in tokens.items()) + "}\n"
    return root + component_css(design_version, scope)


def component_css(design_version: str, scope: str) -> str:
    components = DESIGN_VERSIONS[design_version]["components"]
    s = scope
    css = [
        f"{s} {{background: var(--eu-bg); color: var(--eu-text); font-family: var(--eu-font-body); "
        f"font-size: calc(1rem * var(--eu-scale)); line-height: 1.5; border: 1px solid var(--eu-border); "
        f"border-radius: 12px; overflow: hidden;}}",
        f"{s} h1, {s} h2, {s} h3 {{font-family: var(--eu-font-heading); line-height: 1.2; margin: 0 0 .4em;}}",
        f"{s} a {{color: var(--eu-primary);}}",
        f"{s} .eu-header {{display: flex; align-items: center; justify-content: space-between; gap: 1rem; "
        f"padding: .9rem 1.2rem; background: var(--eu-surface); border-bottom: 3px solid var(--eu-secondary);}}",
        f"{s} .eu-logo {{font-family: var(--eu-font-heading); font-weight: 800; font-size: 1.35em; "
        f"color: var(--eu-text); text-decoration: none;}}",
        f"{s} .eu-logo img {{height: 2rem; display: block;}}",
        f"{s} .eu-nav {{display: flex; flex-wrap: wrap; gap: .9rem;}}",
        f"{s} .eu-nav a {{color: var(--eu-text); text-decoration: none; font-weight: 600;}}",
        f"{s} .eu-main {{padding: 1.2rem;}}",
        f"{s} .eu-grid {{display: grid; gap: 1rem; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));}}",
        f"{s} .eu-card {{background: var(--eu-surface); border: 1px solid var(--eu-border); border-radius: 10px; "
        f"padding: .9rem; display: flex; flex-direction: column; gap: .3rem;}}",
        f"{s} .eu-card .eu-when {{color: var(--eu-muted); font-size: .9em;}}",
        f"{s} .eu-chip {{align-self: flex-start; background: var(--eu-secondary); color: var(--eu-text); "
        f"border-radius: 999px; padding: 0 .6em; font-size: .8em; font-weight: 700;}}",
        f"{s} .eu-btn {{display: inline-block; background: var(--eu-primary); color: var(--eu-on-primary); "
        f"border: 0; border-radius: 8px; padding: .5em 1em; font-weight: 700; text-decoration: none;}}",
        f"{s} .eu-filters, {s} .eu-form {{display: flex; flex-wrap: wrap; gap: .6rem; margin: 0 0 1rem;}}",
        f"{s} .eu-filters span, {s} .eu-input {{border: 1px solid var(--eu-border); border-radius: 999px; "
        f"padding: .25em .8em; background: var(--eu-bg);}}",
        f"{s} .eu-article {{border-left: 4px solid var(--eu-primary); padding-left: .8rem;}}",
        f"{s} .eu-detail {{display: grid; gap: .5rem;}}",
        f"{s} .eu-footer {{padding: .9rem 1.2rem; color: var(--eu-muted); background: var(--eu-surface); "
        f"border-top: 1px solid var(--eu-border); font-size: .85em;}}",
        f"@media (max-width: 640px) {{{s} .eu-header {{flex-direction: column; align-items: flex-start;}}}}",
    ]
    if components["event_card"] == "1.1":
        css.append(f"{s} .eu-card .eu-venue {{font-weight: 600;}}")
    return "\n".join(css) + "\n"


# -- shared components (HTML; every value escaped) -------------------------------------------------------------------

def _e(value: Any) -> str:
    return escape("" if value is None else str(value), quote=True)


def header(brand: Mapping[str, Any], nav: Sequence[tuple[str, str]]) -> str:
    logo = (f'<img src="{_e(brand["logo_url"])}" alt="{_e(brand["logo_text"])}">' if brand.get("logo_url")
            else _e(brand["logo_text"]))
    links = "".join(f'<a href="{_e(href)}">{_e(text)}</a>' for text, href in nav)
    return (f'<header class="eu-header"><a class="eu-logo" href="/">{logo}</a>'
            f'<nav class="eu-nav" aria-label="Main">{links}</nav></header>')


def footer(brand: Mapping[str, Any], site_name: str) -> str:
    return (f'<footer class="eu-footer">{_e(site_name)} · part of the Event Universe network · '
            f'events are verified before they are shown</footer>')


def event_card(event: Mapping[str, Any], design_version: str) -> str:
    version = DESIGN_VERSIONS[design_version]["components"]["event_card"]
    title = _e(event.get("title"))
    when = _e(event.get("when") or "")
    venue = _e(event.get("venue") or "")
    if version == "1.1":
        chip = f'<span class="eu-chip">{_e(event["category"])}</span>' if event.get("category") else ""
        return (f'<article class="eu-card" data-component="event_card" data-version="1.1">{chip}<h3>{title}</h3>'
                f'<div class="eu-venue">{venue}</div><div class="eu-when">{when}</div></article>')
    return (f'<article class="eu-card" data-component="event_card" data-version="1.0"><h3>{title}</h3>'
            f'<div class="eu-when">{when}{" · " + venue if venue else ""}</div></article>')


def event_detail(event: Mapping[str, Any], *, ticket_links: bool) -> str:
    ticket = (f'<a class="eu-btn" href="{_e(event["ticket_url"])}" rel="nofollow">Billetter</a>'
              if ticket_links and str(event.get("ticket_url") or "").startswith("https://") else "")
    return (f'<section class="eu-detail" data-component="event_detail"><h1>{_e(event.get("title"))}</h1>'
            f'<div class="eu-when">{_e(event.get("when"))}</div><div>{_e(event.get("venue"))}</div>{ticket}</section>')


def article_card(article: Mapping[str, Any]) -> str:
    return (f'<article class="eu-article" data-component="article_card"><h3>{_e(article.get("headline"))}</h3>'
            f'<p>{_e(article.get("summary"))}</p></article>')


def filters(categories: Sequence[str]) -> str:
    return ('<div class="eu-filters" data-component="filters">'
            + "".join(f"<span>{_e(c)}</span>" for c in categories) + "</div>")


def search_form() -> str:
    return ('<form class="eu-form" data-component="form" role="search" action="/search" method="get">'
            '<input class="eu-input" type="search" name="q" placeholder="Søg i events" aria-label="Søg">'
            '<button class="eu-btn" type="submit">Søg</button></form>')


def search_results(query: str, events: Sequence[Mapping[str, Any]], design_version: str) -> str:
    cards = "".join(event_card(e, design_version) for e in events)
    return (f'<section data-component="search_results"><h2>{len(events)} resultater for “{_e(query)}”</h2>'
            f'<div class="eu-grid">{cards}</div></section>')
