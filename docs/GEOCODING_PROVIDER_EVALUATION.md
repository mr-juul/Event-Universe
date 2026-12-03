# Geocoding provider evaluation

Date: 2026-11-13, updated in Phase 2.1.

**Status after Phase 2.1:** the official Danish address register (`dar` provider) is implemented and has
been used once on the 31 seed venues (see `docs/GEOCODING_IMPLEMENTATION.md` and
`docs/reports/venue_verification_report.md`). It is free, so no paid provider was activated.
Geoapify and OpenCage are implemented but stay disabled until the owner approves them
(`EVENT_UNIVERSE_GEOCODERS_APPROVED`).

## Phase 2.1 update: Datafordeleren / Klimadatastyrelsen investigation

All facts below were verified live or against KDS pages on 2026-11-13.

- ✔ DAWA closed on 1 Oct 2026. Its replacement for address lookup is KDS's **Adressevælger**
  (`https://adressevaelger.dk`), backed by DAR from Datafordeleren.
- ✔ Access: free. KDS currently asks all users to send the shared token `adressevaelger123`. User
  management is expected late 2026 or early 2027, and the token will then need replacing
  (`DanishAddressGeocoder.token`).
- ✔ Rate limit: none stated in KDS's FAQ. Event Universe throttles itself to 1 request/s.
- ✔ Licence: CC BY 4.0. Permanent storage is allowed with attribution.
- ✔ House-number search `/husnumre/soeg?vejnavn=&husnummer=&postnummer=` returns DAR ids.
  `/husnumre/{id}` returns the address access point in **EPSG:25832** (UTM 32N). This is converted
  locally to WGS84. Check: Enghavevej 40 returned (722886.39, 6174825.14), which is 55.667996,
  12.544246.
- ✔ *Adressevask* (`/vask/`) returns an address id but **no coordinates**, so it is not used for geocoding.
- ✔ Limits: addresses only, Denmark only, and the postcode is required. Venue *names* ("Parken")
  and squares cannot be resolved; those need a name-capable fallback or manual entry.
- Result on real data: 22 of 31 seed venues were resolved exactly. 8 had no street address, and 1
  (Tivoli) was not found.

### Fallback decision
- **Geoapify**: ✔ the free plan is allowed in commercial production with OSM and Geoapify
  attribution. ⚠ Permanent storage is still **not confirmed** in its terms. It is implemented as a
  non-permanent provider (30-day cache) whose results are never written to venues. It can therefore
  only help a human locate a venue, and is useful only after the terms are confirmed.
- **OpenCage**: ✔ permanent storage explicitly allowed. ✔ The free trial is for testing only, so
  production needs a paid plan (from about €45/month). Recommended fallback **if** the owner wants
  automated name-based geocoding. At current volume (9 unresolved venues) manual correction is cheaper.
- **Recommendation now:** DAR plus manual verification. No paid provider.

---

## Original Phase 2 evaluation

Facts marked ✔ were checked against the provider's own pages on 2026-11-13. Facts marked ⚠ are
from memory or inference and must be checked before signing up.

## What Event Universe needs

- Geocoding is done **per venue, not per event**. Coordinates are stored on the venue and reused by
  every event there. Volume therefore grows with *new venues*, not with events.
- Expected volume: about 30–100 new venues per month per region. At 100 sites with roughly 300
  venues each, the total one-time backlog is about 30,000 lookups. Steady state is likely under
  5,000 lookups per month.
- Results must be **storable permanently** (venue registry), with provenance and attribution.
- Danish addresses dominate. Venue *names* without an address ("Parken Stadion") also occur.

## Comparison

| Provider | Cost | Free use | Commercial use | Rate limit | Permanent storage | Attribution |
|---|---|---|---|---|---|---|
| **Danish official address data** (Klimadatastyrelsen; DAR via Datafordeleren, *Adressevask* / *Adressevælger*) | Free | Yes | Yes | ⚠ not documented on the page read | ✔ Data is free under **CC BY 4.0**, so storage is allowed with attribution | ✔ CC BY 4.0 (credit Klimadatastyrelsen) |
| Public **Nominatim** (OSM Foundation) | Free | Yes | ✔ Tolerated but discouraged for commercial reliance; access can be withdrawn | ✔ max 1 req/s; recurring scripts **4 req/min**; single machine; must cache | ✔ ODbL share-alike (small extractions are likely fair use) | ✔ Required (OSM) |
| **OpenCage** | ✔ Free trial is for **testing only** (2,500/day, 1 req/s). X-Small €45/month (10k/day) | Testing only | ✔ Paid plans | ✔ 15–40 req/s on paid plans | ✔ "store data permanently", also after cancelling | ⚠ OSM-based, attribution expected |
| **Geoapify** | ✔ Free plan 3,000 credits/day; paid from €49/month | ✔ Free plan allowed **in commercial production** | ✔ | ✔ 5 req/s (free) | ⚠ Not confirmed on the pricing page; check the terms | ✔ "Powered by Geoapify" plus data-source attribution |
| **Google Geocoding** | Usage-based | Credit-based | ✔ | high | ✔ **No**: lat/lng may be cached for **at most 30 days**; only place IDs may be stored indefinitely | ✔ Strict Google Maps attribution |
| **Mapbox Geocoding v6** | Usage-based; ✔ permanent storage needs a credit card on file | Free tier ⚠ | ✔ | ✔ 1,000 req/min | ✔ Only with `permanent=true` (billed differently); default results "may not be retained" | ✔ and ✔ "only in conjunction with a Mapbox map" |
| Self-hosted Nominatim | Server cost | n/a | Yes | Own | ODbL | OSM |

### DAWA no longer exists
✔ DAWA (Danmarks Adressers Web API), which EventCPH-era code may assume, **closed on 1 October 2026**.
Address data now comes from Datafordeleren. KDS offers *Adressevask* (replaces DAWA address washing)
and *Adressevælgeren* (replaces autocomplete). A broader search service, *Bifrost*, is expected late
Q4 2026. ⚠ Access requirements (user account, API key, quotas) for the new services were not verified.

## Expected cost at scale

| Scenario | Lookups | Danish official data | Geoapify | OpenCage | Google |
|---|---|---|---|---|---|
| One-time backlog, 100 sites | ~30,000 | €0 | €0 (spread over ~10 days on free) | about 3 days of X-Small (€45) | not storable |
| Steady state | <5,000 / month | €0 | €0 | €45/month minimum on a subscription | not storable |

## Recommendation (needs owner approval before activation)

1. **Primary, Danish addresses:** Danish official address data (DAR via *Adressevask*). It is free,
   authoritative, CC BY 4.0, and permanent storage is allowed. Only addresses are covered, so use it
   once a venue has a street address. Action: verify access terms and implement a
   `DanishAddressGeocoder` provider (about 1 day).
2. **Fallback, venue names and non-Danish sites:** Geoapify free plan (commercial production
   allowed, 3,000/day) **after** confirming its storage terms. If permanent storage is not
   confirmed, use an OpenCage paid plan instead (storage explicitly allowed).
3. **Do not use** Google (30-day coordinate limit) or Mapbox temporary results for the venue
   registry. Do not run recurring jobs against public Nominatim (4 req/min, bulk discouraged, policy
   can change).
4. Continue the manual or verified path. A person confirming coordinates sets `coordinate_status = verified`.

## How the code enforces this

- `GeocodingProvider` declares `permanent_storage`, `cache_ttl` and `attribution`.
- `GeocodingService` caches every lookup in `geocode_cache`, permanently only if the provider
  allows it, otherwise until `expires_at`. Errors are cached for 1 hour so a broken provider is not
  hammered.
- Only results with confidence ≥ 0.8 and a clear lead over the runner-up (≥ 0.1) are applied.
  Close candidates mark the venue `ambiguous` (not guessed), with all candidates kept in the cache.
- `geocode_venues` **refuses to copy coordinates into the venue registry** when the provider does
  not permit permanent storage (`not_storable`).
- Every coordinate change is written to `venue_coordinate_history` with source, confidence, actor
  and reason. Events that inherited the venue's coordinates follow corrections automatically and are
  redistributed. Events whose own source supplied coordinates keep them.
