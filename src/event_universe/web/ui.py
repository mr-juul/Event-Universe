"""Server-rendered UI components. Every dynamic value passes through h(); components return HTML strings."""
from __future__ import annotations

import html
import math
from datetime import date, datetime
from typing import Any, Iterable, Sequence

from .http import STATIC_DIR, Request

# Asset version from file modification times, so browsers pick up CSS/JS/icon changes immediately.
ASSET_VERSION = str(max(int(p.stat().st_mtime) for p in STATIC_DIR.iterdir() if p.is_file()))
CSS, JS, SPRITE = (f"/static/{name}?v={ASSET_VERSION}" for name in ("app.css", "app.js", "icons.svg"))

TONES = {
    "ok": ("completed", "succeeded", "approved", "verified", "accepted", "active", "healthy", "ok", "pass", "covered",
           "selected", "licensed", "public_domain", "creative_commons", "scheduled", "current", "advisory", "approve",
           "enabled"),
    "warn": ("waiting", "awaiting_approval", "unresolved", "revision_requested", "partial", "partially_verified",
             "pending", "proposed", "deferred", "warning", "paused", "unverified", "awaiting_permission", "revise",
             "approximate", "reported", "skipped", "idle", "in_review", "drafting", "planned", "warn", "hold",
             "pending_verification", "superseded"),
    "bad": ("failed", "rejected", "cancelled", "denied", "error", "critical", "conflict", "disputed", "expired",
            "failing", "reject", "fail", "declined", "inactive", "missing", "interrupted"),
    "info": ("running", "assigned", "info", "discovered", "queued", "official"),
}
TONE_OF = {value: tone for tone, values in TONES.items() for value in values}
LABELS = {"no_article": "no article", "individual_article": "individual article", "awaiting_approval": "awaiting approval",
          "revision_requested": "revision requested", "partially_verified": "partially verified", "in_review": "in review",
          "pending_verification": "pending verification", "public_domain": "public domain",
          "creative_commons": "Creative Commons", "awaiting_permission": "awaiting permission",
          "unresolved": "held", "event_article": "event article"}


def h(value: Any) -> str:
    return "" if value is None else html.escape(str(value), quote=True)


def label(value: Any) -> str:
    text = str(value) if value is not None else "—"
    return LABELS.get(text, text.replace("_", " "))


def icon(name: str, cls: str = "") -> str:
    return f'<svg class="icon {h(cls)}" aria-hidden="true"><use href="{SPRITE}#{h(name)}"></use></svg>'


def badge(value: Any, tone: str | None = None, *, text: str | None = None) -> str:
    if value is None or value == "":
        return '<span class="muted">—</span>'
    tone = tone or TONE_OF.get(str(value), "")
    return f'<span class="badge {h(tone)}">{h(text if text is not None else label(value))}</span>'


def tag(text: Any) -> str:
    return f'<span class="tag">{h(text)}</span>' if text not in (None, "") else '<span class="muted">—</span>'


def to_local(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment.astimezone() if moment.tzinfo else moment


def fmt_time(value: str | None, *, seconds: bool = False) -> str:
    moment = to_local(value)
    if moment is None:
        return '<span class="muted">—</span>'
    text = moment.strftime("%d %b %Y %H:%M:%S" if seconds else "%d %b %Y %H:%M")
    return f'<time datetime="{h(value)}" title="{h(value)}">{h(text)}</time>'


def ago(value: str | None, now: datetime) -> str:
    moment = to_local(value)
    if moment is None:
        return '<span class="muted">never</span>'
    seconds = (now - moment).total_seconds()
    future = seconds < 0
    seconds = abs(seconds)
    for unit, size in (("d", 86400), ("h", 3600), ("min", 60)):
        if seconds >= size:
            amount = int(seconds // size)
            text = f"in {amount} {unit}" if future else f"{amount} {unit} ago"
            break
    else:
        text = "just now"
    return f'<time datetime="{h(value)}" title="{h(moment.strftime("%d %b %Y %H:%M"))}">{h(text)}</time>'


def fmt_date(value: str | None, *, weekday: bool = True) -> str:
    if not value:
        return '<span class="muted">—</span>'
    try:
        day = date.fromisoformat(value[:10])
    except ValueError:
        return h(value)
    return h(day.strftime("%a %d %b %Y" if weekday else "%d %b %Y"))


def event_when(start_datetime: str | None, precision: str | None) -> str:
    if not start_datetime:
        return '<span class="muted">—</span>'
    if precision == "date" or "T" not in start_datetime:
        return fmt_date(start_datetime) + ' <span class="muted small">time n/a</span>'
    return f"{fmt_date(start_datetime)} <span class=\"muted\">{h(start_datetime[11:16])}</span>"


def num(value: Any) -> str:
    if value is None:
        return '<span class="muted">—</span>'
    return h(f"{value:,}".replace(",", " ")) if isinstance(value, int) else h(value)


def link(href: str, text: Any, cls: str = "") -> str:
    return f'<a href="{h(href)}" class="{h(cls)}">{h(text)}</a>'


def ext_link(href: str | None, text: Any = None) -> str:
    if not href:
        return '<span class="muted">—</span>'
    shown = text if text is not None else href
    return (f'<a href="{h(href)}" target="_blank" rel="noopener noreferrer nofollow">{h(shown)} '
            f'{icon("external", "sm")}</a>')


def metric(title: str, value: Any, icon_name: str, *, hint: str = "", href: str = "", cls: str = "") -> str:
    tag_name = "a" if href else "div"
    attrs = f' href="{h(href)}"' if href else ""
    return (f'<{tag_name} class="card metric {h(cls)}"{attrs}><div class="label">{icon(icon_name)}{h(title)}</div>'
            f'<div class="value">{num(value)}</div>' + (f'<div class="hint">{hint}</div>' if hint else "")
            + f"</{tag_name}>")


def card(title: str, body: str, *, sub: str = "", actions: str = "", flush: bool = False, cls: str = "") -> str:
    head = ""
    if title or actions:
        head = (f'<div class="card-head"><div><h2>{h(title)}</h2>' + (f'<div class="sub">{sub}</div>' if sub else "")
                + f'</div><div class="actions">{actions}</div></div>')
    return f'<section class="card {h(cls)}">{head}<div class="card-body{" flush" if flush else ""}">{body}</div></section>'


def empty(title: str, text: str = "", icon_name: str = "spark") -> str:
    return (f'<div class="empty">{icon(icon_name)}<h3>{h(title)}</h3>'
            + (f'<p>{h(text)}</p>' if text else "") + "</div>")


def table(headers: Sequence[str | tuple[str, str]], rows: Iterable[Sequence[str]], *, empty_text: str = "Nothing here yet",
          empty_hint: str = "") -> str:
    rows = list(rows)
    if not rows:
        return empty(empty_text, empty_hint, "filter")
    head = "".join(f'<th class="{h(c[1])}">{h(c[0])}</th>' if isinstance(c, tuple) else f"<th>{h(c)}</th>"
                   for c in headers)
    classes = [c[1] if isinstance(c, tuple) else "" for c in headers]
    body = "".join("<tr>" + "".join(f'<td class="{h(classes[i] if i < len(classes) else "")}">{cell}</td>'
                                    for i, cell in enumerate(row)) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table class="table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def title_cell(href: str, title: Any, sub: str = "") -> str:
    return (f'<div class="title-cell"><a href="{h(href)}">{h(title)}</a>'
            + (f'<div class="sub">{sub}</div>' if sub else "") + "</div>")


def pager(req: Request, total: int, page: int, per_page: int) -> str:
    pages = max(1, math.ceil(total / per_page))
    first = (page - 1) * per_page + 1 if total else 0
    last = min(total, page * per_page)
    prev_link = (f'<a class="btn sm" href="{h(req.url_with(page=page - 1))}">{icon("chev")} Previous</a>'
                 if page > 1 else "")
    next_link = (f'<a class="btn sm" href="{h(req.url_with(page=page + 1))}">Next {icon("chev")}</a>'
                 if page < pages else "")
    return (f'<div class="pager"><span>{first}–{last} of {num(total)}</span>'
            f'<span class="pages">{prev_link}<span class="btn sm ghost">Page {page} / {pages}</span>{next_link}</span></div>')


def csrf_field(req: Request) -> str:
    token = req.session.csrf_token if req.session else ""
    return f'<input type="hidden" name="csrf" value="{h(token)}">'


def post_form(req: Request, action: str, inner: str, *, confirm: str = "", cls: str = "inline") -> str:
    data = f' data-confirm="{h(confirm)}"' if confirm else ""
    return f'<form method="post" action="{h(action)}" class="{h(cls)}"{data}>{csrf_field(req)}{inner}</form>'


def button(text: str, *, kind: str = "", icon_name: str = "", name: str = "", value: str = "", small: bool = False,
           disabled: bool = False) -> str:
    attrs = (f' name="{h(name)}" value="{h(value)}"' if name else "") + (" disabled" if disabled else "")
    return (f'<button type="submit" class="btn {h(kind)}{" sm" if small else ""}"{attrs}>'
            + (icon(icon_name) if icon_name else "") + f"{h(text)}</button>")


def action_button(req: Request, action: str, text: str, *, kind: str = "", icon_name: str = "", confirm: str = "",
                  fields: dict[str, str] | None = None, small: bool = True, allowed: bool = True) -> str:
    if not allowed:
        return ""
    hidden = "".join(f'<input type="hidden" name="{h(k)}" value="{h(v)}">' for k, v in (fields or {}).items())
    return post_form(req, action, hidden + button(text, kind=kind, icon_name=icon_name, small=small), confirm=confirm)


def field(name: str, title: str, value: Any = "", *, kind: str = "text", help_text: str = "", required: bool = False,
          placeholder: str = "", attrs: str = "") -> str:
    req = " required" if required else ""
    if kind == "textarea":
        control = (f'<textarea id="f-{h(name)}" name="{h(name)}" placeholder="{h(placeholder)}"{req} {attrs}>'
                   f"{h(value)}</textarea>")
    else:
        control = (f'<input id="f-{h(name)}" type="{h(kind)}" name="{h(name)}" value="{h(value)}" '
                   f'placeholder="{h(placeholder)}"{req} {attrs}>')
    return (f'<div class="field"><label for="f-{h(name)}">{h(title)}</label>{control}'
            + (f'<div class="help">{h(help_text)}</div>' if help_text else "") + "</div>")


def select(name: str, title: str, options: Iterable[tuple[str, str]], value: str = "", *, autosubmit: bool = False,
           blank: str | None = "All", cls: str = "") -> str:
    opts = (f'<option value="">{h(blank)}</option>' if blank is not None else "") + "".join(
        f'<option value="{h(v)}"{" selected" if str(v) == str(value) else ""}>{h(t)}</option>' for v, t in options)
    auto = " data-autosubmit" if autosubmit else ""
    return (f'<div class="field {h(cls)}"><label for="f-{h(name)}">{h(title)}</label>'
            f'<select id="f-{h(name)}" name="{h(name)}"{auto}>{opts}</select></div>')


def filter_bar(req: Request, inner: str) -> str:
    keep = "".join(f'<input type="hidden" name="{h(k)}" value="{h(v[0])}">' for k, v in req.query.items()
                   if k in ("view",) and v)
    return (f'<form method="get" class="filters" action="{h(req.path)}">{keep}{inner}'
            f'<div class="field"><label class="sr-only">Apply</label>{button("Apply", icon_name="filter")}</div>'
            f'<div class="field"><label class="sr-only">Reset</label><a class="btn ghost" href="{h(req.path)}">Reset</a>'
            "</div></form>")


def kv(pairs: Iterable[tuple[str, str]]) -> str:
    return '<dl class="kv">' + "".join(f"<dt>{h(k)}</dt><dd>{v}</dd>" for k, v in pairs) + "</dl>"


def tabs(items: Iterable[tuple[str, str, bool]]) -> str:
    return '<nav class="tabs">' + "".join(f'<a href="{h(href)}" class="{"active" if active else ""}">{h(text)}</a>'
                                          for text, href, active in items) + "</nav>"


def notices(req: Request) -> str:
    out = ""
    if req.arg("notice"):
        out += f'<div class="notice ok" role="status">{icon("check")}<span>{h(req.arg("notice"))}</span></div>'
    if req.arg("error"):
        out += f'<div class="notice err" role="alert">{icon("alert")}<span>{h(req.arg("error"))}</span></div>'
    return out


def page_head(title: str, *, eyebrow: str = "", text: str = "", actions: str = "") -> str:
    return (f'<div class="page-head"><div>' + (f'<div class="eyebrow">{h(eyebrow)}</div>' if eyebrow else "")
            + f"<h1>{h(title)}</h1>" + (f"<p>{text}</p>" if text else "") + f'</div><div class="actions">{actions}</div></div>')


# -- charts (inline SVG, attributes only: no inline styles under the CSP) -------------------------------------------

def column_chart(points: Sequence[tuple[str, int]], *, height: int = 160, label_every: int = 5) -> str:
    if not points:
        return empty("No data yet")
    width, pad_l, pad_b, pad_t = 640, 34, 22, 8
    top = max(max(v for _, v in points), 1)
    scale = 10 ** max(0, len(str(top)) - 1)
    top = math.ceil(top / scale) * scale
    inner_w, inner_h = width - pad_l - 6, height - pad_b - pad_t
    step = inner_w / len(points)
    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="column chart">']
    for i in range(5):
        y = pad_t + inner_h - inner_h * i / 4
        parts.append(f'<line class="grid-line" x1="{pad_l}" x2="{width - 6}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end">{h(round(top * i / 4))}</text>')
    for i, (key, value) in enumerate(points):
        bar_h = inner_h * value / top
        x = pad_l + i * step + step * 0.18
        parts.append(f'<rect class="bar" x="{x:.1f}" y="{pad_t + inner_h - bar_h:.1f}" width="{step * 0.64:.1f}" '
                     f'height="{max(bar_h, 0):.1f}" rx="2"><title>{h(key)}: {h(value)}</title></rect>')
        if i % label_every == 0 or i == len(points) - 1:
            parts.append(f'<text x="{x + step * 0.32:.1f}" y="{height - 6}" text-anchor="middle">{h(key[5:])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def bar_list(items: Sequence[tuple[str, int]], *, tone: str = "", href: str = "") -> str:
    if not items:
        return empty("No data yet")
    top = max(v for _, v in items) or 1
    rows = []
    for name, value in items:
        width = 100 * value / top
        name_html = link(href.format(name=name), label(name)) if href else h(label(name))
        rows.append(f'<div class="hbar"><span class="name" title="{h(name)}">{name_html}</span>'
                    f'<svg viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true"><rect class="track" '
                    f'width="100" height="10" rx="5"/><rect class="fill {h(tone)}" width="{width:.2f}" height="10" rx="5"/>'
                    f'</svg><span class="num right">{num(value)}</span></div>')
    return '<div class="hbars">' + "".join(rows) + "</div>"


def stacked_list(items: Sequence[tuple[str, int, int]], *, href: str = "") -> str:
    if not items:
        return empty("No agent runs yet")
    top = max((ok or 0) + (bad or 0) for _, ok, bad in items) or 1
    rows = []
    for name, ok, bad in items:
        ok, bad = ok or 0, bad or 0
        w_ok, w_bad = 100 * ok / top, 100 * bad / top
        rows.append(f'<div class="hbar"><span class="name">{link(href.format(name=name), name) if href else h(name)}'
                    f'</span><svg viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true"><rect class="track" '
                    f'width="100" height="10" rx="5"/><rect class="fill alt" width="{w_ok:.2f}" height="10"/>'
                    f'<rect class="fill bad" x="{w_ok:.2f}" width="{w_bad:.2f}" height="10"/></svg>'
                    f'<span class="num right">{ok}/{ok + bad}</span></div>')
    return ('<div class="hbars">' + "".join(rows) + '</div><div class="legend"><span><i class="c2"></i>completed</span>'
            '<span><i class="c4"></i>failed or denied</span></div>')


def progress(done: int, total: int) -> str:
    width = 100 * done / total if total else 0
    return (f'<svg class="progress" viewBox="0 0 100 6" preserveAspectRatio="none" aria-label="{done} of {total}">'
            f'<rect class="track" width="100" height="6" rx="3" fill="currentColor" opacity=".12"/>'
            f'<rect width="{width:.1f}" height="6" rx="3" fill="currentColor"/></svg>')


# -- layout ---------------------------------------------------------------------------------------------------------

NAV = [
    ("OVERVIEW", [("Lite Dashboard", "/", "dashboard", None), ("Advanced Control Center", "/advanced", "sliders", None)]),
    ("EVENT INTELLIGENCE", [("Events", "/events", "events", None), ("Venues", "/venues", "venue", None),
                            ("Ticket links", "/tickets", "external", None),
                            ("Sources", "/sources", "source", None), ("Webkilder", "/websources", "globe", None),
                            ("Geographic quality", "/coverage", "globe", None),
                            ("Data quality", "/quality", "quality", None)]),
    ("AGENT OPERATIONS", [("Orkestrering", "/orchestration", "workflow", None),
                          ("Agents", "/agents", "agent", None), ("Tasks", "/tasks", "tasks", None),
                          ("Workflows", "/workflows", "workflow", None), ("Research", "/research", "research", None),
                          ("Agent activity", "/activity", "activity", None)]),
    ("EDITORIAL STUDIO", [("Production line", "/studio", "workflow", None),
                          ("Editorial overview", "/editorial", "editorial", None),
                          ("Editorial calendar", "/editorial/calendar", "calendar", None),
                          ("Article drafts", "/drafts", "draft", None), ("Review queue", "/review", "review", "reviews"),
                          ("Site exceptions", "/exceptions", "alert", "exceptions"),
                          ("Editorial monitoring", "/editorial/monitoring", "activity", None),
                          ("Published content", "/published", "publish", "planned")]),
    ("MEDIA", [("Media Studio", "/media-studio", "image", None), ("Image research", "/media", "research", None),
               ("Image library", "/media?usable=1", "library", None),
               ("Rights and attribution", "/media/rights", "rights", None)]),
    ("OPERATIONS", [("Operations", "/operations", "activity", None), ("Scheduler", "/scheduler", "clock", None),
                    ("System health", "/health", "health", None),
                    ("Logs", "/logs", "logs", None), ("Backups", "/backups", "backup", None)]),
    ("SITE MANAGEMENT", [("Gå live", "/golive", "publish", None),
                         ("Indbakke", "/inbox", "draft", "inbox"),
                         ("Fremhævet og sponsoreret", "/featured", "spark", None),
                         ("Sociale medier", "/settings/social", "publish", None),
                         ("Status by site", "/management", "sites", None),
                         ("Legal & Compliance", "/management/legal", "shield", None),
                         ("Advertising & Affiliates", "/management/advertising", "publish", None),
                         ("Public files", "/management/files", "draft", None),
                         ("SEO & metadata", "/management/seo", "search", None),
                         ("Brand & identity", "/management/identity", "spark", None),
                         ("Changes & publishing", "/management/changes", "review", None)]),
    ("PLATFORM", [("Sites", "/sites", "sites", None), ("Geography", "/geography", "map", None),
                  ("Website preview", "/website-preview", "eye", None),
                  ("Site configuration", "/platform/config", "sliders", None),
                  ("Configuration", "/settings", "settings", None),
                  ("AI til agenterne", "/settings/ai", "agent", None),
                  ("AI (avanceret)", "/settings/providers", "agent", None),
                  ("Agent settings", "/settings/agents", "sliders", None), ("System settings", "/settings/system", "lock",
                                                                            None),
                  ("Updates", "/settings/updates", "download", None)]),
]


def _active(path: str, href: str, full: str) -> bool:
    if href == "/":
        return path == "/"
    if "?" in href:
        return full == href
    if href in ("/media", "/settings", "/editorial", "/management") and path != href:
        return False
    return path == href or path.startswith(href + "/")


def layout(req: Request, title: str, body: str, *, crumbs: Sequence[tuple[str, str]] = (), counts: dict | None = None,
           shadow_mode: bool = True, live_sites: int = 0) -> str:
    counts = counts or {}
    full = req.path + ("?" + "&".join(f"{k}={v[0]}" for k, v in req.query.items()) if req.query else "")
    nav = []
    for group, items in NAV:
        links = []
        for text, href, icon_name, extra in items:
            badge_html = ""
            if extra == "planned":
                badge_html = '<span class="planned">PLANNED</span>'
            elif extra and counts.get(extra):
                badge_html = f'<span class="count">{h(counts[extra])}</span>'
            active = " active" if _active(req.path, href, full) else ""
            links.append(f'<a href="{h(href)}" class="{active.strip()}"{" aria-current=page" if active else ""}>'
                         f"{icon(icon_name)}<span>{h(text)}</span>{badge_html}</a>")
        nav.append(f'<div class="nav-group"><div class="nav-label">{h(group)}</div>{"".join(links)}</div>')
    user = req.user
    initials = "".join(part[0] for part in (user.display_name if user else "?").split()[:2]).upper()
    trail = "".join(f'<span class="sep">/</span><a href="{h(href)}">{h(text)}</a>' if href else
                    f'<span class="sep">/</span><strong>{h(text)}</strong>' for text, href in crumbs)
    if shadow_mode and live_sites:
        shadow = (f'<span class="pulse"></span>Shadow mode on · agents publish nothing externally · {live_sites} '
                  f'site{"s" if live_sites != 1 else ""} live')
    elif shadow_mode:
        shadow = '<span class="pulse"></span>Shadow mode on · nothing is published'
    else:
        shadow = '<span class="pulse off"></span>Shadow mode OFF'
    return f"""<!doctype html>
<html lang="en" data-theme="light"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{h(title)} · Event Universe</title><link rel="stylesheet" href="{CSS}"><link rel="icon" href="/static/favicon.svg">
<script src="{JS}" defer></script></head>
<body><div class="app">
<aside class="sidebar" aria-label="Main navigation">
<a class="brand" href="/"><svg class="brand-mark" aria-hidden="true"><use href="{SPRITE}#logo"></use></svg>
<span><span class="brand-word">EVENT UNIVERSE</span><span class="brand-sub">CONTROL CENTER</span></span></a>
<nav class="nav">{"".join(nav)}</nav>
<div class="sidebar-foot"><div class="shadow">{shadow}</div></div>
</aside>
<div class="main">
<header class="topbar">
<button class="icon-btn menu-toggle" type="button" data-menu-toggle aria-label="Open navigation">{icon("menu")}</button>
<div class="crumbs"><a href="/">Control Center</a>{trail}</div>
<div class="spacer"></div>
<form class="search" method="get" action="/events" role="search">{icon("search")}<input type="search" name="q"
 placeholder="Search events…  ( / )" aria-label="Search events" data-global-search></form>
<button class="icon-btn" type="button" data-theme-toggle aria-label="Toggle dark mode">{icon("moon")}</button>
<div class="user"><span class="avatar">{h(initials)}</span><span class="who"><strong>{h(user.display_name if user else "")}
</strong><div class="role">{h(user.role if user else "")}</div></span></div>
{post_form(req, "/logout", f'<button class="icon-btn" type="submit" aria-label="Sign out" title="Sign out" data-keep>{icon("logout")}</button>')}
</header>
<main class="content">{notices(req)}{body}</main>
</div></div></body></html>"""


def bare_page(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="en" data-theme="light"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{h(title)} · Event Universe</title>
<link rel="stylesheet" href="{CSS}"><link rel="icon" href="/static/favicon.svg">
<script src="{JS}" defer></script></head><body>{body}</body></html>"""
