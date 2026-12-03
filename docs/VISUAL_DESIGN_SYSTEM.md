# Visual design system (Phase 8.2)

All sites share one stylesheet (`public/static/site.css`, no colour literals) and one component library
(`public/components.py`). A brand profile supplies tokens (`theme.css`) and a few layout choices; it never supplies
CSS or HTML.

## Audit (start of Phase 8.2) and response

| Finding (8.1) | Change |
|---|---|
| Every section was the same card grid → flat, repetitive pages | Section vocabulary: mosaic (featured + 4), horizontal rail, category tiles with images, editorial block, compact list, ink (dark) section. |
| One card type | Card variants: standard (design versions 1.0/1.1 kept), featured (image overlay), compact (date block), editorial (tall image + teaser). |
| Hero was text on a gradient | Brand hero layouts: image (full-bleed approved image with brand-tinted overlay), split (image beside copy), minimal (tinted, no image); featured event link and stats. |
| Detail page was a two-column card | Full-width detail hero (image or brand art), when-line, sticky *Praktisk* panel, related rail, articles about the event, gallery. |
| Articles were plain text | Cover image (21:9), interleaved figures/gallery, pull quotes (`{"quote": …}` sections), fact box from linked events, sources, related events, editorial recommendations. |
| Missing images looked empty | Designed fallback in brand colours (date, category, shapes); never blocks publishing. |
| Mobile | Breakpoints 1000/900/640/520; hero stacks, rails scroll-snap without page overflow, 48 px touch targets, mobile search in the navigation panel. |

## Brand profile controls

| Key | Values | Effect |
|---|---|---|
| `colors.*` | hex, WCAG AA checked | tokens `--eu-*` |
| `typography.body/heading/scale` | humanist, geometric, serif, … | font stacks, type scale |
| `logo_text`, `logo_url` | text / https | generated SVG or logo |
| `image_style` | natural, monochrome, duotone | image filters |
| `variant` | default, editorial, compact | density, heading style |
| `layout.hero` | image, split, minimal | hero composition |
| `layout.cards` | rounded, sharp, outline | body class `cards-*` |
| `layout.background` | plain, tinted, pattern | body class `bg-*` |

Editable in Control Center → Site configuration (brand draft → activate).

## Images in components

`picture()` emits WebP and JPEG `srcset` (480/960/1920 w) with `sizes`, explicit `width`/`height`, `loading="lazy"`
(hero `eager` + `fetchpriority="high"`), `decoding="async"`, alt text from the media record, credit overlay, and
`referrerpolicy="no-referrer"` for external references.
