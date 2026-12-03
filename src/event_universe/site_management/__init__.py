"""Site Management M1: central administration of the settings every website shares — legal pages, advertising and
affiliate partners, public files, SEO metadata and brand identity — on top of the existing versioned site
configuration (global → groups → site, drafts, validation, impact preview, rollback, audit).

Four configuration kinds are added to ``site_config``: ``legal``, ``ads``, ``files`` and ``seo``; brand identity is
part of the existing ``brand`` kind. Changes to the four kinds need an explicit, recorded approval before they can
be activated. The public website engine reads the active configuration on every (uncached) request; no website has
its own files or settings."""
from __future__ import annotations

import copy
from datetime import date
from typing import Any, Callable, Mapping

from . import advertising, identity, legal, public_files, seo
from .common import problem, secret_problems

MANAGED_KINDS = ("legal", "ads", "files", "seo")
APPROVAL_KINDS = MANAGED_KINDS
KIND_LABELS = {"legal": "Legal & Compliance", "ads": "Advertising & Affiliates", "files": "Public Files",
               "seo": "SEO & Metadata"}
_MODULES = {"legal": legal, "ads": advertising, "files": public_files, "seo": seo}
APPROVAL_STATEMENT = ("I have reviewed the final content for every affected website. This approval records a human "
                      "review; it does not state that any page is legally compliant.")


def defaults(kind: str) -> dict:
    return copy.deepcopy(_MODULES[kind].DEFAULTS)


def validate(kind: str, data: Any, *, today: date | None = None) -> list[dict]:
    """One revision on its own."""
    if kind == "files":
        return public_files.validate(data, today=today)
    if kind in _MODULES:
        return _MODULES[kind].validate(data)
    return [problem(f"unknown configuration kind {kind!r}")]


def site_problems(kind: str, merged: Mapping, *, site, effective: Callable[[str], dict],
                  today: date | None = None) -> list[dict]:
    """The merged configuration of one site. ``effective(kind)`` gives the site's other kinds (with any previewed
    replacement already applied)."""
    if kind == "legal":
        return legal.site_problems(merged, site=site, settings=effective("settings"), ads=effective("ads"))
    if kind == "ads":
        return advertising.site_problems(merged)
    if kind == "files":
        return public_files.site_problems(merged, today=today)
    if kind == "seo":
        return seo.site_problems(merged)
    return []


def legal_warnings(*, site, effective: Callable[[str], dict]) -> list[dict]:
    """A settings or advertising change can leave an enabled legal page incomplete; it is then withheld."""
    return [problem(f"{p['message']} – the page would be withheld", "warning")
            for p in legal.site_problems(effective("legal"), site=site, settings=effective("settings"),
                                         ads=effective("ads"))]


def secrets_in(kind: str, data: Any) -> list[dict]:
    """Credentials anywhere in a revision (for brand: in its identity). Such a revision is never stored."""
    if kind in MANAGED_KINDS:
        return secret_problems(data)
    if kind == "brand" and isinstance(data, Mapping) and "identity" in data:
        return secret_problems(data["identity"], "identity.")
    return []


def safe(kind: str, data: Any) -> dict:
    """Active data in the shape the website engine reads; anything malformed (e.g. edited outside the Control
    Center) falls back to the default, so a feature switches off instead of breaking a page."""
    return _conform(_MODULES[kind].DEFAULTS, data)


def _conform(default: Any, value: Any) -> Any:
    if isinstance(default, dict):
        if not isinstance(value, Mapping):
            return copy.deepcopy(default)
        if not default:  # an open collection (partners, templates, rules, files): keep well-formed entries only
            return {k: v for k, v in value.items() if isinstance(k, str) and isinstance(v, (Mapping, str))}
        return {k: (_conform(d, value[k]) if k in value else copy.deepcopy(d)) for k, d in default.items()}
    if isinstance(default, bool):
        return value if isinstance(value, bool) else default
    if isinstance(default, str):
        return value if isinstance(value, str) else default
    if isinstance(default, list):
        return value if isinstance(value, list) else copy.deepcopy(default)
    return value
