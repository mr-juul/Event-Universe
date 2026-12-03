"""Shared validation for the central website settings (Site Management M1): problems, text and address checks,
and the rule that secrets never enter site configuration."""
from __future__ import annotations

import re
from typing import Any, Mapping

EMAIL = re.compile(r"^[^@\s\"'<>]{1,64}@[^@\s\"'<>]{1,120}\.[A-Za-z]{2,}$")
HTTPS_URL = re.compile(r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[^\s<>\"'\\]*)?$")
SITE_PATH = re.compile(r"^/(?!/)[^\s<>\"'\\]*$")
DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")

# Key names and value shapes that indicate a credential. Publisher and seller ids are public (they appear in
# ads.txt), credentials are not: they belong in the environment variable a provider profile names.
_SECRET_KEY = re.compile(r"(secret|passw|api[_-]?key|apikey|token|private[_-]?key|credential|access[_-]?key|"
                         r"auth[_-]?key|session)", re.I)
_SECRET_VALUE = re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY|^sk-[A-Za-z0-9_-]{16,}|^AKIA[0-9A-Z]{16}$|"
                           r"^gh[pousr]_[A-Za-z0-9]{20,}|^xox[abprs]-|^AIza[0-9A-Za-z_-]{30,})")


def problem(message: str, level: str = "error") -> dict:
    return {"level": level, "message": message}


def errors(problems: list[dict]) -> list[dict]:
    return [p for p in problems if p["level"] == "error"]


def secret_problems(data: Any, path: str = "") -> list[dict]:
    """Refuses anything that looks like a credential, wherever it is in the structure."""
    out = []
    if isinstance(data, Mapping):
        for key, value in data.items():
            where = f"{path}{key}"
            if _SECRET_KEY.search(str(key)):
                out.append(problem(f"{where}: secrets and API keys must not be stored in site configuration (use "
                                   "the environment variable named by the provider profile)"))
            out += secret_problems(value, where + ".")
    elif isinstance(data, (list, tuple)):
        for i, value in enumerate(data):
            out += secret_problems(value, f"{path}{i}.")
    elif isinstance(data, str) and _SECRET_VALUE.search(data.strip()):
        out.append(problem(f"{path.rstrip('.') or 'value'}: looks like a credential; secrets must not be stored in "
                           "site configuration"))
    return out


def unknown_keys(data: Mapping, allowed, where: str) -> list[dict]:
    return [problem(f"{where}: unknown field {key!r}") for key in data if key not in allowed]


def text(data: Mapping, key: str, label: str, limit: int, *, required: bool = False, single_line: bool = True,
         pattern: re.Pattern | None = None, pattern_text: str = "") -> list[dict]:
    if key not in data:
        return [problem(f"{label} is required")] if required else []
    value = data[key]
    if not isinstance(value, str):
        return [problem(f"{label} must be text")]
    if len(value) > limit:
        return [problem(f"{label} must be at most {limit} characters")]
    if required and not value.strip():
        return [problem(f"{label} is required")]
    if single_line and ("\n" in value or "\r" in value):
        return [problem(f"{label} must be a single line")]
    if "\x00" in value:
        return [problem(f"{label} contains a control character")]
    if value and pattern is not None and not pattern.match(value):
        return [problem(f"{label} {pattern_text or 'has an invalid format'}")]
    return []


def boolean(data: Mapping, key: str, label: str) -> list[dict]:
    if key in data and not isinstance(data[key], bool):
        return [problem(f"{label} must be on or off")]
    return []


def mapping(data: Mapping, key: str, label: str) -> tuple[Mapping, list[dict]]:
    value = data.get(key, {})
    if not isinstance(value, Mapping):
        return {}, [problem(f"{label} must be a set of named values")]
    return value, []


def link_ok(href: Any) -> bool:
    return isinstance(href, str) and (bool(HTTPS_URL.match(href)) or bool(SITE_PATH.match(href)))
