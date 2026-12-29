# Web Client Filters and World Layout Handoff

**Status:** Delivered on `web-client` 2026-12-29 (`e88236f`, `b91f2de`). Not merged to `main`. Architect review the same day accepted the delivery. The silent points are ruled in `60-screen-specs.md` §Web client filters and World layout and §In-app links.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0009 and chapters `12`, `51`, `52`, `60` and `70`.

## Problem

The web client reached TUI parity. Books / Movements and Accounts / Movements are unfiltered logs. Ledger and account lines do not open those movements. Obligations shows only open rows. Pipeline is hard to scan. Messages and Logs have only the parity filters. World / Agents and World / Controls are separate because the TUI is narrow; the web page has room to keep gates beside the selected product. Party and product ids on World are not links.

## Scope

- Client-side filters on Books / Movements, Accounts / Movements, Pipeline, Obligations, Messages and Logs.
- A Closed / Open / All switch on Obligations. Closed rows come from retained history.
- Web World sub-tabs become Summary, Agents, Pops. Gates live on the selected product of Agents.
- In-app links: Books and Accounts lines open prefiltered Movements; World party and product ids open the matching World view; a selected product jumps to Pipeline, Books and Accounts; detail-pane ids are links.
- Frontend tests and release notes.

Work is committed on branch `web-client`. Specs stay on `main`.

Read first:

- `60-screen-specs.md` §Web client filters and World layout, §In-app links
- `60-screen-specs.md` §Web client, §Selected-row detail, §TUI history window
- `51-api-contract.md` §Event history query
- `52-realtime-ui-protocol.md` §Event history, §Snapshot additions
- `12-ui-ux-spec.md` §Web client
- `70-test-strategy.md` §Web client

## Must not change

- Simulation rules, configs, validation codes, and API request or response shapes.
- The TUI, including its four World sub-tabs and its unfiltered movement lists.
- Snapshot totals, the history window, Older / Live, and the rule that current open obligations come from `obligations[]`.
- Charts, compare-by-tick, expand/collapse, intent-trace, roll-ups, mismatch highlighting.
- CORS. No vendor, product or Pop id written into the client.

## Acceptance criteria

1. Books / Movements filters by product, ledger, counterparty, category, status, tick range and text, as `60` states. Clear filters restores the full held list.
2. Accounts / Movements filters by product, container, counterparty, holder, claim, status, tick range and text.
3. Pipeline filters by product, counterparty, kind, root kind, message kind, category, status, root intent, tick range and text.
4. Obligations keeps agent, role-side and queue. It adds Open / Closed / All, category, hold, due, tick range and text. Open rows come from `obligations[]`. Closed rows come from retained `invoice_transaction_event` and `settlement_resolution_event` history, reconstructed as `60` states. A closed row has no payment action. A failed closed-obligation read leaves open rows visible and says so. A Messages drill-through can select a closed retained obligation.
5. Messages keeps severity, agent and unread, and adds message type, tick range, correlation and text.
6. Logs filters by event name, tick range and text. A client notice matches event `client notice`.
7. A filter hides rows and does not change ledger or container totals. Options come from held rows and the snapshot. A hidden selection follows the selected-row rule.
8. Web World has Summary, Agents and Pops. Agents shows the selected vendor or `MAL` and, for a selected product, the gate panel and the counterparty selector. No product is selected when Agents opens. Gate buttons stay disabled until a product is selected, and while no stream is live. `MAL` has no gates and is not a counterparty.
9. A Books / Ledgers product heading or ledger row opens Books / Movements with the filters `60` names. An Accounts / Balances product heading or container row opens Accounts / Movements with the filters `60` names. Other filters of the destination view are `All`.
10. World party and product ids are links to the matching World view. A selected product jumps to Pipeline, Books / Ledgers and Accounts / Balances for that product. Detail-pane party, product and invoice ids are links. An unknown id stays on the current view and says so.
11. The TUI is unchanged. No new API route or response field is added.
12. Frontend tests cover criteria 1–10. Release notes record the handoff. The Agency Boundary Audit still passes.

## Out of scope

- Charts, compare-by-tick, hierarchical expand/collapse, intent-trace, roll-ups, mismatch highlighting, View B phase-order sort, and a date-range filter distinct from the tick range.
- Slimming the TUI.
- A server-side closed-obligation list.
- Showing closed obligations older than history retention.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Review (2026-12-29)

The delivery on `web-client` meets criteria 1–12. Recorded results: frontend 1221 passed; Python without `tests/test_tui.py` 750 passed; browser audit found no filter or link mismatch. No follow-up implementation is required.

`web-client` was cut from `af38ba1`. `main` has since taken `50e5821`, a spec-only money-storage ruling. Absorb `origin/main` into `web-client` before any merge. Merge remains the owner's call.

## Prompt for Claude

Handoff `94` is delivered on `web-client` and accepted. Do not implement further unless the owner asks. Do not merge to `main`. If asked to prepare a merge, first merge `origin/main` into `web-client`, resolve any conflict, and leave the merge of `web-client` into `main` to the owner.
