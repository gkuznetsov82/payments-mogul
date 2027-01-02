# Flows Navigation Handoff

**Status:** Ready 2027-01-01. Not delivered.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0011 and chapters `12`, `52`, `60`, `61`, `62` and `70`.

## Problem

The delivered Flows view focuses only by clicking a node already on screen, draws a fixed column layout, and cannot be zoomed, panned or rearranged. The layer names Money and Settlement do not say what moved. Other screens do not open Flows. The first slice left out motion along a committed-tick edge. World Builder already pans, zooms, fits and drags.

## Scope

- A `Focus` control that can choose any vendor, product, Pop or `MAL` in the snapshot.
- A canvas with pan, wheel zoom, Zoom in, Zoom out, Fit, a minimap, and node drag.
- `Node gap`, `Layer gap` and `Reset layout`, and a layered layout that does not overlap node boxes.
- Layer names Transfers and Payments, with a legend.
- A `Motion` toggle that moves a mark along each Transfers and Payments edge of a newly committed tick.
- `Open in Flows` from World, Accounts, Books, Pipeline and detail panes.
- Frontend tests and release notes.

Work is committed on branch `web-client`. Specs stay on `main`. `main` already contains handoffs `94`, `95` and `96`. Start by bringing `web-client` up to `origin/main`. Do not start from the stale `web-client` tip that predates that merge.

Read first:

- `72-adr/0011-neighborhood-flow-diagram.md` decisions 11–16
- `60-screen-specs.md` §Flows navigation, layout and layer names
- `60-screen-specs.md` §Neighborhood flows
- `12-ui-ux-spec.md` §Web client
- `62-design-tokens.md` §Web client tokens
- `70-test-strategy.md` §Web client

## Must not change

- Simulation rules, configs, validation codes, API shapes, and the snapshot field `bound_products`.
- The TUI.
- Hop range, structural edges, stock sources, flow sums, and the clicks that open Books, Accounts and Pipeline.
- Time-series charts, a causal-loop diagram, and fee-by-fee edges.
- No vendor, product or Pop id written into the client.
- No money movement. The mark shows a transfer or a payment the engine already emitted.

## Money

This handoff adds no money movement. Every figure is a stock or a flow handoff `95` already reads. The traveling mark displays a committed-tick amount. It does not change a balance.

## Acceptance criteria

1. `Focus` lists every vendor, product, Pop and `MAL` in the default-world snapshot. Choosing a node that is not on screen sets the focus and draws that neighborhood.
2. Typing part of a label or an id filters the list. Choosing the filtered entry sets the focus.
3. Dragging the background pans. The wheel and `Zoom in` / `Zoom out` change the zoom, and the zoom stays between `0.1` and `2.5`. `Fit` shows every drawn node.
4. Dragging a node moves it. A later tick leaves it where it was dropped. `Reset layout` puts it back under the layout.
5. `Node gap` and `Layer gap` accept `16` through `320`. Changing either redraws. At hop `2` on the default world, no two node boxes overlap.
6. The toggles read Transfers, Payments, Population and Messages. The legend states what each layer draws, and that a paid invoice and the transfers that paid it are shown separately.
7. With Motion on, a newly committed tick moves a mark along each Transfers edge and each Payments edge. The stock figures are the snapshot values as soon as the tick commits. With Motion off, the edges draw and no mark travels.
8. `Open in Flows` on a selected World product, a selected Pop, a Balances row, a Ledgers row, a Pipeline intent, and a product id in a detail pane opens Flows with that node as the focus.
9. The TUI is unchanged. Simulation outcomes are unchanged. The existing Flows tests of hop count, layers and missing history still pass, with Money read as Transfers and Settlement read as Payments.

## Delivery

Record the test commands and their results in `docs/RELEASE-NOTES.md`. Commit on `web-client` and push `origin/web-client`. Do not merge to `main`.
