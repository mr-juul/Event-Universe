# Geocoding implementation (Phase 2.1)

Date: 2026-11-13. Code: `src/event_universe/geocoding.py` (service, cache, decision rules) and
`src/event_universe/geocoders.py` (providers). Tests: `tests/test_geocoders.py`,
`tests/test_venues_geocoding.py`.

## Design

```mermaid
flowchart LR
    V[venue: name, address, postcode] --> S[GeocodingService]
    S -->|1. cache hit?| C[(geocode_cache)]
    S -->|2. miss| P1[dar: DanishAddressGeocoder]
    P1 -->|not ok| P2[geoapify / opencage<br/>only if approved]
    S --> D{confident and unambiguous<br/>and storable?}
    D -->|yes| R[venues: coordinates, source, confidence,<br/>address_ref, status unverified]
    D -->|close candidates| A[venue ambiguous, if it had none]
    D -->|no| K[keep venue unchanged, report it]
    R --> H[(venue_coordinate_history)]
    R --> E[events inheriting venue coordinates<br/>+ redistribution]
```

- **Provider independent.** Each provider implements `lookup(AddressQuery) -> [Candidate]` and declares
  `name`, `permanent_storage`, `cache_ttl` and `attribution`. `GeocodingService` takes one provider or an
  ordered fallback list. The first `ok` result wins; otherwise the most informative status is returned.
- **Caching.** Every lookup, including `not_found`, is cached per (normalised query, provider).
  - Providers that allow permanent storage are cached with no expiry, so a lookup is never repeated.
  - Other providers are cached until `expires_at` (Geoapify: 30 days).
  - Errors are cached for 1 hour.
- **Permanent storage.** Coordinates are copied into the venue registry only from providers with
  `permanent_storage = True`. Other results count as `not_storable`.
- **Provenance.** Each applied result records:
  - `coordinate_source = geocoder:<provider>`
  - `coordinate_confidence`
  - `address_ref = <provider>:<address id>` (the DAR house-number UUID)
  - a `venue_coordinate_history` row with actor, reason and timestamp
- **Verification.** Geocoded coordinates are always `unverified`. Only a person can mark them verified,
  with `venue verify ID --reason "..."` (`VenueRegistry.mark_verified`). This keeps the source and
  confidence and adds a history row. Verified venues are never re-geocoded.
- **Manual corrections.** `venue set-coordinates ID --lat --lon --reason [--verified]` (unchanged from
  Phase 2) always wins. Events that inherited the venue's coordinates follow and are redistributed.
- **Unresolved venues.** Venues the provider cannot resolve keep their current (approximate) coordinates,
  or stay missing. They are listed in `quality` → `unverified_venues` / `venues_without_coordinates`.
  Nothing is deleted.
- **Re-geocoding approximate seeds.** `--replace-approximate` selects unverified venues whose source is
  `seed_approximate`. Without it, only venues without coordinates are looked up.

## Providers

| Name | Class | Status | Storage | Notes |
|---|---|---|---|---|
| `dar` | `DanishAddressGeocoder` | **active (free, no approval needed)** | permanent (CC BY 4.0) | Klimadatastyrelsen *Adressevælger*: `/husnumre/soeg` then `/husnumre/{id}`. Needs street + house number + postcode, DK only. Coordinates arrive in EPSG:25832 (UTM 32N) and are converted locally (`utm_to_wgs84`, sub-metre). 1 request/s throttle (self-imposed; KDS states no rate limit). Exact match: confidence 0.95; otherwise 0.85. |
| `geoapify` | `GeoapifyGeocoder` | implemented, **disabled** | 30-day cache only | Needs `EVENT_UNIVERSE_GEOCODERS_APPROVED=geoapify` and `EVENT_UNIVERSE_GEOAPIFY_KEY`. Results are never written to venues until permanent storage is confirmed in the terms. |
| `opencage` | `OpenCageGeocoder` | implemented, **disabled** | permanent | Needs `EVENT_UNIVERSE_GEOCODERS_APPROVED=opencage` and `EVENT_UNIVERSE_OPENCAGE_KEY`. The free trial is for testing only, so production needs a paid plan (owner approval). |
| `disabled` | `DisabledGeocoder` | default for the service API | n/a | Makes no calls. |

`build_geocoders()` refuses the account-based providers unless they are approved. Unknown names fail.

## CLI

```powershell
$env:PYTHONPATH='src'
python -m event_universe venue report                         # provenance + status of every venue
python -m event_universe venue geocode --provider dar         # venues without coordinates
python -m event_universe venue geocode --provider dar --replace-approximate --report var\reports\geo.json
python -m event_universe venue verify <venue_id> --reason "checked against map and venue website"
python -m event_universe venue set-coordinates <venue_id> --lat 55.6 --lon 12.5 --verified --reason "..."
```

## Request budget

DAR uses 1 search request plus 1 detail request per hit (at most 3 hits). The full run over 31 seed
venues made 45 requests (22 × 2 for hits plus 1 search for Tivoli; venues without an address make no
request), spaced 1 s apart. Re-running costs 0 requests because of the cache.
