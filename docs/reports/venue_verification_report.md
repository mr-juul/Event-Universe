# Venue verification report

Date: 2026-11-13. Database: `var/event_universe.sqlite3` (local operational DB).
Command:

```powershell
python -m event_universe venue geocode --provider dar --replace-approximate --report var\reports\venue_geocode_dar.json
```

Provider: official Danish address register (DAR), via Klimadatastyrelsen's Adressevælger
(CC BY 4.0, free). Raw output: `var/reports/venue_geocode_dar.json`.

## Summary

| Outcome | Venues |
|---|---|
| Geocoded from the official address register (`geocoder:dar`, confidence 0.95, exact house-number match) | 22 |
| Not resolvable by DAR (no street address in the seed) | 8 |
| Not found by DAR although an address exists (Tivoli, "Vesterbrogade 3, 1630") | 1 |
| Ambiguous | 0 |
| Errors | 0 |
| **Verified by a person** | **0 (all 31 remain `unverified`)** |

As required, **no venue is marked verified**. DAR geocoding replaces an *approximate* seed position
with the *official address access point*. That is a large improvement, but it is not a human check:
for large venues the access point is the registered entrance and may differ from the stage or pitch.

## Venues geocoded from DAR (unverified, confidence 0.95)

"Moved" is the distance between the old approximate seed position and the official address point.

| Venue | Official address (DAR) | Moved | Note |
|---|---|---|---|
| VEGA | Enghavevej 40, 1674 København V | 22 m | |
| Stengade | Stengade 18, 2200 København N | 32 m | |
| Royal Arena | Hannemanns Allé 18, 2300 København S | 36 m | |
| Københavns Museum | Stormgade 18, 1555 København V | 38 m | |
| Hotel Cecil | Niels Hemmingsens Gade 10, 1153 København K | 47 m | |
| Loppen | Sydområdet 4B, 1440 København K | 49 m | |
| HUSET | Rådhusstræde 13, 1466 København K | 88 m | |
| Folketeatret | Nørregade 39, 1165 København K | 89 m | |
| DR Koncerthuset | Ørestads Boulevard 13, 2300 København S | 112 m | |
| Rust | Guldbergsgade 8, 2200 København N | 116 m | |
| Pumpehuset | Studiestræde 52, 1554 København V | 125 m | |
| Parken Stadion | Per Henrik Lings Allé 2, 2100 København Ø | 126 m | stadium: entrance point |
| KAI | Papirøen 47, 1436 København K | 134 m | |
| ALICE | Nørre Allé 7, 2200 København N | 151 m | |
| Opstandelseskirken | Gymnasievej 2, 2620 Albertslund | 271 m | |
| K.B. Hallen | Peter Bangs Vej 147, 2000 Frederiksberg | 273 m | |
| Kvarterhuset | Jemtelandsgade 3, 2300 København S | 273 m | |
| Kulturhuset Indre By | Charlotte Ammundsens Plads 3, 1359 København K | 295 m | |
| Lyngby Stadion | Lundtoftevej 53A, 2800 Kongens Lyngby | 311 m | **check first** (>300 m) |
| Krudttønden | Serridslevvej 2, 2100 København Ø | 442 m | **check first** |
| Amager Bio | Øresundsvej 6, 2300 København S | 497 m | **check first** |
| BaneGaarden | Otto Busses Vej 45, 2450 København SV | 963 m | **check first**: large site, the seed may have pointed elsewhere on the site |

The large moves show that the Phase 2 seed positions were rough, as stated at the time. All moves are
under 1 km, which is small compared with the 40 km eventcph.dk radius.

## Venues left unresolved (keep `seed_approximate`, confidence 0.5)

| Venue | Reason | Suggested action |
|---|---|---|
| Tivoli | DAR returned no house number for Vesterbrogade 3 / 1630 | Check the official address (the postcode may differ), then use `venue set-coordinates --verified` |
| Brøndby Stadion | no street address in the seed | add the checked street address, then re-geocode |
| Gentoftehallen | no street address | add address, then re-geocode |
| Right to Dream Park | no street address | add address, then re-geocode |
| Nytorv og Gammeltorv | a square, not an address | manual coordinates |
| Cepheus Park Randers, Hybel Arena Horsens, Sydbank Park, Nature Energy Park | outside Copenhagen, no address | low priority (outside eventcph.dk's radius) |

Affected events are listed in the data quality report under *low_confidence_locations* (16 events).

## How a venue becomes verified

1. A person compares the stored point with the venue's own website or map.
2. They run `python -m event_universe venue verify <venue_id> --reason "<how it was checked>"`,
   or `venue set-coordinates ... --verified` if the point needs correcting.
3. History, actor and reason are kept in `venue_coordinate_history`.

## Attribution

Address data © Klimadatastyrelsen, Danmarks Adresseregister (DAR), CC BY 4.0. Stored in `geocode_cache.attribution`.
