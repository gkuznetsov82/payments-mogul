# Neighborhood Flows Handoff

**Status:** Delivered on `web-client` 2026-12-30 (`65819ce`, `4a1f1a9`, `b5b6473`). Not merged to `main`. Architect review the same day accepted the delivery. The silent points are ruled in `60-screen-specs.md` §Neighborhood flows.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0011 and chapters `12`, `52`, `60`, `61`, `62` and `70`.

## Problem

The web client shows stocks and movements as lists. The operator cannot focus a vendor and see the parties around it, the stocks those parties hold, and the flows of the committed tick. The owner ruled that the first picture is a neighborhood diagram, and that the hop count can be changed while the view is open.

## Scope

- A web section **Flows**, opened with key `8`.
- A focus, a hop control from `0` through `8`, default `1`, changeable while the view is open.
- Structural edges from the snapshot, including a new product field `bound_products`.
- Stocks from the snapshot. Money, settlement, population and message layers from the committed tick, as `60` §Neighborhood flows states.
- Click a node to refocus. Click a stock or a flow to the existing Books, Accounts or Pipeline view.
- Frontend tests, one pytest for `bound_products`, and release notes.

Work is committed on branch `web-client`. Specs stay on `main`. Start from `origin/web-client`, merge `origin/main`, and keep the handoff `94` behavior already on that branch.

Read first:

- `72-adr/0011-neighborhood-flow-diagram.md`
- `60-screen-specs.md` §Neighborhood flows
- `52-realtime-ui-protocol.md` §Neighborhood flows
- `12-ui-ux-spec.md` §Web client
- `61-charts-and-metrics.md` §Neighborhood diagram
- `62-design-tokens.md` §Web client tokens
- `70-test-strategy.md` §Web client

## Must not change

- Simulation rules, configs, validation codes, and every API shape except the added snapshot field `bound_products`.
- The TUI.
- Handoff `94` filters, closed obligations, World layout and in-app links.
- Time-series charts, intra-tick animation, a causal-loop diagram, and fee-by-fee edges.
- CORS. No vendor, product or Pop id written into the client.

## Money

This handoff adds no money movement. It displays stocks and transfers the engine already emits.

| What the diagram shows | Where the figure comes from |
|---|---|
| Pop cash-in-hand and bank claim | Latest snapshot Pop `cash_in_hand` and `bank_claim` |
| Instrument balance and holds | Latest snapshot link `instrument_balance` and `held_amount` |
| Container balance | Latest snapshot `containers[].current_balance` |
| `MAL` sink | Latest snapshot `mal.container_balance` |
| A money flow | Sum of held `value_transfer_event` amounts of the committed tick whose status is not `failed`, grouped by the two ends `60` names |
| A settlement flow | Sum of held `settlement_resolution_event` amounts of the committed tick that record a payment |
| A `MAL` absorption | Sum of held `action_outcome` amounts of the committed tick with `intent_kind` `Absorb` |

Opening amounts, payment sources and runtime resolution stay the contracts of ADR-0005 and ADR-0008. The diagram does not recompute them.

## Acceptance criteria

1. Key `8` opens Flows. Keys `1`–`7` still open the parity sections. The TUI is unchanged.
2. The first focus is the first vendor in snapshot order. Hop count starts at `1`.
3. The hop control accepts `0` through `8`. Changing it redraws the neighborhood at once, keeps the focus, and works while the run is paused or running.
4. Hop `0` on a vendor shows that vendor and its products, and no other node.
5. Hop `1` on that vendor adds every node one structural edge from the hop-`0` set, including a product named in `bound_products`.
6. Raising the hop count adds the next ring. Lowering it removes nodes that the new count does not reach. A count above the graph's reach adds nothing and the view says the neighborhood is complete.
7. Clicking a visible node makes it the focus and redraws at the current hop count.
8. Money and Settlement layers are on. Population and Messages layers are off until the operator turns them on.
9. A stock figure equals the latest snapshot field named in **Money**. A money-flow figure equals the sum `60` defines for the committed tick.
10. A failed transfer is not drawn. A transfer whose committed tick is not in the held window is not drawn, and the view says those flows are not held. Stocks still show.
11. Pause leaves the diagram unchanged. Next Day replaces it with the next committed tick.
12. A stock click opens the Accounts or World view `60` names. A money-flow click opens Accounts / Movements filtered to that tick and those products.
13. The client contains no vendor, product or Pop id. `bound_products` is present on every product snapshot entry, ordered by role, and empty when the product binds no product.
14. Frontend tests cover the hop control, the hop-`0` and hop-`1` sets, refocus, the default layers, a money-flow sum, and the missing-tick message. A pytest covers `bound_products` on the default world and on a product with no product binding.
15. Release notes record the test commands and results.

## Out of scope

Time-series charts. Animation between ticks. A diagram of the whole world as the default. Fee edges. A TUI diagram. Merging `web-client` to `main`.
