# Web Gate Actions and Container Kinds Handoff

**Status:** Delivered on `web-client` 2026-12-30 (`d9589ad`, `4387b28`). Not merged to `main`. Architect review the same day accepted the delivery. The silent points are ruled in `60-screen-specs.md` §Gate actions and container kinds.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0009 and chapter `60`.

## Problem

On World / Agents, Open / Close Transacting and Disable / Enable Tx sit as similar buttons. The operator cannot see which action closes the product to everyone and which action closes it to one counterparty.

On Accounts / Balances, a container row shows a path and raw fields. The operator cannot see which row is cash in hand, which row is a claim, or who holds that claim. The row opens Movements, and the holder and the custodian are not links to their own detail.

## Scope

- Two named gate groups on the web Agents panel, with the labels in `60` §Gate actions and container kinds.
- A kind line on every web Balances row, and links from holder, custodian, cash in hand, bank claim and instrument balance to the matching World or Balances view.
- The same kind words on Flows stocks, and the Pop cash and bank-claim stocks open those Balances rows.
- Frontend tests and release notes.

Work is committed on branch `web-client`. Specs stay on `main`. Start from `origin/web-client`, merge `origin/main`, and keep handoffs `94` and `95`.

Read first:

- `60-screen-specs.md` §Gate actions and container kinds
- `60-screen-specs.md` §World / Agents on the web client, §In-app links
- `52-realtime-ui-protocol.md` §Money storage

## Must not change

- Simulation rules, configs, validation codes, API shapes, and the command names.
- The TUI.
- Handoff `94` filters and the handoff `95` diagram, except the Flows stock labels and the two Pop stock clicks named in `60`.
- CORS. No vendor, product or Pop id written into the client.

## Money

This handoff adds no money movement. It labels stocks the snapshot already carries.

| What the row shows | Where it comes from |
|---|---|
| Cash in hand | Container whose `product_id` is a Pop, balance `current_balance`. Pop `cash_in_hand` is the same stock. |
| Claim | Container with `holder_id` and `claim_ref`, balance `current_balance`. Pop `bank_claim` is the Pop's claim total. |
| Backing cash | The same product's container with no holder and `is_sink` not true. |

Opening amounts, payment sources and runtime resolution stay the ADR-0008 contract. This handoff does not move those stocks.

## Acceptance criteria

1. The Agents gate panel has a group headed for every counterparty and a group headed for one counterparty. Each button names that scope.
2. Open / Close Transacting and Disable Tx / Enable Tx are not shown as sibling buttons with those old labels.
3. The button that matches the current product flag, or the current counterparty state, is disabled. The other button of that pair stays available when a stream is live.
4. Disable and Enable stay disabled until a counterparty is selected. The selected counterparty is named on the buttons.
5. Each Balances row states one kind from the table in `60`. A claim row names the holder, the claim ref and the custodian product.
6. Holder, custodian product and custodian vendor on a Balances row are links to the World views `60` names. Backing cash opens the cash row of that custodian product.
7. On Pops, cash in hand, bank claim and instrument balance open the Balances rows `60` names.
8. A link inside a Balances row does not open Movements. The rest of the row still opens Movements.
9. Flows stock labels use the same kind words. Pop cash in hand and bank claim open the Balances rows `60` names.
10. The client contains no vendor, product or Pop id. The TUI is unchanged.
11. Frontend tests cover the two gate groups, the disabled current action, each container kind on the default world, and the new links.
12. Release notes record the test commands and results.

## Out of scope

A TUI relabel. New commands. New snapshot fields. Merging `web-client` to `main`.
