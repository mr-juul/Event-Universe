"""Brand & Identity (Site Management M1): site information on the existing brand profile, under ``brand.identity``
(versioned, merged and previewed like the rest of the brand; colours, fonts and D1 tokens are unchanged).

Fields: a short description, social profiles (https only), footer text, standard footer links and public contact
details (phone, postal address). The contact e-mail stays in Local settings (``settings.contact_email``), the single
source used by the footer and the legal pages."""
from __future__ import annotations

import re
from typing import Any, Mapping

from .common import HTTPS_URL, link_ok, mapping, problem, secret_problems, text, unknown_keys

SOCIAL = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok", "youtube": "YouTube",
          "linkedin": "LinkedIn", "x": "X", "threads": "Threads", "bluesky": "Bluesky", "mastodon": "Mastodon"}
FIELDS = ("description", "footer_text", "social", "links", "contact")
_PHONE = re.compile(r"^\+?[0-9 ()-]{6,20}$")


def validate(identity: Any) -> list[dict]:
    if not isinstance(identity, Mapping):
        return [problem("identity must be a set of named values")]
    out = unknown_keys(identity, FIELDS, "identity")
    out += text(identity, "description", "Short description", 300)
    out += text(identity, "footer_text", "Footer text", 400, single_line=False)
    social, found = mapping(identity, "social", "social profiles")
    out += found
    for network, url in social.items():
        if network not in SOCIAL:
            out.append(problem(f"social profiles: unknown network {network!r} (one of {', '.join(SOCIAL)})"))
        elif url != "" and (not isinstance(url, str) or len(url) > 300 or not HTTPS_URL.match(url)):
            out.append(problem(f"social profile {SOCIAL[network]} must be an https:// address"))
    links = identity.get("links", [])
    if not isinstance(links, list) or len(links) > 8:
        out.append(problem("standard links must be a list of at most 8 links"))
    else:
        for i, item in enumerate(links, 1):
            if not isinstance(item, Mapping) or set(item) - {"label", "href"}:
                out.append(problem(f"standard link {i} must have a label and an address"))
                continue
            out += text(item, "label", f"standard link {i}: label", 40, required=True)
            if not link_ok(item.get("href")) or len(item.get("href", "")) > 300:
                out.append(problem(f"standard link {i}: address must be a site path (/…) or https://"))
    contact, found = mapping(identity, "contact", "contact details")
    out += found + unknown_keys(contact, ("phone", "address"), "contact details")
    out += text(contact, "phone", "Phone", 20, pattern=_PHONE, pattern_text="must be a phone number")
    out += text(contact, "address", "Postal address", 200)
    return out + secret_problems(identity)


def of(brand: Mapping) -> dict:
    identity = brand.get("identity") or {}
    return identity if isinstance(identity, Mapping) else {}


def social_links(brand: Mapping) -> list[tuple[str, str]]:
    social = of(brand).get("social") or {}
    if not isinstance(social, Mapping):
        return []
    return [(SOCIAL[n], url) for n, url in social.items() if n in SOCIAL and isinstance(url, str)
            and HTTPS_URL.match(url)]


def footer_links(brand: Mapping) -> list[tuple[str, str]]:
    links = of(brand).get("links") or []
    if not isinstance(links, list):
        return []
    return [(item["label"], item["href"]) for item in links
            if isinstance(item, Mapping) and isinstance(item.get("label"), str) and item.get("label")
            and link_ok(item.get("href"))]
