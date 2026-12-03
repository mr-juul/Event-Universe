from __future__ import annotations

import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING_PARAM = re.compile(r"^(utm_.*|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|_ga|_gl)$")
_DOMAIN_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def normalize_text(value: str | None) -> str:
    """Case- and punctuation-insensitive key; keeps letters such as æ, ø, å."""
    text = unicodedata.normalize("NFKC", value or "").casefold()
    text = re.sub(r"[\W_]+", " ", text)
    return " ".join(text.split())


def normalize_url(url: str) -> str:
    """Matching key for a URL. Raises ValueError for anything but http(s) URLs."""
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("URL must be an absolute http(s) URL")
    host = parts.hostname.lower()
    if host.startswith("www."):
        host = host[4:]
    port = parts.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parts.path) or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    query = urlencode(sorted(
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not _TRACKING_PARAM.match(key.lower())))
    return urlunsplit(("https", netloc, path, query, ""))


def normalize_domain(value: str) -> str:
    """Return the ASCII (IDNA) host name of a domain. Raises ValueError if invalid."""
    if not isinstance(value, str):
        raise ValueError("domain must be text")
    raw = value.strip().lower()
    if "://" in raw:
        raw = urlsplit(raw).hostname or ""
    raw = raw.split("/", 1)[0].rstrip(".")
    try:
        ascii_domain = raw.encode("idna").decode("ascii")
    except UnicodeError:
        raise ValueError(f"invalid domain: {value!r}") from None
    labels = ascii_domain.split(".")
    if (len(labels) < 2 or len(ascii_domain) > 253 or labels[-1].isdigit()
            or not all(_DOMAIN_LABEL.match(label) for label in labels)):
        raise ValueError(f"invalid domain: {value!r}")
    return ascii_domain
