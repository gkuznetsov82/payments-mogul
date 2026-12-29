# Web Client Filters and World Layout Handoff

**Status:** Ready for implementation. Owner request 2026-12-28: movement filters, closed obligations, Pipeline / Messages / Logs filters, and a merged World / Agents pane.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0009 and chapters `12`, `51`, `52`, `60` and `70`.

## Problem

The web client reached TUI parity. Books / Movements and Accounts / Movements are unfiltered logs. Obligations shows only open rows. Pipeline is hard to scan. Messages and Logs have only the parity filters. World / Agents and World / Controls are separate because the TUI is narrow; the web page has room to keep gates beside the selected product.

## Scope

- Client-side filters on Books / Movements, Accounts / Movements, Pipeline, Obligations, Messages and Logs.
- A Closed / Open / All switch on Obligations. Closed rows come from retained history.
- Web World sub-tabs become Summary, Agents, Pops. Gates live on the selected product of Agents.
- Frontend tests and release notes.

Work is committed on branch `web-client`. Specs stay on `main`.

Read first:

- `60-screen-specs.md` §Web client filters and World layout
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
2. Accounts / Movements filters by product, container, counterparty, holder, status, tick range and text.
3. Pipeline filters by product, counterparty, kind, root kind, message kind, category, status, root intent, tick range and text.
4. Obligations keeps agent, role-side and queue. It adds Open / Closed / All, category, hold, due, tick range and text. Open rows come from `obligations[]`. Closed rows come from retained `invoice_transaction_event` and `settlement_resolution_event` history, reconstructed as `60` states. A closed row has no payment action. A failed closed-obligation read leaves open rows visible and says so. A Messages drill-through can select a closed retained obligation.
5. Messages keeps severity, agent and unread, and adds message type, tick range, correlation and text.
6. Logs filters by event name, tick range and text. A client notice matches event `client notice`.
7. A filter hides rows and does not change ledger or container totals. Options come from held rows and the snapshot. A hidden selection follows the selected-row rule.
8. Web World has Summary, Agents and Pops. Agents shows the selected vendor or `MAL` and, for a selected product, the gate panel and the counterparty selector. No product is selected when Agents opens. Gate buttons stay disabled until a product is selected, and while no stream is live. `MAL` has no gates and is not a counterparty.
9. The TUI is unchanged. No new API route or response field is added.
10. Frontend tests cover criteria 1–8. Release notes record the handoff. The Agency Boundary Audit still passes.

## Out of scope

- Charts, compare-by-tick, hierarchical expand/collapse, intent-trace, roll-ups, mismatch highlighting, View B phase-order sort, and a date-range filter distinct from the tick range.
- Slimming the TUI.
- A server-side closed-obligation list.
- Showing closed obligations older than history retention.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement `docs/spec/94-web-client-filters-handoff.md` on branch `web-client`. Start from current `main`. Read the specs on `origin/main`, including `60-screen-specs.md` §Web client filters and World layout.

Add the filters, the closed-obligation view, and the merged World / Agents pane. Keep totals from the snapshot. Read closed obligations from retained history. Do not change the TUI, the API, or simulation rules.

Commit on `web-client` and push `origin/web-client`. Do not merge to `main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
