# ADR 0011: Neighborhood Flow Diagram

- **Status:** Accepted
- **Date:** 2026-12-29
- **Builds on:** ADR-0008 (money storage), ADR-0009 (web client as primary UI)
- **Acceptance:** The owner asked on 2026-12-29 for a visualization of flows, then ruled the same day that the first diagram is a neighborhood view and that the number of hops is adjustable while the view is open.

## Context

The operator can read stocks and movements as lists. The lists do not show which parties sit around a vendor, or which stocks and flows of the committed tick connect them. Charts of time series stay a later surface. The first picture has to stay readable as the world grows, so it cannot draw every party at once.

The snapshot already carries parties, links, custodian bindings, container balances and Pop funds. It does not carry the product ids a product binds for routing and custody. Those bindings are what make a scheme, a processor, a funding rail or a correspondent a neighbor before any tick has run.

## Decision

### Owner decisions (2026-12-29)

1. **The first flow visualization is a neighborhood diagram.** The operator focuses one party or product and sees the stocks and the committed tick's flows around it.
2. **The hop count is adjustable while the view is open.** Changing it redraws the neighborhood. It does not reload the world and it does not pause the run.

### Architect-derived decisions

3. **The view is a web section named Flows.** Key `8` opens it. The TUI does not gain this section.
4. **A hop is one structural edge** on the graph defined in `60-screen-specs.md` §Neighborhood flows. Hop `0` is the focus set. The default hop count is `1`. The control accepts integers from `0` through `8`.
5. **When the focus is a vendor, hop `0` includes that vendor and every product it owns.** A default of one hop then shows the parties and products those products touch.
6. **Each product snapshot entry carries `bound_products`:** the role and product id of every pipeline role binding that names a product. The client builds the structural graph from the snapshot. It does not read YAML and it does not wait for traffic.
7. **Stocks come from the latest snapshot. Flows come from the committed tick's held events.** The diagram does not interpolate a state between ticks. Pause holds the frame. Next Day advances one frame.
8. **Money and Settlement are on by default. Population and Messages are toggles, off by default.**
9. **This decision adds no money movement.** The diagram displays stocks and transfers the engine already emits.
10. **No vendor, product or Pop id is written into the client.**

### Owner issues and architect decisions (2027-01-01)

The owner found the delivered view hard to use: no free choice of focus, no zoom or pan, no manual placement, a layout that does not stay readable as hops grow, layer names that do not say what moved, no path into Flows from the other screens, and no motion of a committed tick. World Builder already pans, zooms, fits and drags.

11. **The focus is chosen from the whole snapshot.** A `Focus` control lists every vendor, product, Pop and `MAL`. Clicking a shown node still refocuses.
12. **The diagram uses the World Builder canvas gestures.** Pan, zoom, Fit, a minimap and node drag. The web client may use the canvas and layout libraries World Builder already uses.
13. **Spacing is adjustable, and the layout is layered.** `Node gap` and `Layer gap` redraw the view. A dragged node stays where it was dropped until `Reset layout` or until it leaves the shown set.
14. **The layers are named Transfers, Payments, Population and Messages.** Transfers are container balances that moved. Payments are invoices paid. The words Money and Settlement leave the Flows controls. The events those layers read do not change.
15. **Motion shows where a committed tick moved value.** A mark travels along each Transfers edge and each Payments edge. It does not invent a balance between ticks.
16. **Other screens open Flows on a named node.** The action is `Open in Flows`.

Normative wording lives in `12-ui-ux-spec.md`, `52-realtime-ui-protocol.md`, `60-screen-specs.md`, `61-charts-and-metrics.md`, `62-design-tokens.md` and `70-test-strategy.md`. The handoffs are `95-neighborhood-flows-handoff.md` and `103-flows-navigation-handoff.md`.

## Consequences

- The web client gains a section the TUI does not have.
- The product snapshot gains one observability field. Simulation outcomes do not change.
- Time-series charts, a full causal-loop diagram and fee-by-fee edges stay deferred. Motion along a committed-tick edge is decision 15. It is not an intra-tick balance.
- Handoff `95` landed on `web-client` and was merged to `main` on 2026-12-30. Handoff `103` lands on `web-client` after that branch has absorbed `main`.

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Numbered-spec update and handoff `95` | Architect | Closed 2026-12-29: chapters updated; handoff ready |
| 2 | Deliver handoff `95` on `web-client` | Claude | Delivered 2026-12-30 (`65819ce`, `4a1f1a9`, `b5b6473`). Merged to `main` 2026-12-30. Review accepted. |
| 3 | Numbered-spec update and handoff `103` | Architect | Closed 2027-01-01: chapters updated; handoff ready |
| 4 | Deliver handoff `103` on `web-client` | Claude | Ready. Not delivered. |
