# Design Tokens

**Status:** Draft

## Purpose

Industrial/command-center visual system: Tailwind-oriented tokens.

## Web client tokens (ADR-0009)

**Binding:** required. Handoff **`93`** is delivered and merged. Tailwind-oriented. Sharp, industrial, no plastic.

- `web.color.bg`: `#0f1419`
- `web.color.panel`: `#1a222c`
- `web.color.border`: `#3d4a57`
- `web.color.text`: `#d7dee6`
- `web.color.muted`: `#8b98a5`
- `web.color.accent`: `#6aa8c9`
- `web.color.ok`: `#6a9a6a`
- `web.color.warning`: `#d4a017`
- `web.color.alert`: `#d45b4a`
- `web.font.family`: `JetBrains Mono`, then `ui-monospace`, then monospace
- `web.radius`: `0`
- `web.space`: `4`, `8`, `12`, `16` px
- `web.focus.ring`: high-contrast solid, same intent as `tui.focus.ring_style`. `#ffffff` is allowed.
- Flows diagram, handoff `95`: nodes use `web.color.panel` and `web.color.border`. The focus node uses `web.color.accent` for its border. A Transfers edge uses `web.color.text`. A Payments edge uses `web.color.muted`. Handoff `103` keeps those two colors. The traveling mark uses `web.color.accent`. A failed or missing flow is not drawn in `web.color.alert`. The hop control uses the same border and text as the other web controls. Radius stays `0`.

## Contents (to complete)

- Color palette (slate, charcoal, cold grays; alert accents)
- Typography (JetBrains Mono / Berkeley Mono strategy)
- Radii / borders (sharp; avoid plastic)
- Spacing, focus rings, motion (if any)

---

## TUI layout and accessibility tokens (prototype)

- `tui.viewport.baseline_cols`: `120`
- `tui.viewport.baseline_rows`: `36`
- `tui.viewport.compact_cols`: `100`
- `tui.viewport.min_supported_cols`: `80`
- `tui.viewport.min_supported_rows`: `24`
- `tui.control_pane.min_cols`: `26`
- `tui.control_pane.max_cols`: `32`
- `tui.event_log.min_rows`: `8`
- `tui.focus.ring_style`: high-contrast solid
- `tui.scroll.hint_style`: visible top/bottom overflow markers

These values define defaults for text-UI scaling behavior; implementation may tune exact numbers if equivalent accessibility/visibility guarantees from **`12-ui-ux-spec.md`** and **`60-screen-specs.md`** are preserved.
