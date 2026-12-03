"""Design tokens: the token layer of the central design system (Design Phase D1, editorial design 2.0).

Three layers, one source of truth:

1. Token schema and defaults (this module). Every colour, typeface, font size, line height, spacing, width, grid,
   breakpoint, border, radius, image ratio and component dimension of the editorial design. Components and
   stylesheets reference only the CSS custom properties generated here (``--eu-<group>-<name>``).
2. Brand overrides: an optional ``tokens`` mapping in the existing brand profile (``config_revisions`` kind
   ``brand``), merged code default <- global <- groups <- site by ``site_config.ConfigStore`` like every other brand
   value, versioned and rolled back the same way. Only tokens marked overridable can be set per scope.
3. Derived tokens, computed from the resolved base tokens (accessible muted text, rules, control borders, inverse
   colours), so an override can never produce an unreadable combination.

Design versions whose ``tokens`` entry is ``"legacy"`` (1.x) keep ``design_system.tokens_css`` unchanged; this module
serves versions whose entry is ``"editorial"``. Fonts are system stacks only (no external font service)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from . import design_system as ds

EDITORIAL_VERSION = "2.0"
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_SAFE = re.compile(r'^[#0-9a-zA-Z ,.%()+*/"\-]+$')
GROUPS = {"color": "Colour", "font": "Typography", "type": "Typography", "font-size": "Font size",
          "line-height": "Line height", "letter-spacing": "Letter spacing", "font-weight": "Font weight",
          "space": "Spacing", "layout": "Content width", "grid": "Grid", "breakpoint": "Breakpoint",
          "border": "Border", "radius": "Radius", "ratio": "Image ratio", "component": "Component dimension",
          "motion": "Motion"}


@dataclass(frozen=True)
class Token:
    name: str
    default: Any
    description: str
    kind: str = "css"           # css | color | font | scale | weight | px | derived
    limits: tuple = ()          # (low, high) for scale, weight and px overrides
    overridable: bool = False

    @property
    def var(self) -> str:
        return "--eu-" + self.name.replace(".", "-")

    @property
    def group(self) -> str:
        return GROUPS[self.name.split(".", 1)[0]]


def _t(name: str, default: Any, description: str, kind: str = "css", limits: tuple = (),
       overridable: bool = False) -> Token:
    return Token(name, default, description, kind, limits, overridable)


def _d(name: str, description: str) -> Token:
    return Token(name, None, description, "derived")


_SPEC = (
    # colour: the base palette (overridable) ...
    _t("color.paper", "#f5f2ec", "Ivory. Page background.", "color", overridable=True),
    _t("color.surface", "#ffffff", "White. Raised surfaces: inputs, menus, panels on tinted bands.", "color",
       overridable=True),
    _t("color.ink", "#20201e", "Ink. Text, headlines, strong rules, dark bands.", "color", overridable=True),
    _t("color.stone", "#88847d", "Stone. Hairline art and large secondary text; never small text (3.3:1 on Ivory).",
       "color", overridable=True),
    _t("color.accent", "#a44c3f", "Accent. Link underlines, kicker labels, focus, one highlight per view.", "color",
       overridable=True),
    # ... and the colours derived from it
    _d("color.text", "Body text and headlines (= ink)."),
    _d("color.text-muted", "Metadata and captions: stone darkened toward ink until 5:1 on paper, surface, paper-deep."),
    _d("color.rule", "Decorative hairlines between items (ink 14 % into paper)."),
    _d("color.control", "Borders of inputs and outline buttons: stone darkened until 3:1 (WCAG 1.4.11)."),
    _d("color.paper-deep", "Alternate bands and image placeholders (ink 5 % into paper)."),
    _d("color.on-accent", "Text on accent fills: white or ink, whichever contrasts more."),
    _d("color.accent-strong", "Hover and pressed accent (accent 80 %, ink 20 %)."),
    _d("color.inverse", "Dark band background (= ink)."),
    _d("color.on-inverse", "Text on dark bands (= paper)."),
    _d("color.on-inverse-muted", "Metadata on dark bands, at least 5:1."),
    _d("color.accent-on-inverse", "Accent on dark bands: lightened toward paper until 4.5:1."),
    _d("color.focus", "Focus ring (= accent)."),
    # typography
    _t("font.display", "editorial-serif", "Serif for display, section, event and article titles and standfirsts.",
       "font", overridable=True),
    _t("font.text", "neo-grotesk", "Sans-serif for body text, interface, metadata and buttons.", "font",
       overridable=True),
    _t("type.scale", 1.0, "Multiplies every font-size token.", "scale", (0.9, 1.15), overridable=True),
    _t("font-size.display-xl", "clamp(2.75rem, 1.4rem + 5.2vw, 6rem)", "Cover and hero headlines (44-96 px)."),
    _t("font-size.display-xxl", "clamp(3rem, 1rem + 6.2vw, 7.25rem)",
       "D2.1 mega headlines: xl heroes, stage heroes, cover article heroes; stepped down for long headlines (48-116 px)."),
    _t("font-size.display", "clamp(2.25rem, 1.5rem + 3.1vw, 4.25rem)", "Page and article titles (36-68 px)."),
    _t("font-size.heading", "clamp(1.75rem, 1.35rem + 1.6vw, 2.75rem)", "Section headings (28-44 px)."),
    _t("font-size.title-lg", "clamp(1.375rem, 1.15rem + .9vw, 1.875rem)", "Lead event and article titles (22-30 px)."),
    _t("font-size.title", "1.25rem", "Event and article titles in cards (20 px)."),
    _t("font-size.title-sm", "1.0625rem", "Titles in lists and compact cards (17 px)."),
    _t("font-size.lede", "clamp(1.1875rem, 1.07rem + .5vw, 1.5rem)", "Standfirst (19-24 px)."),
    _t("font-size.body", "1.0625rem", "Interface and card text (17 px)."),
    _t("font-size.body-long", "clamp(1.0625rem, 1rem + .3vw, 1.1875rem)", "Article body (17-19 px)."),
    _t("font-size.small", ".9375rem", "Secondary text and buttons (15 px)."),
    _t("font-size.caption", ".8125rem", "Captions and image credits (13 px)."),
    _t("font-size.label", ".78125rem", "Uppercase labels, kickers and metadata keys (12.5 px)."),
    _t("font-size.numeral", "clamp(2.25rem, 1.8rem + 1.8vw, 3.25rem)", "Date numerals in rows and fallbacks."),
    _t("line-height.display", "1.02", "Display headlines."),
    _t("line-height.tight", ".92", "D2.1 mega headlines and large numerals."),
    _t("line-height.heading", "1.1", "Section headings."),
    _t("line-height.title", "1.22", "Card titles."),
    _t("line-height.lede", "1.42", "Standfirst."),
    _t("line-height.body", "1.6", "Interface and card text."),
    _t("line-height.long", "1.72", "Article body."),
    _t("line-height.label", "1.35", "Labels and metadata."),
    _t("letter-spacing.display", "-0.022em", "Display headlines (optical tightening)."),
    _t("letter-spacing.tight", "-0.035em", "D2.1 mega headlines (optical tightening at very large sizes)."),
    _t("letter-spacing.heading", "-0.012em", "Section headings and titles."),
    _t("letter-spacing.label", "0.09em", "Uppercase labels."),
    _t("font-weight.display", 400, "Display and page titles.", "weight", (300, 700), overridable=True),
    _t("font-weight.heading", "500", "Section headings."),
    _t("font-weight.title", "600", "Event and article titles."),
    _t("font-weight.body", "400", "Body text."),
    _t("font-weight.strong", "600", "Emphasis, buttons, navigation."),
    _t("font-weight.label", "600", "Labels and kickers."),
    # spacing
    _t("space.1", ".25rem", "4 px."), _t("space.2", ".5rem", "8 px."), _t("space.3", ".75rem", "12 px."),
    _t("space.4", "1rem", "16 px."), _t("space.5", "1.5rem", "24 px."), _t("space.6", "2rem", "32 px."),
    _t("space.7", "3rem", "48 px."), _t("space.8", "4rem", "64 px."), _t("space.9", "6rem", "96 px."),
    _t("space.10", "8rem", "128 px."),
    _t("space.section", "clamp(4rem, 2.6rem + 5.6vw, 8.5rem)", "Between page sections (64-136 px)."),
    _t("space.section-tight", "clamp(2.5rem, 1.9rem + 2.4vw, 4.5rem)", "Between related sections (40-72 px)."),
    _t("space.gutter", "clamp(1.25rem, .6rem + 2.6vw, 3rem)", "Outer page margin (20-48 px)."),
    # content widths and grid
    _t("layout.content-max", 1320, "Maximum width of the page grid.", "px", (1040, 1600), overridable=True),
    _t("layout.wide-max", "1680px", "Maximum width of full-bleed media."),
    _t("layout.measure", "66ch", "Reading column for body text."),
    _t("layout.measure-lede", "44ch", "Standfirst width."),
    _t("layout.measure-title", "20ch", "Maximum width of display headlines."),
    _t("grid.columns", "12", "Columns from breakpoint lg."),
    _t("grid.columns-md", "8", "Columns from breakpoint sm."),
    _t("grid.columns-sm", "4", "Columns on phones."),
    _t("grid.gap", "clamp(1rem, .4rem + 2.4vw, 2.5rem)", "Column gutter (16-40 px)."),
    _t("grid.row-gap", "clamp(2.5rem, 1.8rem + 2.8vw, 4.5rem)", "Space between rows of cards (40-72 px)."),
    # breakpoints: literal in media queries (custom properties cannot be used there); exported for reference
    _t("breakpoint.sm", "600px", "Two-up cards, 8-column grid."),
    _t("breakpoint.md", "900px", "Desktop navigation, split compositions."),
    _t("breakpoint.lg", "1200px", "12-column editorial compositions."),
    # borders, radius, image ratios
    _t("border.hairline", "1px", "Rules between items, control borders."),
    _t("border.rule", "2px", "Section-head rule (ink)."),
    _t("border.bar", ".375rem", "D2.1 heavy bar: display section heads, day and guide-stop heads, accent bar of boxes "
                                "(6 px)."),
    _t("border.focus", "2px", "Focus ring."),
    _t("radius.media", 0, "Images and image placeholders.", "px", (0, 24), overridable=True),
    _t("radius.surface", 0, "Boxed surfaces: panels, menus, fact boxes.", "px", (0, 24), overridable=True),
    _t("radius.control", 2, "Buttons, inputs and tags.", "px", (0, 999), overridable=True),
    _t("ratio.panorama", "21 / 9", "Article covers, cover heroes on wide screens."),
    _t("ratio.wide", "16 / 9", "Feature event cards, split heroes."),
    _t("ratio.landscape", "3 / 2", "Standard event and article cards."),
    _t("ratio.portrait", "4 / 5", "Portrait cards, mobile cover heroes."),
    _t("ratio.square", "1 / 1", "Thumbnails in compact lists."),
    # component dimensions
    _t("component.header-height", "4.5rem", "Masthead height (72 px)."),
    _t("component.logo-height", "2rem", "Height of an image logo in the masthead (32 px)."),
    _t("component.touch-target", "3rem", "Minimum touch target (48 px)."),
    _t("component.button-height", "3rem", "Buttons (48 px)."),
    _t("component.button-height-sm", "2.5rem", "Small buttons (40 px): dense secondary actions only, never the only "
                                               "action on a phone."),
    _t("component.input-height", "3rem", "Inputs and selects (48 px)."),
    _t("component.hero-min-height", "clamp(30rem, 78vh, 50rem)", "Cover hero."),
    _t("component.hero-stage-min-height", "clamp(26rem, 62vh, 38rem)", "D2.1 xl cover, stage and cover-article heroes "
                                                                       "(416-608 px)."),
    _t("component.stamp", "4.25rem", "D2.1 date stamp width and the time column of agenda rows (68 px)."),
    _t("component.thumb", "6rem", "Compact-card thumbnail (96 px)."),
    _t("component.date-column", "5.5rem", "Date column of calendar rows."),
    _t("component.focus-offset", "3px", "Focus ring offset."),
    _t("motion.duration", "180ms", "Hover and menu transitions."),
    _t("motion.ease", "cubic-bezier(.2, .6, .2, 1)", "Easing of all transitions."),
)
TOKENS: dict[str, Token] = {t.name: t for t in _SPEC}
OVERRIDABLE = tuple(t.name for t in _SPEC if t.overridable)
BASE_COLOURS = tuple(t.name for t in _SPEC if t.kind == "color")
DERIVED = tuple(t.name for t in _SPEC if t.kind == "derived")
BREAKPOINTS = {name.split(".")[1]: int(TOKENS[name].default[:-2]) for name in TOKENS if name.startswith("breakpoint.")}

# The 1.x stylesheet's token names, pointed at editorial tokens: a 2.0 site can still render 1.x markup while D2
# moves pages over.
LEGACY_ALIASES = {"--eu-primary": "color.accent", "--eu-on-primary": "color.on-accent",
                  "--eu-secondary": "color.ink", "--eu-on-secondary": "color.paper", "--eu-bg": "color.paper",
                  "--eu-surface": "color.surface", "--eu-text": "color.text", "--eu-muted": "color.text-muted",
                  "--eu-border": "color.rule", "--eu-font-body": "font.text", "--eu-font-heading": "font.display",
                  "--eu-scale": "type.scale"}

CONTRAST_RULES = (  # (foreground, background, minimum, what, level)
    ("color.ink", "color.paper", 4.5, "text on paper", "error"),
    ("color.ink", "color.surface", 4.5, "text on surface", "error"),
    ("color.accent", "color.paper", 4.5, "accent (links, labels) on paper", "error"),
    ("color.accent", "color.surface", 4.5, "accent on surface", "error"),
    ("color.on-accent", "color.accent", 4.5, "text on accent buttons", "error"),
    ("color.text-muted", "color.paper", 4.5, "metadata on paper", "error"),
    ("color.text-muted", "color.paper-deep", 4.5, "metadata on deep paper", "error"),
    ("color.on-inverse-muted", "color.inverse", 4.5, "metadata on dark bands", "error"),
    ("color.accent-on-inverse", "color.inverse", 4.5, "accent on dark bands", "error"),
    ("color.control", "color.paper", 3.0, "control borders on paper", "warning"),
)


@dataclass(frozen=True)
class Resolved:
    design_version: str
    values: dict[str, str]                      # CSS value of every token
    settings: dict[str, Any]                    # semantic value of every non-derived token (hex, font key, number)
    sources: dict[str, str]                     # "design 2.0", a config scope ("global", "group:x", "site:x") or "derived"
    problems: list[dict] = field(default_factory=list)  # overrides that were ignored, palette fallback


def token_set(design_version: str) -> str:
    return ds.token_set(design_version)


# -- colour arithmetic -----------------------------------------------------------------------------------------------

def mix(a: str, b: str, weight: float) -> str:
    """Like CSS ``color-mix(in srgb, a <weight>, b)``: interpolates the gamma-encoded channels."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * weight + y * (1 - weight)):02x}" for x, y in zip(ca, cb))


def toward(color: str, target: str, backgrounds: tuple[str, ...], minimum: float) -> str:
    """``color`` moved toward ``target`` in 5 % steps until it reaches ``minimum`` contrast on every background."""
    for step in range(21):
        candidate = mix(target, color, step / 20)
        if all(ds.contrast(candidate, bg) >= minimum for bg in backgrounds):
            return candidate
    return target


def derive(settings: Mapping[str, Any]) -> dict[str, str]:
    paper, surface, ink = settings["color.paper"], settings["color.surface"], settings["color.ink"]
    stone, accent = settings["color.stone"], settings["color.accent"]
    deep = mix(ink, paper, 0.05)
    return {
        "color.text": ink,
        "color.text-muted": toward(stone, ink, (paper, surface, deep), 5.0),
        "color.rule": mix(ink, paper, 0.14),
        "color.control": toward(stone, ink, (paper, surface), 3.0),
        "color.paper-deep": deep,
        "color.on-accent": ds.on_color(accent, ink),
        "color.accent-strong": mix(accent, ink, 0.8),
        "color.inverse": ink,
        "color.on-inverse": paper,
        "color.on-inverse-muted": toward(mix(paper, ink, 0.7), paper, (ink,), 5.0),
        "color.accent-on-inverse": toward(accent, paper, (ink,), 4.5),
        "color.focus": accent,
    }


def contrast_problems(colours: Mapping[str, str]) -> list[dict]:
    out = []
    for fg, bg, minimum, what, level in CONTRAST_RULES:
        ratio = ds.contrast(colours[fg], colours[bg])
        if ratio < minimum:
            out.append({"level": level, "message": f"{what} contrast {ratio}:1 is below {minimum}:1"})
    return out


# -- overrides -------------------------------------------------------------------------------------------------------

def _value_problem(token: Token, value: Any) -> str | None:
    if token.kind == "color":
        return None if isinstance(value, str) and _HEX.match(value) else f"design token {token.name} must be #rrggbb"
    if token.kind == "font":
        return (None if isinstance(value, str) and value in ds.FONT_STACKS
                else f"design token {token.name} must be one of {', '.join(ds.FONT_STACKS)}")
    low, high = token.limits
    number = (not isinstance(value, bool) and isinstance(value, (int, float))
              and (isinstance(value, int) or math.isfinite(value)))  # isfinite() overflows on huge ints
    if token.kind == "weight":
        return (None if number and value == int(value) and int(value) % 100 == 0 and low <= value <= high
                else f"design token {token.name} must be a weight from {low} to {high} in steps of 100")
    unit = " px" if token.kind == "px" else ""
    return (None if number and low <= value <= high
            else f"design token {token.name} must be a number from {low:g} to {high:g}{unit}")


def override_problem(name: Any, value: Any) -> str | None:
    if not isinstance(name, str) or name not in TOKENS:
        return f"unknown design token {name!r}"
    if not TOKENS[name].overridable:
        return f"design token {name} is shared by every site and cannot be overridden"
    return _value_problem(TOKENS[name], value)


def _normalise(token: Token, value: Any) -> Any:
    if token.kind == "color":
        return value.lower()
    if token.kind == "weight":
        return int(value)
    return value


def validate_overrides(tokens: Any) -> list[dict]:
    """Checks a ``tokens`` mapping on its own (a scope's override)."""
    if not isinstance(tokens, Mapping):
        return [{"level": "error", "message": "tokens must be a set of named design-token values"}]
    if len(tokens) > len(OVERRIDABLE):
        return [{"level": "error", "message": "too many design tokens"}]
    return [{"level": "error", "message": m} for m in (override_problem(k, v) for k, v in tokens.items()) if m]


def validate_palette(brand: Mapping[str, Any]) -> list[dict]:
    """Contrast of the editorial palette this merged brand would produce (blocks activation on errors)."""
    settings = {t.name: t.default for t in _SPEC if t.kind != "derived"}
    tokens = brand.get("tokens")
    for name, value in (tokens.items() if isinstance(tokens, Mapping) else ()):
        if override_problem(name, value) is None:
            settings[name] = _normalise(TOKENS[name], value)
    return [{**p, "message": f"design {EDITORIAL_VERSION} tokens: {p['message']}"}
            for p in contrast_problems({**settings, **derive(settings)})]


# -- resolution and CSS ----------------------------------------------------------------------------------------------

def _css_value(token: Token, value: Any, scale: float) -> str:
    if token.kind == "font":
        return ds.FONT_STACKS[value]
    if token.kind == "px":
        return f"{float(value):g}px"
    if token.kind in ("scale", "weight"):
        return f"{float(value):g}"
    if token.name.startswith("font-size.") and scale != 1:
        return f"calc({value} * {scale:g})"
    return str(value)


def resolve(design_version: str = EDITORIAL_VERSION, brand: Mapping[str, Any] | None = None, *,
            brand_sources: Mapping[str, str] | None = None) -> Resolved:
    """Effective tokens of one site: defaults of the design version <- the brand's ``tokens`` (already merged
    global <- groups <- site), then derived colours. Invalid stored values fall back to the default and are reported;
    a palette that would be unreadable falls back to the default palette as a whole."""
    if token_set(design_version) != "editorial":
        raise ValueError(f"design version {design_version!r} does not use the editorial token set")
    default_source = f"design {design_version}"
    settings = {t.name: t.default for t in _SPEC if t.kind != "derived"}
    sources = {name: default_source for name in settings}
    problems: list[dict] = []
    raw = (brand or {}).get("tokens")
    if raw is not None and not isinstance(raw, Mapping):
        problems.append({"level": "error", "message": "brand tokens are not a set of named values; defaults used"})
        raw = None
    for name, value in (raw or {}).items():
        message = override_problem(name, value)
        if message:
            problems.append({"level": "error", "message": f"{message}; default used"})
            continue
        settings[name] = _normalise(TOKENS[name], value)
        sources[name] = (brand_sources or {}).get(f"tokens.{name}", "brand")
    colours = derive(settings)
    failing = [p for p in contrast_problems({**settings, **colours}) if p["level"] == "error"]
    if failing:
        for name in BASE_COLOURS:
            settings[name] = TOKENS[name].default
            sources[name] = default_source + " (fallback)"
        problems += [{"level": "error", "message": f"{p['message']}; default palette used"} for p in failing]
        colours = derive(settings)
    scale = float(settings["type.scale"])
    values = {}
    for token in _SPEC:
        value = colours[token.name] if token.kind == "derived" else _css_value(token, settings[token.name], scale)
        if not _SAFE.match(value):  # defence in depth; validated values and code defaults always pass
            value = _css_value(token, token.default, 1.0)
        values[token.name] = value
    sources.update({name: "derived" for name in DERIVED})
    return Resolved(design_version, values, settings, sources, problems)


def css(resolved: Resolved, selector: str = ":root", *, aliases: bool = True) -> str:
    lines = [f"{TOKENS[name].var}: {value};" for name, value in resolved.values.items()]
    if aliases:
        lines += [f"{alias}: var({TOKENS[name].var});" for alias, name in LEGACY_ALIASES.items()]
    return f"{selector} {{" + "".join(lines) + "}\n"
