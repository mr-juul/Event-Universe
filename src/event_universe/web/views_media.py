"""Control Center → Media Studio: the central Media Engine shared by every Event site.

Overview, library (search and filters), detail (documentation, rights, links, sites, variants, history), review
queue (rights decisions and suggestions) and event coverage. Viewers can look; only editors and admins change
metadata, rights or links, and every change is written to the media history and the audit log. Images whose rights
are not approved are never fetched from their source: the studio shows only files that were uploaded here."""
from __future__ import annotations

import json

from . import ui
from .base import act, actor, can, cc, render
from .http import HTTPError, Request, Response
from .ui import h
from ..media import registry as reg, store as store_mod
from ..media.registry import LABELS, LICENSE_TYPES, STATUSES, MediaRegistry

TONES = {"approved": "ok", "pending_review": "warn", "unknown": "", "rejected": "bad", "expired": "bad",
         "revoked": "bad"}
LICENSE_LABELS = {"unknown": "Unknown", "own_work": "Own work", "licensed": "Licensed (agreement)",
                  "public_domain": "Public domain", "creative_commons": "Creative Commons"}


def _registry(req: Request) -> MediaRegistry:
    return MediaRegistry(cc(req).conn, store_mod.LocalMediaStore(cc(req).settings.media), clock=cc(req).clock)


def _media_id(req: Request) -> str:
    media_id = req.params.get("media_id", "")
    if not reg.valid_media_id(media_id):
        raise HTTPError(404)
    return media_id


def _status_badge(row, today) -> str:
    status = reg.effective_status(row, today)
    return ui.badge(status, TONES.get(status), text=LABELS.get(status, status))


def _thumb(row, *, cls: str = "media-thumb") -> str:
    if row["storage_key"]:
        return (f'<img class="{h(cls)}" src="/media-studio/file/{h(row["media_id"])}/thumb" alt="{h(row["alt_text"])}" '
                f'loading="lazy" width="240" height="160">')
    return (f'<div class="{h(cls)} media-ref" title="Reference only: not downloaded">{ui.icon("image")}'
            "<span>Reference only</span></div>")


def _tabs(active: str) -> str:
    return ui.tabs([("Overview", "/media-studio", active == "overview"),
                    ("Library", "/media-studio/library", active == "library"),
                    ("Review", "/media-studio/review", active == "review"),
                    ("Events and sites", "/media-studio/events", active == "events")])


# -- pages ---------------------------------------------------------------------------------------------------------

def overview(req: Request) -> Response:
    r = _registry(req)
    s = r.stats()
    metrics = "".join([
        ui.metric("Images", s["total"], "library", href="/media-studio/library"),
        ui.metric("Approved", s["approved"], "check", href="/media-studio/library?status=approved"),
        ui.metric("Pending review", s["pending_review"], "review", href="/media-studio/review"),
        ui.metric("Unknown rights", s["unknown"], "alert", href="/media-studio/library?status=unknown"),
        ui.metric("Expired", s["expired"], "clock", href="/media-studio/library?status=expired"),
        ui.metric("Revoked or rejected", s["revoked"] + s["rejected"], "lock",
                  href="/media-studio/library?status=revoked"),
        ui.metric("Upcoming events without image", s["events_without_images"], "events", href="/media-studio/events"),
        ui.metric("Articles without image", s["articles_without_images"], "editorial"),
        ui.metric("Missing documentation", s["missing_documentation"], "rights",
                  href="/media-studio/library?missing_docs=1"),
        ui.metric("Not attached", s["unattached"], "image", href="/media-studio/library?attached=no"),
        ui.metric("Open suggestions", s["pending_suggestions"], "spark", href="/media-studio/review")])
    upload = ""
    if can(req, "editor"):
        upload = ui.card("Upload image", (
            f'<form method="post" action="/media-studio/upload" enctype="multipart/form-data" class="stack">'
            f'{ui.csrf_field(req)}<div class="field"><label for="f-file">Image file (JPEG, PNG or WebP, max 15 MB)'
            '</label><input id="f-file" type="file" name="file" accept="image/jpeg,image/png,image/webp" required>'
            "</div>"
            + ui.field("title", "Title", required=True)
            + ui.field("alt_text", "Alt text", help_text="Describe what the image shows for screen readers.")
            + ui.field("source_name", "Source", placeholder="Photographer, agency or organiser")
            + ui.field("source_url", "Source page", placeholder="https://")
            + ui.field("creator", "Creator")
            + '<p class="muted small">New images start with unknown rights and are never shown publicly until '
              "documented rights are approved.</p>" + ui.button("Upload", kind="primary", icon_name="image")
            + "</form>"), sub="The original is stored unchanged; optimized variants are generated separately.")
    recent, _ = r.search(limit=8)
    today = r.today()
    recent_html = ui.table(["", "Image", "Rights", "Links", "Updated"], [
        (_thumb(x, cls="media-thumb sm"), ui.title_cell(f"/media-studio/media/{x['media_id']}", x["title"] or "(untitled)",
                                                        h(x["source_name"])),
         _status_badge(x, today), ui.num(x["link_count"]), ui.fmt_time(x["updated_at"])) for x in recent],
        empty_text="No images yet", empty_hint="Upload an image or import the Phase 5 candidates from the CLI.")
    body = (ui.page_head("Media Studio", eyebrow="Media", text="One media library for every Event site. Rights are "
                         "checked again every time a page is rendered.")
            + _tabs("overview") + ui.notices(req) + f'<div class="grid metrics">{metrics}</div>'
            + f'<div class="grid cols-2">{ui.card("Recently changed", recent_html, flush=True)}{upload}</div>')
    return render(req, "Media Studio", body, crumbs=(("Media Studio", ""),))


def library(req: Request) -> Response:
    r = _registry(req)
    status = req.arg("status") if req.arg("status") in STATUSES else ""
    attached = req.arg("attached") if req.arg("attached") in ("yes", "no") else ""
    q = req.arg("q")[:100]
    missing = req.arg("missing_docs") == "1"
    page = req.int_arg("page", 1)
    per = 48
    rows, total = r.search(status=status, q=q, attached=attached, missing_docs=missing, limit=per,
                           offset=(page - 1) * per)
    today = r.today()
    bar = ui.filter_bar(req, ui.field("q", "Search", q, kind="search", placeholder="Title, source, creator")
                        + ui.select("status", "Rights", [(s, LABELS[s]) for s in STATUSES], status)
                        + ui.select("attached", "Attached", [("yes", "Attached"), ("no", "Not attached")], attached)
                        + ui.select("missing_docs", "Documentation", [("1", "Missing documentation")],
                                    "1" if missing else ""))
    tiles = "".join(
        f'<a class="media-tile" href="/media-studio/media/{h(x["media_id"])}">{_thumb(x)}'
        f'<span class="media-tile-body"><strong>{h(x["title"] or "(untitled)")}</strong>'
        f'<span class="muted small">{h(x["source_name"] or "no source")} · {ui.num(x["link_count"])} links</span>'
        f'{_status_badge(x, today)}</span></a>' for x in rows)
    body = (ui.page_head("Media library", eyebrow="Media Studio", text=f"{ui.num(total)} images")
            + _tabs("library") + ui.notices(req) + bar
            + (f'<div class="media-grid">{tiles}</div>' if rows else ui.empty("No images match", "Change the filters."))
            + ui.pager(req, total, page, per))
    return render(req, "Media library", body, crumbs=(("Media Studio", "/media-studio"), ("Library", "")))


def detail(req: Request) -> Response:
    media_id = _media_id(req)
    r = _registry(req)
    try:
        row = r.get(media_id)
    except reg.MediaError:
        raise HTTPError(404) from None
    today = r.today()
    editor = can(req, "editor")
    usable, reason = reg.usability(row, today)
    tags = ", ".join(json.loads(row["tags_json"] or "[]"))
    sites_allowed = json.loads(row["allowed_sites_json"]) if row["allowed_sites_json"] else None
    preview = (f'<img class="media-preview" src="/media-studio/file/{h(media_id)}/card" alt="{h(row["alt_text"])}" '
               f'width="{h(row["width"] or 960)}" height="{h(row["height"] or 640)}">' if row["storage_key"] else
               _thumb(row, cls="media-preview") + f'<p class="small">Source image: {ui.ext_link(row["original_url"])}</p>')
    docs = ui.kv([
        ("Rights", _status_badge(row, today) + f' <span class="muted small">{h(reason)}</span>'),
        ("Licence", h(LICENSE_LABELS.get(row["license_type"], row["license_type"]))
         + (f" · {h(row['license_name'])}" if row["license_name"] else "")),
        ("Licence URL", ui.ext_link(row["license_url"]) if row["license_url"] else "—"),
        ("Evidence", h(row["rights_evidence"]) or '<span class="muted">missing</span>'),
        ("Attribution", h(row["attribution"]) or "—"),
        ("Expires", h(row["rights_expires_at"] or "no expiry")),
        ("Sites allowed", h(", ".join(sites_allowed)) if sites_allowed else "all sites"),
        ("Reviewed", h(row["reviewed_by"] or "—") + (" " + ui.fmt_time(row["reviewed_at"]) if row["reviewed_at"] else "")),
        ("Review note", h(row["review_note"]) or "—"),
        ("Source", h(row["source_name"]) or "—"), ("Source page", ui.ext_link(row["source_url"]) if row["source_url"]
                                                     else "—"),
        ("Original URL", ui.ext_link(row["original_url"]) if row["original_url"] else "—"),
        ("Creator", h(row["creator"]) or "—"), ("Alt text", h(row["alt_text"]) or '<span class="muted">missing</span>'),
        ("Tags", h(tags) or "—"), ("Description", h(row["description"]) or "—"),
        ("File", h(f"{row['format'] or 'reference'} · {row['width'] or '?'}×{row['height'] or '?'} · "
                   f"{(row['file_size'] or 0) // 1024} KB") if row["storage_key"] else "reference only (not stored)"),
        ("SHA-256", f'<code>{h(row["sha256"] or "—")}</code>'),
        ("Created", h(row["created_by"]) + " " + ui.fmt_time(row["created_at"]))])
    links = r.links(media_id)
    links_html = ui.table(["Target", "Role", "Caption", ""], [
        (ui.link(f"/events/{x['target_id']}" if x["target_type"] == "event" else f"/drafts/{x['target_id']}",
                 f"{x['target_type']}: {x['label'] or x['target_id']}"), h(x["role"]), h(x["caption"]),
         ui.action_button(req, f"/media-studio/media/{media_id}/unlink", "Unlink", kind="ghost",
                          fields={"target_type": x["target_type"], "target_id": x["target_id"]}, allowed=editor))
        for x in links], empty_text="Not attached to any event or article")
    sites = r.sites_using(media_id)
    sites_html = ui.table(["Site", "Shown"], [
        (h(f"{x['name'] or x['domain']} ({x['domain']})"),
         ui.badge("yes" if x["usable"] else "no", "ok" if x["usable"] else "bad", text="shown" if x["usable"] else
                  x["reason"])) for x in sites], empty_text="No site uses this image")
    variants = r.variants(media_id)
    variants_html = ui.table(["Variant", "Format", "Size", "Bytes"], [
        (h(v["variant"]), h(v["format"]), h(f"{v['width']}×{v['height']}"), ui.num(v["file_size"])) for v in variants],
        empty_text="No variants", empty_hint="Variants are generated when an image file is uploaded with Pillow "
                                             "available; references and stdlib uploads have none.")
    history_html = ui.table(["When", "Action", "Status", "By", "Note"], [
        (ui.fmt_time(x["occurred_at"]), h(x["action"]), h(f"{x['from_status'] or ''} → {x['to_status']}"
                                                          if x["to_status"] else ""), h(x["actor"]), h(x["note"]))
        for x in r.history(media_id)], empty_text="No history")
    forms = ""
    if editor:
        site_rows = cc(req).conn.execute("SELECT site_id, domain, name FROM sites ORDER BY domain").fetchall()
        site_boxes = "".join(
            f'<label class="check"><input type="checkbox" name="site" value="{h(s["site_id"])}"'
            f'{" checked" if sites_allowed and s["site_id"] in sites_allowed else ""}> {h(s["name"] or s["domain"])}'
            "</label>" for s in site_rows)
        rights_form = ui.post_form(req, f"/media-studio/media/{media_id}/rights", (
            ui.select("status", "Decision", [(s, LABELS[s]) for s in STATUSES], row["rights_status"], blank=None)
            + ui.select("license_type", "Licence type", [(t, LICENSE_LABELS[t]) for t in LICENSE_TYPES],
                        row["license_type"], blank=None)
            + ui.field("license_name", "Licence name", row["license_name"], placeholder="e.g. CC BY 4.0, press agreement")
            + ui.field("license_url", "Licence URL", row["license_url"] or "", placeholder="https://")
            + ui.field("evidence", "Evidence", row["rights_evidence"], kind="textarea", required=False,
                       help_text="Where and how the permission is documented (agreement, e-mail, licence page).")
            + ui.field("attribution", "Attribution (shown publicly)", row["attribution"], placeholder="Foto: …")
            + ui.field("expires_at", "Rights expire", row["rights_expires_at"] or "", kind="date")
            + f'<div class="field"><span class="label">Sites (none checked = all sites)</span>{site_boxes}</div>'
            + ui.field("note", "Reason / note", help_text="Required to reject or revoke.")
            + ui.button("Save rights decision", kind="primary", icon_name="rights")), cls="stack")
        meta_form = ui.post_form(req, f"/media-studio/media/{media_id}/metadata", (
            ui.field("title", "Title", row["title"]) + ui.field("alt_text", "Alt text", row["alt_text"])
            + ui.field("description", "Description", row["description"], kind="textarea")
            + ui.field("creator", "Creator", row["creator"]) + ui.field("source_name", "Source", row["source_name"])
            + ui.field("source_url", "Source page", row["source_url"] or "", placeholder="https://")
            + ui.field("tags", "Tags", tags, help_text="Comma separated")
            + ui.button("Save metadata", icon_name="check")), cls="stack")
        link_form = ui.post_form(req, f"/media-studio/media/{media_id}/link", (
            ui.select("target_type", "Attach to", [("event", "Event"), ("article", "Article")], "event", blank=None)
            + ui.field("target_id", "Event or article id", required=True)
            + ui.select("role", "Role", [("primary", "Primary image"), ("gallery", "Gallery")], "primary", blank=None)
            + ui.field("caption", "Caption") + ui.button("Attach", icon_name="check")), cls="stack")
        forms = (ui.card("Rights decision", rights_form, sub="Approval requires a licence type and evidence. "
                         "Creative Commons NC/ND and unknown rights are refused.")
                 + ui.card("Attach", link_form) + ui.card("Metadata", meta_form))
    body = (ui.page_head(row["title"] or "(untitled)", eyebrow="Media Studio",
                         text=("Usable on the sites that show it." if usable else
                               f"Not shown on any site: {h(reason)}."))
            + ui.notices(req)
            + f'<div class="grid cols-2"><div>{ui.card("Image", preview)}{ui.card("Documentation", docs)}</div>'
            f'<div>{ui.card("Attached to", links_html, flush=True)}{ui.card("Sites using this image", sites_html, flush=True)}'
            f'{forms}</div></div>'
            + ui.card("Variants", variants_html, flush=True) + ui.card("History", history_html, flush=True))
    return render(req, row["title"] or "Media", body, crumbs=(("Media Studio", "/media-studio"),
                                                              ("Library", "/media-studio/library"), (row["title"], "")))


def review(req: Request) -> Response:
    r = _registry(req)
    editor = can(req, "editor")
    pending, _ = r.search(status="pending_review", limit=100)
    unknown, unknown_total = r.search(status="unknown", attached="yes", limit=50)
    today = r.today()

    def rows(items):
        return [(_thumb(x, cls="media-thumb sm"),
                 ui.title_cell(f"/media-studio/media/{x['media_id']}", x["title"] or "(untitled)",
                               h(x["source_name"] or x["original_url"] or "")),
                 _status_badge(x, today), h(x["rights_evidence"][:80]) or '<span class="muted">no evidence</span>',
                 ui.link(f"/media-studio/media/{x['media_id']}", "Decide") + (ui.post_form(
                     req, f"/media-studio/media/{x['media_id']}/rights",
                     '<input type="hidden" name="status" value="rejected"><input type="text" name="note" required '
                     'placeholder="Reason" aria-label="Reason" maxlength="500"> '
                     + ui.button("Reject", kind="danger", small=True), cls="inline media-reject") if editor else ""))
                for x in items]
    headers = ["", "Image", "Rights", "Evidence", ""]
    suggestions = cc(req).conn.execute(
        "SELECT s.*, a.title, a.original_url FROM media_suggestions s JOIN media_assets a ON a.media_id = s.media_id "
        "WHERE s.status = 'proposed' ORDER BY s.created_at LIMIT 100").fetchall()
    sugg_html = ui.table(["Image", "For", "Proposed by", "Reason", ""], [
        (ui.link(f"/media-studio/media/{s['media_id']}", s["title"] or s["original_url"] or s["media_id"]),
         h(f"{s['target_type']}: {s['target_id']}"), h(s["proposed_by"]), h(s["reason"]),
         ui.action_button(req, f"/media-studio/suggestions/{s['suggestion_id']}/accept", "Accept", allowed=editor)
         + ui.action_button(req, f"/media-studio/suggestions/{s['suggestion_id']}/dismiss", "Dismiss", kind="ghost",
                            allowed=editor)) for s in suggestions],
        empty_text="No open suggestions", empty_hint="The future image-research agent will propose images here. "
                                                     "Accepting a suggestion never approves rights.")
    body = (ui.page_head("Rights review", eyebrow="Media Studio", text="Approve only with documented rights. "
                         "Rejecting needs a reason. Every decision is logged.")
            + _tabs("review") + ui.notices(req)
            + ui.card(f"Pending review ({len(pending)})", ui.table(headers, rows(pending),
                                                                  empty_text="Nothing waiting"), flush=True)
            + ui.card(f"Attached but unknown rights ({unknown_total})", ui.table(headers, rows(unknown),
                                                                                empty_text="None"), flush=True,
                      sub="Not shown anywhere until reviewed.")
            + ui.card("Suggestions", sugg_html, flush=True))
    return render(req, "Rights review", body, crumbs=(("Media Studio", "/media-studio"), ("Review", "")))


def events(req: Request) -> Response:
    conn = cc(req).conn
    r = _registry(req)
    today = r.today().isoformat()
    missing = conn.execute(
        "SELECT e.event_id, COALESCE(e.display_title, e.canonical_title) AS title, e.start_date, "
        "(SELECT group_concat(s.name, ', ') FROM event_site_links l JOIN sites s ON s.site_id = l.site_id WHERE "
        "l.event_id = e.event_id AND l.active = 1) AS sites FROM events e WHERE e.start_date >= ? AND "
        "e.event_status NOT IN ('cancelled', 'archived') AND EXISTS (SELECT 1 FROM event_site_links l WHERE "
        "l.event_id = e.event_id AND l.active = 1) AND NOT EXISTS (SELECT 1 FROM media_links m JOIN media_assets a ON "
        "a.media_id = m.media_id WHERE m.target_type = 'event' AND m.target_id = e.event_id AND a.rights_status = "
        "'approved' AND (a.rights_expires_at IS NULL OR a.rights_expires_at >= ?)) ORDER BY e.start_date LIMIT 200",
        (today, today)).fetchall()
    missing_html = ui.table(["Event", "Date", "Sites", "Id"], [
        (ui.link(f"/events/{x['event_id']}", x["title"]), ui.fmt_date(x["start_date"]), h(x["sites"] or ""),
         f'<code>{h(x["event_id"])}</code>') for x in missing], empty_text="Every upcoming event has an image")
    multi = conn.execute(
        "SELECT a.media_id, a.title, COUNT(DISTINCT l.site_id) AS n, group_concat(DISTINCT s.name) AS names FROM "
        "media_assets a JOIN media_links m ON m.media_id = a.media_id AND m.target_type = 'event' JOIN event_site_links l "
        "ON l.event_id = m.target_id AND l.active = 1 JOIN sites s ON s.site_id = l.site_id GROUP BY a.media_id "
        "ORDER BY n DESC, a.title LIMIT 100").fetchall()
    multi_html = ui.table(["Image", "Sites", "Where"], [
        (ui.link(f"/media-studio/media/{x['media_id']}", x["title"] or x["media_id"]), ui.num(x["n"]), h(x["names"]))
        for x in multi], empty_text="No images are attached to events yet")
    body = (ui.page_head("Events and sites", eyebrow="Media Studio",
                         text="Events without an approved image use the brand fallback; that never blocks publishing.")
            + _tabs("events") + ui.notices(req)
            + ui.card(f"Upcoming events without an approved image ({len(missing)})", missing_html, flush=True)
            + ui.card("Images by number of sites", multi_html, flush=True,
                      sub="One image record serves every site; rights are checked per site at render time."))
    return render(req, "Events and sites", body, crumbs=(("Media Studio", "/media-studio"), ("Events", "")))


def file(req: Request) -> Response:
    """Staff preview of stored files only (never proxies external URLs)."""
    media_id = _media_id(req)
    name = req.params.get("name", "")
    if name not in ("thumb", "card", "hero", "original"):
        raise HTTPError(404)
    conn = cc(req).conn
    row = conn.execute("SELECT storage_key, format FROM media_assets WHERE media_id = ?", (media_id,)).fetchone()
    if row is None or not row["storage_key"]:
        raise HTTPError(404)
    key, fmt = row["storage_key"], row["format"]
    if name != "original":
        hit = conn.execute("SELECT storage_key, format FROM media_variants WHERE media_id = ? AND variant = ? ORDER BY "
                           "format = 'webp' DESC LIMIT 1", (media_id, name)).fetchone()
        if hit:
            key, fmt = hit["storage_key"], hit["format"]
    try:
        data = store_mod.LocalMediaStore(cc(req).settings.media).get(key)
    except (OSError, ValueError):
        raise HTTPError(404) from None
    return Response(data, content_type=f"image/{fmt}", headers=[("Cache-Control", "private, max-age=300")])


# -- actions -------------------------------------------------------------------------------------------------------

def upload(req: Request) -> Response:
    item = req.files.get("file")
    if not item or not item[1]:
        return Response.redirect("/media-studio", error="Choose an image file to upload.")
    filename, data = item
    try:
        media_id, created = _registry(req).register_file(
            data, actor=actor(req), title=req.field("title", limit=200), filename=filename,
            source_name=req.field("source_name", limit=200), source_url=req.field("source_url", limit=2000) or None,
            creator=req.field("creator", limit=200), alt_text=req.field("alt_text", limit=300))
    except ValueError as exc:
        return Response.redirect("/media-studio", error=str(exc))
    return Response.redirect(f"/media-studio/media/{media_id}",
                             notice="Image uploaded. Rights are unknown until reviewed." if created else
                             "This exact file is already in the library.")


def rights_post(req: Request) -> Response:
    media_id = _media_id(req)
    back = req.headers.get("referer", "")
    back = "/media-studio/review" if back.endswith("/media-studio/review") else f"/media-studio/media/{media_id}"
    r = _registry(req)

    def run() -> str:
        status = req.field("status", limit=40)
        if status == "revoked":
            r.revoke(media_id, actor=actor(req), note=req.field("note", limit=1000))
            return "Rights revoked. The image disappears from every site now."
        if status == "rejected" and not req.field("license_type"):
            row = r.get(media_id)
            r.set_rights(media_id, "rejected", actor=actor(req), license_type=row["license_type"],
                         license_name=row["license_name"], license_url=row["license_url"],
                         evidence=row["rights_evidence"], attribution=row["attribution"],
                         note=req.field("note", limit=1000))
            return "Image rejected."
        r.set_rights(media_id, status, actor=actor(req), license_type=req.field("license_type", "unknown", 40),
                     license_name=req.field("license_name", limit=200), license_url=req.field("license_url", limit=2000),
                     evidence=req.field("evidence", limit=2000), attribution=req.field("attribution", limit=300),
                     expires_at=req.field("expires_at", limit=10), allowed_sites=req.form.get("site") or None,
                     note=req.field("note", limit=1000))
        return f"Rights set to {LABELS.get(status, status).lower()}."
    return act(back, run)


def metadata_post(req: Request) -> Response:
    media_id = _media_id(req)
    fields = {k: req.field(k, limit=2000) for k in ("title", "alt_text", "description", "creator", "source_name",
                                                    "source_url")}
    fields["tags"] = [t for t in req.field("tags", limit=1000).split(",")]
    return act(f"/media-studio/media/{media_id}",
               lambda: (_registry(req).update_metadata(media_id, fields, actor=actor(req)), "Metadata saved.")[1])


def link_post(req: Request) -> Response:
    media_id = _media_id(req)
    return act(f"/media-studio/media/{media_id}", lambda: (_registry(req).link(
        media_id, req.field("target_type", limit=20), req.field("target_id", limit=80).strip(), actor=actor(req),
        role=req.field("role", "primary", 20), caption=req.field("caption", limit=300)), "Image attached.")[1])


def unlink_post(req: Request) -> Response:
    media_id = _media_id(req)
    return act(f"/media-studio/media/{media_id}", lambda: (_registry(req).unlink(
        media_id, req.field("target_type", limit=20), req.field("target_id", limit=80), actor=actor(req)),
        "Image detached.")[1])


def suggestion_post(req: Request) -> Response:
    try:
        suggestion_id = int(req.params.get("suggestion_id", ""))
    except ValueError:
        raise HTTPError(404) from None
    action = req.params.get("action")
    if action not in ("accept", "dismiss"):
        raise HTTPError(404)
    return act("/media-studio/review", lambda: (_registry(req).decide_suggestion(
        suggestion_id, action == "accept", actor=actor(req), note=req.field("note", limit=500)),
        "Suggestion accepted (rights still need review)." if action == "accept" else "Suggestion dismissed.")[1])
