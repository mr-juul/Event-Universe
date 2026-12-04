"""Ads on public pages (AdSense), only where Site Management allows them.

``advertising.runtime`` decides (approved partner, documented Google-certified consent solution, the site is live).
Everything here is rendering: the loader in <head>, the labelled slots and the Content Security Policy that lets the
partner's scripts and frames load on those pages only. Sites without ads keep the strict policy."""
from __future__ import annotations

from html import escape

from ..site_management import advertising
from . import editorial as ed

ADSENSE_LOADER = "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js"
# AdSense and Google's consent message load further scripts, frames and images from several Google hosts that
# change over time; the policy therefore allows https sources for those types on ad pages (never plain http).
AD_CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https:; "
          "style-src 'self' 'unsafe-inline' https:; img-src 'self' https: data:; font-src 'self' https: data:; "
          "connect-src 'self' https:; frame-src https:; fenced-frame-src https:; form-action 'self'; "
          "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
# The pages the privacy policy names: front page, calendar, articles and the privacy and cookie pages.
SCRIPT_PREFIXES = ("/events", "/weekend", "/articles")
SCRIPT_PAGES = ("/", "/privatlivspolitik", "/cookiepolitik")


def state(ctx, *, live: bool) -> dict | None:
    """The AdSense setup of a site when ads may load, else None."""
    try:
        consent = (ctx.legal or {}).get("consent") or {}
        gate = advertising.runtime(ctx.ads or {}, consent, live=live)
    except Exception:  # malformed configuration: no ads
        return None
    if not gate["allowed"]:
        return None
    assignment = (ctx.ads.get("assignments") or {}).get("adsense") or {}
    publisher = assignment.get("publisher_id") or (ctx.ads.get("partners") or {}).get("adsense", {}).get(
        "publisher_id", "")
    if not publisher:
        return None
    return {"client": "ca-" + publisher, "identifiers": assignment.get("identifiers") or {}, "ads": ctx.ads}


def loads_on(path: str) -> bool:
    return path in SCRIPT_PAGES or path.startswith(SCRIPT_PREFIXES)


def head_html(st: dict, asset_version: str) -> str:
    return (f'<script async src="{ADSENSE_LOADER}?client={escape(st["client"])}" crossorigin="anonymous"></script>'
            f'<script src="/assets/ads.js?v={asset_version}" defer></script>')


def slot(st: dict | None, page_type: str, position: str, *, index: int = 0) -> str:
    """The first active AdSense placement for this page type and position, as a labelled slot; "" otherwise."""
    if not st:
        return ""
    for placement in advertising.plan(st["ads"], page_type):
        if placement.get("position") != position or placement.get("partner") != "adsense":
            continue
        fmt = placement.get("format", "inline")
        ident = st["identifiers"].get("slot_inline" if fmt == "inline" else "slot_display") \
            or st["identifiers"].get("slot_display") or st["identifiers"].get("slot_inline")
        if not ident:
            return ""
        attrs = ('data-ad-layout="in-article" data-ad-format="fluid"' if fmt == "inline"
                 else 'data-ad-format="auto" data-full-width-responsive="true"')
        unit = (f'<ins class="adsbygoogle" style="display:block;text-align:center" {attrs} '
                f'data-ad-client="{escape(st["client"])}" data-ad-slot="{escape(ident)}"></ins>')
        return ed.ad_slot(f"{placement['id']}-{index}", format=fmt, provider="adsense",
                          label=placement.get("label") or advertising.LABEL, inner_html=unit)
    return ""


PRIVACY_BUTTON = ('<p><button type="button" class="ed-button ed-button--outline" data-privacy-settings>'
                  "Privatlivs- og cookieindstillinger</button></p>")

ADS_JS = """(function () {
  "use strict";
  var queue = window.adsbygoogle = window.adsbygoogle || [];
  document.querySelectorAll("ins.adsbygoogle").forEach(function () {
    try { queue.push({}); } catch (e) { /* an ad that cannot load leaves its labelled space empty */ }
  });
  var fc = window.googlefc = window.googlefc || {};
  fc.callbackQueue = fc.callbackQueue || [];
  document.querySelectorAll("[data-privacy-settings]").forEach(function (button) {
    button.addEventListener("click", function () {
      fc.callbackQueue.push(function () {
        if (window.googlefc && window.googlefc.showRevocationMessage) { window.googlefc.showRevocationMessage(); }
      });
    });
  });
})();
"""
