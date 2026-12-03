"""SEO & Metadata (Site Management M1): central title templates, descriptions, Open Graph and social metadata,
canonical host, structured-data defaults and robots directives, with group and site overrides.

Configuration kind ``seo``. The defaults reproduce the engine's original output exactly (``{title} | {site}``,
the registered domain as canonical host, no Organization block), so existing SEO is unchanged until a scope
changes it. The social image is a Media Engine asset and appears only while its rights allow use on the site."""
from __future__ import annotations

import re
from typing import Any, Mapping

from .common import boolean, mapping, problem, secret_problems, text, unknown_keys

DEFAULTS: dict[str, Any] = {
    "site_name": "", "title_template": "{title} | {site}", "home_title": "", "default_description": "",
    "social_image": "", "twitter_site": "",
    "robots": {"index": True, "follow": True},
    "canonical": {"host": "apex"},
    "structured_data": {"organization": False},
    "sitemap": {"info_pages": True},
}
CANONICAL_HOSTS = {"apex": "registered domain (example.dk)", "www": "www. + registered domain (www.example.dk)"}
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_HANDLE = re.compile(r"^@[A-Za-z0-9_]{1,15}$")
_MEDIA_ID = re.compile(r"^[0-9a-f-]{36}$")


def validate(data: Any) -> list[dict]:
    if not isinstance(data, Mapping):
        return [problem("SEO configuration must be a set of named values")]
    out = unknown_keys(data, DEFAULTS, "seo")
    out += text(data, "site_name", "Site name", 60)
    out += text(data, "home_title", "Front page title", 70)
    out += text(data, "default_description", "Default description", 300)
    out += text(data, "twitter_site", "X/Twitter account", 16, pattern=_HANDLE, pattern_text="must look like @name")
    out += text(data, "social_image", "Social image", 36, pattern=_MEDIA_ID,
                pattern_text="must be a Media Engine id (the image's rights are checked on every page)")
    if "title_template" in data:
        tpl = data["title_template"]
        if not isinstance(tpl, str) or not 7 <= len(tpl) <= 80 or "\n" in tpl:
            out.append(problem("Title template must be 7-80 characters on one line"))
        else:
            names = _PLACEHOLDER.findall(tpl)
            if "title" not in names or any(n not in ("title", "site") for n in names) or tpl.count("{") != len(names):
                out.append(problem("Title template must contain {title} and may contain {site}; nothing else in "
                                   "braces"))
    robots, found = mapping(data, "robots", "robots directives")
    out += found + unknown_keys(robots, DEFAULTS["robots"], "robots directives")
    out += boolean(robots, "index", "Indexing") + boolean(robots, "follow", "Following links")
    canonical, found = mapping(data, "canonical", "canonical rules")
    out += found + unknown_keys(canonical, DEFAULTS["canonical"], "canonical rules")
    if "host" in canonical and canonical["host"] not in CANONICAL_HOSTS:
        out.append(problem("Canonical host must be apex or www"))
    sd, found = mapping(data, "structured_data", "structured data")
    out += found + unknown_keys(sd, DEFAULTS["structured_data"], "structured data")
    out += boolean(sd, "organization", "Organization structured data")
    sm, found = mapping(data, "sitemap", "sitemap")
    out += found + unknown_keys(sm, DEFAULTS["sitemap"], "sitemap") + boolean(sm, "info_pages", "Info pages in sitemap")
    return out + secret_problems(data)


def site_problems(seo: Mapping) -> list[dict]:
    out = []
    if (seo.get("canonical") or {}).get("host") == "www":
        out.append(problem("canonical URLs use www.: the server must answer on www. with TLS before going live",
                           "warning"))
    if not (seo.get("robots") or {}).get("index", True):
        out.append(problem("this site is set to noindex: robots.txt disallows everything", "warning"))
    return out


def site_name(seo: Mapping, site) -> str:
    return (seo.get("site_name") or "").strip() or site.name or site.domain


def full_title(seo: Mapping, site, title: str) -> str:
    """The front page passes the site's name as its title and gets the front page title (default: the SEO site
    name); every other page gets the template."""
    name = site_name(seo, site)
    if title in (name, site.name or site.domain):
        return (seo.get("home_title") or "").strip() or name
    template = seo.get("title_template") or DEFAULTS["title_template"]
    return template.replace("{title}", title).replace("{site}", name)


def canonical_domain(seo: Mapping, site) -> str:
    return f"www.{site.domain}" if (seo.get("canonical") or {}).get("host") == "www" else site.domain


def indexable(seo: Mapping) -> bool:
    return bool((seo.get("robots") or {}).get("index", True))


def robots_meta(seo: Mapping) -> str | None:
    """The page-level directive when the site deviates from index, follow (Shadow Mode is handled separately)."""
    robots = seo.get("robots") or {}
    index, follow = robots.get("index", True), robots.get("follow", True)
    if index and follow:
        return None
    return f"{'index' if index else 'noindex'}, {'follow' if follow else 'nofollow'}"
