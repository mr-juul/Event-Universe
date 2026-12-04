"""Public website engine: one WSGI application for every Event site.

Request → validated Host → registered site (active, or inactive with a valid preview token) → effective
configuration (brand, design version, features, settings) → site-scoped data → shared components → cached,
compressed response with strict security headers. The Control Center is a separate application; nothing here
reads Control Center sessions or exposes administrative functions."""
from __future__ import annotations

import gzip
import hashlib
import logging
import re
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from math import ceil
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlencode

from .. import design_system as ds, design_tokens as dt, site_management as sm
from ..config import Settings
from ..db import connect, utc_now
from ..normalize import normalize_domain
from ..site_config import ConfigStore
from ..site_engine import SiteContext, context_for_site
from ..site_management import advertising, legal, public_files, seo as seo_config
from ..sites import SiteRegistry
from ..importers import eventcph as eventcph_import
from ..media import public as media_public, store as media_store
from . import ads as ads_mod, cache as cache_mod, components as c, data, editorial_pages, pages, seo, styleguide

_MEDIA_PATH = re.compile(r"^/media/([0-9a-f-]{36})/(thumb|card|hero|original)\.(webp|jpg|png)$")


def local_date(moment: datetime) -> date:
    return moment.astimezone().date()

LOGGER = logging.getLogger("event_universe.public")
STATIC = Path(__file__).with_name("static")
PREVIEW_COOKIE = "eu_preview"
CSP = ("default-src 'none'; style-src 'self'; img-src 'self' https: data:; font-src 'self'; form-action 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
CONTACT_PATH = "/kontakt"
MAX_FORM_BYTES = 20000
_HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?$")
_SEGMENT = re.compile(r"^[A-Za-z0-9-]{1,120}$")
DEV_SUFFIX = ".localhost"


@dataclass
class Page:
    status: int = 200
    body: str | bytes = ""
    content_type: str = "text/html; charset=utf-8"
    headers: list[tuple[str, str]] = field(default_factory=list)
    cacheable: bool = True
    max_age: int = 60
    cache_control: str | None = None
    csp: str | None = None          # a page of a live ad site gets the policy that lets the ad partner load
    robots_open: bool = False       # a page of a site the owner has put live may be indexed despite Shadow Mode


class NotFound(Exception):
    pass


def _asset_version(name: str = "site.css") -> str:
    return hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:12]


def _editorial_css() -> str:
    """The editorial component stylesheet plus the page compositions of the public 2.0 pages (both tokens only)."""
    return ((STATIC / "editorial.css").read_text(encoding="utf-8") + "\n"
            + (STATIC / "editorial-pages.css").read_text(encoding="utf-8"))


def parse_host(raw: str, *, dev: bool) -> str | None:
    """Registered-domain candidate from a Host header, or None if it is malformed."""
    host = (raw or "").strip().lower()
    if not host or len(host) > 260 or not _HOST.match(host):
        return None
    name = host.rsplit(":", 1)[0] if ":" in host else host
    if dev and name.endswith(DEV_SUFFIX):
        name = name[:-len(DEV_SUFFIX)]
    if name.startswith("www."):
        name = name[4:]
    try:
        return normalize_domain(name)
    except ValueError:
        return None


class PublicEngine:
    def __init__(self, settings: Settings, *, clock: Callable[[], datetime] = utc_now, dev_hosts: bool = False,
                 dev_port: int | None = None, page_cache: cache_mod.PageCache | None = None):
        self.settings, self.clock, self.dev_hosts, self.dev_port = settings, clock, dev_hosts, dev_port
        self.cache = page_cache or cache_mod.PageCache()
        self.asset_version = _asset_version()
        self.editorial_version = hashlib.sha256(_editorial_css().encode("utf-8")).hexdigest()[:12]

    # -- WSGI ------------------------------------------------------------------------------------------------------
    def __call__(self, environ: dict, start_response: Callable):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/") or "/"
        query = environ.get("QUERY_STRING", "")[:2000]
        accept_gzip = "gzip" in environ.get("HTTP_ACCEPT_ENCODING", "")
        if method not in ("GET", "HEAD") and not (method == "POST" and path == CONTACT_PATH):
            return self._send(start_response, self._error(405, "Metoden er ikke tilladt."), method, accept_gzip,
                              environ, extra=[("Allow", "GET, HEAD")])
        if len(path) > 1000 or "\\" in path or "\x00" in path or "/.." in path or "//" in path:
            return self._send(start_response, self._error(400, "Ugyldig adresse."), method, accept_gzip, environ)
        raw_host = environ.get("HTTP_HOST", "")
        bare = raw_host.strip().lower().rsplit(":", 1)[0]
        dev_index = self.dev_hosts and bare in ("localhost", "127.0.0.1")
        domain = bare if dev_index else parse_host(raw_host, dev=self.dev_hosts)
        if domain is None:
            return self._send(start_response, self._error(400, "Ugyldig værtsadresse."), method, accept_gzip,
                              environ)
        conn = connect(self.settings.database_path)
        try:
            if dev_index:
                page = self._dev_index(conn)
            else:
                page = self._site_request(conn, domain, path, query, environ)
        except Exception:  # visitors never see internals
            LOGGER.exception("public engine error on %s %s", raw_host[:100], path[:200])
            page = self._error(500, "Der opstod en fejl. Prøv igen om lidt.")
        finally:
            conn.close()
        return self._send(start_response, page, method, accept_gzip, environ)

    def _site_request(self, conn: sqlite3.Connection, domain: str, path: str, query: str, environ: dict) -> Page:
        row = conn.execute("SELECT * FROM sites WHERE domain = ?", (domain,)).fetchone()
        if row is None:
            return self._error(404, "Siden findes ikke på denne adresse.")
        now = self.clock()
        params = {k: v[0] for k, v in parse_qs(query, keep_blank_values=False).items() if v}
        if path == "/_preview":
            token = params.get("token", "")
            if not cache_mod.preview_allowed(conn, row["site_id"], token, now):
                return self._error(404, "Siden findes ikke på denne adresse.")
            return Page(303, "", headers=[("Location", "/"), (
                "Set-Cookie", f"{PREVIEW_COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=3600"
                + ("; Secure" if self.settings.cookie_secure else ""))], cacheable=False)
        preview = cache_mod.preview_allowed(conn, row["site_id"], _cookie(environ, PREVIEW_COOKIE), now)
        if not row["active"] and not preview:
            return self._error(404, "Siden findes ikke på denne adresse.")
        site = SiteRegistry(conn).get(row["site_id"])
        if environ.get("REQUEST_METHOD", "GET").upper() == "POST":
            return self._contact_post(conn, site, environ, preview)
        moved = self._old_address(conn, site, path, now)
        if moved:
            return Page(301, "", headers=[("Location", moved)], max_age=3600)
        return self.render(conn, site, path, params, preview=preview)

    # -- rendering entry point (also used in-process by the Control Center's Website Preview) ----------------------
    def render(self, conn: sqlite3.Connection, site, path: str, params: dict[str, str], *, preview: bool) -> Page:
        today = local_date(self.clock())
        if path.startswith("/media/"):
            return self._media(conn, site, path, today, preview)
        key = None
        if not preview:
            key = (site.site_id, cache_mod.fingerprint(conn, site.site_id, today, self.settings.shadow_mode), path,
                   tuple(sorted(params.items())))
            hit = self.cache.get(key)
            if hit is not None:
                return hit
        ctx = context_for_site(conn, site)
        if ctx.seo.get("social_image"):
            ctx = replace(ctx, social_image=self._social_image(conn, ctx, today))
        try:
            page = self._route(conn, ctx, path, params, today, preview)
        except NotFound:
            page = self._not_found(ctx, preview)
        if preview:
            page.cacheable = False
            page.headers.append(("X-Robots-Tag", "noindex, nofollow"))
        elif self._indexable(preview, ctx) and not self._site_indexable(ctx, preview):
            page.headers.append(("X-Robots-Tag", "noindex, nofollow"))  # staging or a site set to noindex
        page.robots_open = self._indexable(preview, ctx)
        if page.content_type.startswith("text/html") and self.ads(ctx, preview) and ads_mod.loads_on(path):
            page.csp = ads_mod.AD_CSP
        if key is not None and page.cacheable and page.status == 200:
            self.cache.put(key, page)
        return page

    def _route(self, conn, ctx: SiteContext, path: str, params: dict, today: date, preview: bool) -> Page:
        f = ctx.features
        parts = [p for p in path.split("/") if p]
        if path == "/":
            return self._home(conn, ctx, today, preview)
        if path == "/robots.txt":
            return Page(body=public_files.robots_txt(
                seo.base_url(self.seo_site(ctx).domain), indexable=self._site_indexable(ctx, preview),
                rules=(ctx.files.get("robots") or {}).get("rules"), reason=self._noindex_reason(ctx, preview)),
                content_type="text/plain; charset=utf-8", max_age=3600)
        if path == "/sitemap.xml":
            return Page(body=self._sitemap(conn, ctx, today, preview), content_type="application/xml; charset=utf-8",
                        max_age=3600)
        if path in ("/ads.txt", "/.well-known/security.txt") or path.endswith((".html", ".txt")) or \
                path in self._INFO_PATHS:
            page = self._managed_file_or_page(ctx, path, today, preview, params)
            if page is not None:
                return page
        if path == "/assets/ads.js":
            return Page(body=ads_mod.ADS_JS, content_type="text/javascript; charset=utf-8", max_age=31536000)
        if path == "/assets/site.css":
            return Page(body=(STATIC / "site.css").read_text(encoding="utf-8"), content_type="text/css; charset=utf-8",
                        max_age=31536000)
        if path == "/assets/editorial.css":
            return Page(body=_editorial_css(), content_type="text/css; charset=utf-8", max_age=31536000)
        if path == "/assets/theme.css":
            return Page(body=ds.theme_tokens_css(ctx.brand, ctx.design_version), content_type="text/css; charset=utf-8",
                        max_age=31536000)
        if path == "/assets/logo.svg":
            return Page(body=c.logo_svg(ctx.brand), content_type="image/svg+xml", max_age=86400)
        if parts and parts[0] == "_design" and (self.dev_hosts or preview):
            return self._design(conn, ctx, path, params, preview)
        if parts and parts[0] == "events" and f["event_calendar"]:
            if len(parts) == 1:
                return self._listing(conn, ctx, params, today, preview)
            if f["event_details"] and len(parts) in (2, 3) and all(_SEGMENT.match(p) for p in parts[1:]):
                return self._event(conn, ctx, parts[1], parts[2] if len(parts) == 3 else None, today, preview)
        if path == "/weekend" and f["weekend_guides"] and f["event_calendar"]:
            return self._listing(conn, ctx, {**params, "when": "weekend"}, today, preview, title="Denne weekend",
                                 base="/weekend")
        if parts and parts[0] == "articles" and f["editorial_articles"]:
            if len(parts) == 1:
                return self._articles(conn, ctx, today, preview)
            if len(parts) in (2, 3) and all(_SEGMENT.match(p) for p in parts[1:]):
                return self._article(conn, ctx, parts[1], parts[2] if len(parts) == 3 else None, today, preview)
        if parts and parts[0] == "fremhaevet" and len(parts) in (2, 3) and all(_SEGMENT.match(p) for p in parts[1:]) \
                and self.editorial(ctx):
            return editorial_pages.featured_page(self, conn, ctx, parts[1], parts[2] if len(parts) == 3 else None,
                                                 today, preview, not_found=NotFound, page_cls=Page)
        raise NotFound

    # -- helpers ---------------------------------------------------------------------------------------------------
    def _media(self, conn, site, path: str, today: date, preview: bool) -> Page:
        """Image files are served only after the rights check for this site; a file on disk is not enough."""
        match = _MEDIA_PATH.match(path)
        if not match:
            return self._error(404, "Billedet findes ikke.")
        media_id, variant, ext = match.groups()
        row = media_public.servable(conn, media_id, site.site_id, today)
        if row is None:
            return self._error(404, "Billedet findes ikke.")
        if variant == "original":
            key, fmt = row["storage_key"], row["format"]
        else:
            fmt = {"webp": "webp", "jpg": "jpeg", "png": "png"}[ext]
            hit = conn.execute("SELECT storage_key FROM media_variants WHERE media_id = ? AND variant = ? AND "
                               "format = ?", (media_id, variant, fmt)).fetchone()
            if hit is None:
                return self._error(404, "Billedet findes ikke.")
            key = hit[0]
        if media_store.EXT[fmt] != ext:
            return self._error(404, "Billedet findes ikke.")
        try:
            data_ = media_store.LocalMediaStore(self.settings.media).get(key)
        except (OSError, media_store.StoreError):
            return self._error(404, "Billedet findes ikke.")
        return Page(body=data_, content_type=f"image/{fmt}", cacheable=True,
                    cache_control="private, no-store" if preview else "public, max-age=3600")

    _INFO_PATHS = frozenset(path for path, _, _ in legal.PAGES.values())

    def _managed_file_or_page(self, ctx: SiteContext, path: str, today: date, preview: bool,
                              params: dict | None = None) -> Page | None:
        """ads.txt, security.txt, verification files and legal/information pages from Site Management. Missing or
        malformed configuration means "not served" (404), never an error page."""
        try:
            if path == "/ads.txt":
                records, _ = advertising.ads_txt_records(ctx.ads)
                body = public_files.ads_txt(ctx.site.domain, records, ctx.files)
                return Page(body=body, content_type="text/plain; charset=utf-8", max_age=3600) if body else None
            if path == "/.well-known/security.txt":
                body = public_files.security_txt(seo.base_url(self.seo_site(ctx).domain), ctx.files, today=today)
                return Page(body=body, content_type="text/plain; charset=utf-8", max_age=3600) if body else None
            verification = public_files.verification_file(ctx.files, path)
            if verification:
                return Page(body=verification[0], content_type=verification[1], max_age=3600)
            info = self._info_document(ctx, path)
            if not info:
                return None
            if not self.editorial(ctx):
                return pages.info_page(self, ctx, info, preview)
            extra = ""
            if info["page"] == "contact" and ctx.features.get("contact_form"):
                extra = editorial_pages.contact_form(ctx, (params or {}).get("status", ""))
            elif info["page"] in ("privacy", "cookies") and self.ads(ctx, preview):
                extra = ads_mod.PRIVACY_BUTTON
            return editorial_pages.info_page(self, ctx, info, preview, extra_html=extra)
        except Exception:  # malformed configuration switches the feature off for this request
            LOGGER.exception("site management configuration error on %s %s", ctx.site.domain, path[:200])
            return None

    def live(self, ctx: SiteContext) -> bool:
        """The owner has put this site on the internet (Local settings → public status), never on staging."""
        return ctx.settings.get("public_status") == "live" and self.settings.environment != "staging"

    def ads(self, ctx: SiteContext, preview: bool) -> dict | None:
        """The ad setup when ads may load on this site's pages (live, approved, consent documented), else None."""
        if preview:
            return None
        return ads_mod.state(ctx, live=self.live(ctx))

    def _indexable(self, preview: bool, ctx: SiteContext | None = None) -> bool:
        if preview:
            return False
        return not self.settings.shadow_mode or (ctx is not None and self.live(ctx))

    def _site_indexable(self, ctx: SiteContext, preview: bool) -> bool:
        """Shadow Mode and preview as before; staging installations and sites set to noindex are never indexed."""
        return (self._indexable(preview, ctx) and self.settings.environment != "staging"
                and seo_config.indexable(ctx.seo))

    def _noindex_reason(self, ctx: SiteContext, preview: bool) -> str:
        if self.settings.shadow_mode and not self.live(ctx):
            return "Shadow Mode: nothing is published yet, so nothing may be indexed."
        if preview:
            return "Preview: this site is not public."
        if self.settings.environment == "staging":
            return "Staging installation: test environments are never indexed."
        return "This site is set to noindex in SEO & Metadata."

    def seo_site(self, ctx: SiteContext):
        """The site as search engines see it: the configured site name and canonical host (default: unchanged)."""
        return replace(ctx.site, domain=seo_config.canonical_domain(ctx.seo, ctx.site),
                       name=seo_config.site_name(ctx.seo, ctx.site))

    def _info_document(self, ctx: SiteContext, path: str) -> dict | None:
        """A legal or information page that is enabled, complete and active for this site; otherwise None (404)."""
        for page, (page_path, _, _) in legal.PAGES.items():
            if path == page_path:
                doc = legal.document(page, ctx.legal, site=ctx.site, settings=ctx.settings, ads=ctx.ads)
                return doc if doc["enabled"] and not doc["problems"] else None
        return None

    def _social_image(self, conn, ctx: SiteContext, today: date) -> str | None:
        """The configured social image, only while the Media Engine allows it on this site."""
        media_id = ctx.seo.get("social_image") or ""
        built = media_public.site_image(conn, media_id, ctx.site.site_id, today) if media_id else None
        return built["hero_url"] if built else None

    def _design(self, conn, ctx: SiteContext, path: str, params: dict, preview: bool) -> Page:
        """Component showcase of the editorial design system (Design D1/D2). Only on the local server (development
        hosts) and in preview; never cached, never indexed, not in the sitemap; synthetic content only.
        ``tokens=defaults`` shows the global defaults; ``accent=legacy`` previews the site's current brand colour
        as accent without storing anything."""
        requested = params.get("design", "")
        version = requested if ds.token_set(requested) == "editorial" else dt.EDITORIAL_VERSION
        defaults = params.get("tokens") == "defaults"
        accent = "legacy" if params.get("accent") == "legacy" else ""
        query = urlencode({"design": version, **({"tokens": "defaults"} if defaults else {}),
                           **({"accent": accent} if accent else {})})
        if path in ("/_design/editorial.css", "/_design/styleguide.css"):
            page = Page(body=(STATIC / path.rsplit("/", 1)[1]).read_text(encoding="utf-8"),
                        content_type="text/css; charset=utf-8", cacheable=False)
        elif path in ("/_design/tokens.css", "/_design", "/_design/"):
            brand_eff = ConfigStore(conn).effective(ctx.site.site_id, "brand")
            resolved = styleguide.resolve(version, brand_eff["data"], brand_eff["sources"], defaults=defaults,
                                          accent=accent)
            if path == "/_design/tokens.css":
                page = Page(body=styleguide.tokens_stylesheet(resolved, brand_eff["data"]),
                            content_type="text/css; charset=utf-8", cacheable=False)
            else:
                assets = {"tokens": f"/_design/tokens.css?{query}",
                          "editorial": f"/_design/editorial.css?v={_asset_version('editorial.css')}",
                          "styleguide": f"/_design/styleguide.css?v={_asset_version('styleguide.css')}"}
                page = Page(body=styleguide.render(site=ctx.site, brand=ctx.brand, resolved=resolved,
                                                   today=local_date(self.clock()),
                                                   mode="defaults" if defaults else "site", assets=assets,
                                                   accent=accent),
                            cacheable=False)
        else:
            raise NotFound
        if not preview:
            page.headers.append(("X-Robots-Tag", "noindex, nofollow"))
        return page

    def _nav(self, ctx: SiteContext) -> list[tuple[str, str]]:
        f = ctx.features
        items = [("Forside", "/", True), ("Events", "/events", f["event_calendar"]),
                 ("Weekend", "/weekend", f["weekend_guides"] and f["event_calendar"]),
                 ("Artikler", "/articles", f["editorial_articles"])]
        return [(text, href) for text, href, on in items if on]

    def _frame(self, ctx: SiteContext, *, title: str, description: str, path: str, main: str, preview: bool,
               og_type: str = "website", image: str | None = None, structured: list | None = None,
               active: str = "") -> Page:
        site, brand = ctx.site, ctx.brand
        public = self.seo_site(ctx)  # site name and canonical host from SEO & Metadata (defaults: unchanged)
        theme_v = hashlib.sha256(ds.theme_tokens_css(brand, ctx.design_version).encode()).hexdigest()[:12]
        full_title = seo_config.full_title(ctx.seo, site, title)
        if path == "/" and ctx.seo.get("default_description"):
            description = ctx.seo["default_description"]
        image = image or ctx.social_image
        open_ = self._indexable(preview, ctx) and self.settings.environment != "staging"
        structured = list(structured or [])
        if path == "/" and (ctx.seo.get("structured_data") or {}).get("organization"):
            logo = brand.get("logo_url") or ""
            structured.append(seo.organization_schema(
                public, description=sm.identity.of(brand).get("description", ""),
                email=ctx.settings.get("contact_email") or "", same_as=[u for _, u in sm.identity.social_links(brand)],
                logo=seo.absolute(public.domain, logo) if logo else ""))
        editorial = self.editorial(ctx)
        sheets = ((f"/assets/editorial.css?v={self.editorial_version}", f"/assets/theme.css?v={theme_v}")
                  if editorial else (f"/assets/site.css?v={self.asset_version}", f"/assets/theme.css?v={theme_v}"))
        head = seo.head(title=full_title, description=description, canonical=seo.base_url(public.domain) + path,
                        site_name=public.name, og_type=og_type,
                        image=seo.absolute(public.domain, image) if image else None,
                        noindex=not open_, robots=seo_config.robots_meta(ctx.seo) if open_ else None,
                        twitter_site=ctx.seo.get("twitter_site") or "",
                        stylesheets=sheets,
                        icon=f"/assets/logo.svg?v={theme_v}", theme_color=brand["colors"]["primary"],
                        structured=structured)
        ad_state = self.ads(ctx, preview)
        if ad_state and ads_mod.loads_on(path):
            head += ads_mod.head_html(ad_state, self.asset_version)
        nav = self._nav(ctx)
        if editorial:
            banner = ('<div class="ed-preview-bar" role="status">Forhåndsvisning – siden er ikke offentlig</div>'
                      if preview else "")
            header_html, footer_html = editorial_pages.chrome(ctx, nav, active, local_date(self.clock()).year)
            html = c.page(lang="da", head=head, banner=banner, design=ctx.design_version,
                          body_class=f"ed images-{brand['image_style']}", header_html=header_html, main=main,
                          footer_html=footer_html).replace('<a class="skip" ', '<a class="ed-skip" ', 1)
            return Page(body=html)
        banner = ('<div class="preview-bar" role="status">Forhåndsvisning – siden er ikke offentlig</div>'
                  if preview else "")
        layout = {**ds.BASE_BRAND["layout"], **(brand.get("layout") or {})}
        html = c.page(lang="da", head=head, banner=banner, design=ctx.design_version,
                      body_class=f"variant-{brand['variant']} images-{brand['image_style']} "
                                 f"cards-{layout['cards']} bg-{layout['background']}",
                      header_html=c.header(ctx, nav, active, search=ctx.features["search"]), main=main,
                      footer_html=c.footer(ctx, nav, local_date(self.clock()).year))
        return Page(body=html)

    @staticmethod
    def editorial(ctx: SiteContext) -> bool:
        """Sites on an editorial design version (2.x) get the editorial pages."""
        return ds.token_set(ctx.design_version) == "editorial"

    def _not_found(self, ctx: SiteContext, preview: bool) -> Page:
        main = ('<section class="section"><div class="wrap narrow"><h1>Siden findes ikke</h1><p>Den side, du leder '
                'efter, findes ikke eller er ikke længere tilgængelig.</p><p><a class="button" href="/events">Se '
                'kommende events</a></p></div></section>')
        if self.editorial(ctx):
            main = editorial_pages.not_found_main()
        page = self._frame(ctx, title="Siden findes ikke", description="Siden findes ikke.", path="/", main=main,
                           preview=True)
        page.status, page.cacheable = 404, False
        return page

    # -- pages -----------------------------------------------------------------------------------------------------
    def _home(self, conn, ctx: SiteContext, today: date, preview: bool) -> Page:
        if self.editorial(ctx):
            return editorial_pages.home(self, conn, ctx, today, preview)
        return pages.home(self, conn, ctx, today, preview)

    def _listing(self, conn, ctx: SiteContext, params: dict, today: date, preview: bool, *, title: str = "Events",
                 base: str = "/events") -> Page:
        if self.editorial(ctx):
            return editorial_pages.listing(self, conn, ctx, params, today, preview, title=title, base=base,
                                           not_found=NotFound)
        site, f, s = ctx.site, ctx.features, ctx.settings
        days, size = int(s["listing_days"]), int(s["page_size"])
        cats = data.categories(conn, site.site_id, today, days)
        category = params.get("category") if params.get("category") in dict(cats) and f["category_filters"] else ""
        when = params.get("when") if params.get("when") in data.WHEN else "all"
        sort = params.get("sort") if params.get("sort") in data.SORTS else "date"
        q = (params.get("q") or "")[:100].strip() if f["search"] else ""
        try:
            page_no = max(1, min(int(params.get("page", "1")), 1000))
        except ValueError:
            page_no = 1
        events, total = data.list_events(conn, site.site_id, today, listing_days=days, when=when, category=category,
                                          q=q, sort=sort, limit=size, offset=(page_no - 1) * size)
        pages = max(1, ceil(total / size))
        if page_no > pages:
            raise NotFound
        city = site.city or site.name
        controls = ""
        if f["search"]:
            controls += (f'<div class="field grow"><label for="lq">Søg</label><input id="lq" type="search" name="q" '
                         f'value="{c.e(q)}" maxlength="100" placeholder="Kunstner, sted eller kategori"></div>')
        if f["category_filters"]:
            options = "".join(f'<option value="{c.e(n)}"{" selected" if n == category else ""}>{c.e(n)} ({k})</option>'
                              for n, k in cats)
            controls += (f'<div class="field"><label for="lc">Kategori</label><select id="lc" name="category">'
                         f'<option value="">Alle kategorier</option>{options}</select></div>')
        if base == "/events":
            controls += ('<div class="field"><label for="lw">Hvornår</label><select id="lw" name="when">'
                         + "".join(f'<option value="{k}"{" selected" if k == when else ""}>{v}</option>'
                                   for k, v in data.WHEN.items()) + "</select></div>")
        controls += ('<div class="field"><label for="ls">Sortér</label><select id="ls" name="sort">'
                     + "".join(f'<option value="{k}"{" selected" if k == sort else ""}>{v}</option>'
                               for k, v in data.SORTS.items()) + "</select></div>")
        form = (f'<form class="filters" method="get" action="{base}" data-component="filters">{controls}'
                '<button class="button" type="submit">Vis</button></form>')
        heading = title if not category else f"{category}"
        intro = (f"{total} {'event' if total == 1 else 'events'} inden for {site.radius_km:g} km af {c.e(city)}"
                 + (f' der matcher “{c.e(q)}”' if q else ""))
        results = (c.event_grid(events, ctx.design_version, city) if events else
                   c.empty("Ingen events matcher dine valg. Prøv en anden kategori eller periode."))
        paging = c.pagination(base, {"q": q, "category": category, "when": when if base == "/events" else "",
                                     "sort": sort if sort != "date" else ""}, page_no, pages)
        main = (f'<section class="page-head"><div class="wrap">{c.breadcrumbs([("Forside", "/"), (title, "")])}'
                f'<h1>{c.e(heading)}</h1><p class="lead">{intro}</p>{form}</div></section>'
                f'<section class="section"><div class="wrap" data-component="search_results">{results}{paging}'
                "</div></section>")
        canonical = base + (f"?{urlencode({'category': category})}" if category else "")
        page = self._frame(ctx, title=f"{heading} i {city}" + (f" – side {page_no}" if page_no > 1 else ""),
                           description=f"{intro}. Find tid, sted og officielle links.", path=canonical, main=main,
                           preview=preview, active=base,
                           structured=[seo.breadcrumb_schema(self.seo_site(ctx), [("Forside", "/"), (title, base)])])
        if q:  # search result pages are not indexed
            page.body = page.body.replace("<title>", '<meta name="robots" content="noindex, follow"><title>', 1)
        return page

    def _event(self, conn, ctx: SiteContext, event_id: str, slug: str | None, today: date, preview: bool) -> Page:
        module = editorial_pages if self.editorial(ctx) else pages
        return module.event(self, conn, ctx, event_id, slug, today, preview, not_found=NotFound, page_cls=Page)

    def _articles(self, conn, ctx: SiteContext, today: date, preview: bool) -> Page:
        module = editorial_pages if self.editorial(ctx) else pages
        return module.articles(self, conn, ctx, today, preview)

    def _article(self, conn, ctx: SiteContext, content_id: str, slug: str | None, today: date, preview: bool) -> Page:
        module = editorial_pages if self.editorial(ctx) else pages
        return module.article(self, conn, ctx, content_id, slug, today, preview, not_found=NotFound, page_cls=Page)

    def _sitemap(self, conn, ctx: SiteContext, today: date, preview: bool) -> str:
        f, s = ctx.features, ctx.settings
        entries: list[tuple[str, str | None]] = [("/", None)]
        if f["event_calendar"]:
            entries.append(("/events", None))
            if f["weekend_guides"]:
                entries.append(("/weekend", None))
            if f["event_details"]:
                events, _ = data.list_events(conn, ctx.site.site_id, today, listing_days=int(s["listing_days"]),
                                             limit=5000)
                entries += [(ev["url"], ev["updated_at"]) for ev in events]
        if f["editorial_articles"]:
            entries.append(("/articles", None))
            entries += [(a["url"], a["modified_at"]) for a in data.articles(conn, _site_dict(ctx.site), today,
                                                                           preview=preview)]
            entries += [(a["url"], a["modified_at"]) for a in data.archived_articles(conn, _site_dict(ctx.site),
                                                                                    today)]
        if (ctx.seo.get("sitemap") or {}).get("info_pages", True):
            try:
                entries += [(doc["path"], None) for doc in legal.available(ctx.legal, site=ctx.site,
                                                                            settings=ctx.settings, ads=ctx.ads)]
            except Exception:  # malformed configuration: the information pages are not served either
                LOGGER.exception("site management configuration error in the sitemap of %s", ctx.site.domain)
        return seo.sitemap(self.seo_site(ctx).domain, entries)

    def _dev_index(self, conn) -> Page:
        port = f":{self.dev_port}" if self.dev_port else ""
        rows = "".join(
            f'<li><a href="http://{c.e(r["domain"])}{DEV_SUFFIX}{port}/">{c.e(r["name"] or r["domain"])}</a> '
            f'<span>{c.e(r["domain"])} · {"aktiv" if r["active"] else "inaktiv – kræver preview-link"} · '
            f'<a href="http://{c.e(r["domain"])}{DEV_SUFFIX}{port}/_design">designsystem (styleguide)</a></span></li>'
            for r in conn.execute("SELECT domain, name, active FROM sites ORDER BY name, domain"))
        body = ('<!doctype html><html lang="da"><head><meta charset="utf-8"><meta name="robots" content="noindex">'
                '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Event Universe – lokale '
                f'sites</title><link rel="stylesheet" href="/assets/site.css?v={self.asset_version}"></head><body '
                'class="dev-index"><main class="wrap narrow"><h1>Lokale Event-sites</h1><p>Udviklingsvisning – kun '
                f'tilgængelig på localhost. Alle sites køres af den samme motor.</p><ul class="dev-sites">{rows}</ul>'
                "</main></body></html>")
        return Page(body=body, cacheable=False)

    # -- the contact form and addresses of an imported website -----------------------------------------------------
    def _contact_post(self, conn, site, environ: dict, preview: bool) -> Page:
        """A visitor's message from the contact form: stored locally, then back to the contact page (post/redirect/
        get). Only for sites with the form switched on and a complete contact page."""
        from .. import contact
        ctx = context_for_site(conn, site)
        if not (self.editorial(ctx) and ctx.features.get("contact_form") and self._info_document(ctx, CONTACT_PATH)):
            return self._error(405, "Metoden er ikke tilladt.")
        origin = environ.get("HTTP_ORIGIN", "")
        if origin and origin != "null":
            host = origin.split("://", 1)[-1].split("/", 1)[0].lower()
            if host != environ.get("HTTP_HOST", "").lower():
                return self._error(400, "Ugyldig afsender.")
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if not 0 < length <= MAX_FORM_BYTES or not environ.get("CONTENT_TYPE", "").startswith(
                "application/x-www-form-urlencoded"):
            return Page(303, "", headers=[("Location", f"{CONTACT_PATH}?status=fejl#kontaktformular")],
                        cacheable=False)
        raw = environ["wsgi.input"].read(length).decode("utf-8", "replace")
        form = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items() if v}
        address = (environ.get("HTTP_CF_CONNECTING_IP") or environ.get("REMOTE_ADDR") or "")[:64]
        try:
            contact.receive(conn, site.site_id, form, address=address, now=self.clock())
            status = "sendt"
        except contact.ContactError as exc:
            status = "for-mange" if "flere" in str(exc) else "fejl"
        return Page(303, "", headers=[("Location", f"{CONTACT_PATH}?status={status}#kontaktformular")],
                    cacheable=False)

    def _old_address(self, conn, site, path: str, now: datetime) -> str | None:
        """A permanent redirect for an address of the website this site replaced (imported pages)."""
        if not (path.endswith(".html") and (path in eventcph_import.STATIC_REDIRECTS or path.startswith("/artikler/"))):
            return None
        if conn.execute("SELECT 1 FROM import_links WHERE site_id = ? LIMIT 1", (site.site_id,)).fetchone() is None:
            return None
        target = eventcph_import.old_path_target(conn, site.site_id, path)
        if target and target.startswith("/articles/"):
            art = data.article(conn, _site_dict(site), target.rsplit("/", 1)[1], local_date(now))
            target = art["url"] if art else "/articles"
        return target

    # -- responses -------------------------------------------------------------------------------------------------
    def _error(self, status: int, message: str) -> Page:
        body = ('<!doctype html><html lang="da"><head><meta charset="utf-8"><meta name="robots" content="noindex">'
                '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Ikke tilgængelig</title>'
                f'</head><body><main><h1>Ikke tilgængelig</h1><p>{c.e(message)}</p></main></body></html>')
        return Page(status, body, cacheable=False)

    def _send(self, start_response: Callable, page: Page, method: str, accept_gzip: bool, environ: dict,
              extra: list | None = None):
        body = page.body.encode("utf-8") if isinstance(page.body, str) else page.body
        headers = [("Content-Type", page.content_type), ("Content-Security-Policy", page.csp or CSP),
                   ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
                   ("Referrer-Policy", "strict-origin-when-cross-origin"),
                   ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), interest-cohort=()"),
                   ("Cross-Origin-Opener-Policy", "same-origin-allow-popups" if page.csp else "same-origin"),
                   *page.headers, *(extra or [])]
        if self.settings.cookie_secure:
            headers.append(("Strict-Transport-Security", "max-age=31536000"))
        if not self._indexable(False) and not page.robots_open:
            headers.append(("X-Robots-Tag", "noindex, nofollow"))
        if page.status == 200 and page.cacheable:
            etag = '"' + hashlib.sha256(body).hexdigest()[:20] + '"'
            headers += [("ETag", etag), ("Cache-Control", page.cache_control or f"public, max-age={page.max_age}"),
                        ("Vary", "Accept-Encoding")]
            if environ.get("HTTP_IF_NONE_MATCH") == etag:
                start_response("304 Not Modified", [h for h in headers if h[0] != "Content-Type"])
                return [b""]
        else:
            headers.append(("Cache-Control", "no-store"))
        if accept_gzip and len(body) > 1024 and page.content_type.split(";")[0] in (
                "text/html", "text/css", "application/xml", "text/plain", "image/svg+xml"):
            body = gzip.compress(body, compresslevel=6)
            headers.append(("Content-Encoding", "gzip"))
        headers.append(("Content-Length", str(len(body))))
        reason = {200: "OK", 301: "Moved Permanently", 303: "See Other", 400: "Bad Request", 404: "Not Found",
                  405: "Method Not Allowed", 500: "Internal Server Error"}.get(page.status, "OK")
        start_response(f"{page.status} {reason}", headers)
        return [b"" if method == "HEAD" else body]


def _cookie(environ: dict, name: str) -> str | None:
    for part in environ.get("HTTP_COOKIE", "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value[:200]
    return None


def _site_dict(site) -> dict:
    return {"site_id": site.site_id, "domain": site.domain, "active": site.active, "radius_km": site.radius_km}
