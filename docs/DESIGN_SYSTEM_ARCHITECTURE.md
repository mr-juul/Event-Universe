# Design system architecture

## Two layers

| Layer | Where | Versioned by | Changes reach |
|---|---|---|---|
| Shared components (header, navigation, footer, event card, event detail, article card, search form and results, filters, buttons, forms, responsive grid, typography rules) | `design_system.py` (`COMPONENTS`, `DESIGN_VERSIONS`, `component_css`, render functions) | Design version in code (`1.0` stable, `1.1` preview, `2.0` development) | Every site on that design version |
| Brand profile (name, logo text/URL, 7 colours, body/heading font, type scale, image style, layout variant, design-token overrides `tokens`) | `config_revisions` kind `brand` | Revision per scope (global/group/site) | Only the scope it was made for |

Design D1 adds the editorial token layer for design 2.0 (`design_tokens.py`: 98 tokens, 13 overridable through the
brand's `tokens`, derived accessible colours; D2.1 adds 6 shared tokens for mega type, bars, stamps and stage
heroes, 104 in total) and the editorial components and style guide. Each design version
names its token set: `legacy` (1.x, `tokens_css` below, unchanged) or `editorial` (2.0). `theme_tokens_css(brand,
version)` serves `/assets/theme.css` accordingly. Full description: `EDITORIAL_DESIGN_SYSTEM.md`.

Components reference only CSS custom properties (`--eu-primary`, `--eu-bg`, `--eu-font-body`, …). They contain no
colour, font or site name — a test asserts the component CSS contains no colour value. `theme_css(brand, version,
scope)` writes the brand's token values scoped to `.eu-site[data-site="<id>"]`, then the shared component CSS.

## Rules

- Fonts are system font stacks only (`system`, `humanist`, `geometric`, `serif`, `mono`, and since D1
  `editorial-serif`, `neo-grotesk`): no web-font service.
- Brand validation: hex colours, known fields, logo URL must be a site path or https, scale 0.85–1.25, and WCAG AA
  contrast (text on background and surface ≥ 4.5:1; button text on primary ≥ 4.5:1, white or text colour chosen
  automatically). Muted text below 4.5:1 is a warning.
- A merged brand is validated for every affected site before activation: a global brand change that would make any
  site unreadable is refused for all sites. Since D1 this includes the editorial palette the brand's `tokens` would
  produce (`design 2.0 tokens: …` errors).
- Design version statuses: `stable`, `preview` (selectable per site/group), `development` (style guide only, cannot
  be selected; 2.0 during D1), `retired`.

## Rolling out a shared design change

1. Implement the component change as a new design version in `DESIGN_VERSIONS` with status `preview`
   (example: `1.1` changes the event card). Existing sites stay on `1.0`.
2. Preview: Sites → site → *Brand preview* → tab *Design 1.1*.
3. Staged rollout: configure one site or a group to `1.1` (design revision), check it.
4. Activate a global design revision `1.1`; the impact preview lists every site that changes. Sites with an explicit
   override keep theirs.
5. Rollback: restore the previous global design revision.
6. Mark old versions `retired` in code when no site uses them.

A brand change for EventCPH (scope `site:<EventCPH>`) changes EventCPH only; EventAarhus keeps its colours (tested).

## EventCPH brand

Migrated (migration 0010) from the production EventCPH stylesheet, read-only: primary `#234fdb`, secondary
`#d9ff67`, background `#f4f6f3`, surface `#e7ece9`, text `#152b36`, muted `#4e6067`, border `#bbc7c8`, system font.
