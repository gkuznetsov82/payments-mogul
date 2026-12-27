# TUI Section Layout Handoff

**Status:** Delivered 2026-12-27 (`05b800c`), with handoff `82`. The owner confirmed the layout in **`60-screen-specs.md`** §Section layout and §Selected-row detail on 2026-12-27. Two readings accepted at review: on Accounts / Balances a Pop filter keeps the product's own containers visible, and World / Summary shows the last tick's income, loaded, withdrawn and absorbed figures from `tick_committed`.
**Binding level:** Process-binding handoff; behavior is governed by chapters `12` and `60`.

## Problem

World, Books and Accounts put every vendor, Pop, ledger and container in one scroll. After Stage 5 the default world already has seven vendors, two Pops and a container row per Pop, and the product and Pop rows are long. A larger world makes those sections unreadable.

Obligations shows only the selected invoice id. Messages has no detail panel, although View F requires one. Logs has no detail pane, although the layout contract requires one. Pipeline, Books and Accounts already show the selected row in full.

## Scope

Client only: `client/tui.py`, `client/widgets.py` and `tests/test_tui.py`. No engine, API or config change.

- Sub-tabs in World, Books and Accounts.
- Scope selectors built from the snapshot.
- A detail pane for the selected row in Obligations, Messages and Logs.

Read first:

- `60-screen-specs.md` §Section layout
- `60-screen-specs.md` §Selected-row detail
- `60-screen-specs.md` §Views A, C, D, E and F, and §Structured detail pane requirement
- `12-ui-ux-spec.md` — Section layout

## Must not change

- The primary sections, `F1`–`F7`, and the run-controls strip.
- Reconnect, exit and world-reset behavior, other than the reset of sub-tabs and selectors in `60` §Section layout.
- The history window, line cap and display rules of handoff `82`.
- Obligation actions, message filters, mark-read and drill-through.
- What a Pipeline, Books or Accounts detail pane shows, other than literal text.
- Any server behavior. The client sends no new request.

## Notes on the current client

Observations from reading `client/tui.py`, offered as orientation. They are not requirements.

- World is two `Static` blocks, `#vendor-info` and `#pop-info`, plus the agent controls, in one vertical scroll.
- Books and Accounts each stack a tree `Static` (`height: auto`) above the movement log. The tree grows with the world and takes the log's space.
- Accounts keys container balances by `(product_id, container_ref, pop_id)`, so a customer-funds container is one row per Pop.
- `#obligations-selected-entity` shows the entity type and id only.
- Messages has no detail widget.
- Logs has no detail widget. `_log_payloads` has an `event-log` list, and `_log_line` never appends to it.
- The detail handler ignores `event-log`.
- `on_selectable_rich_log_line_selected` already renders a payload as sorted `key: value` lines for the other logs.

## Acceptance criteria

### Sub-tabs

1. World shows the sub-tabs Summary, Agents, Pops and Controls. Books shows Ledgers and Movements. Accounts shows Balances and Movements. Only the active sub-tab's content is visible.
2. `Shift+Left` and `Shift+Right` change the sub-tab of the active section, and the footer lists them while that section is active. The sub-tab bar is reachable by keyboard.
3. Leaving a section and returning shows the sub-tab that was active.
4. A world restart, a reload and a reconnect after `server_shutdown` return each section to its first sub-tab and reset its selectors.
5. `F1`–`F7`, the run-controls strip, Reconnect and Exit behave as before. The baseline `120x36` layout still shows the run-controls strip and the active section.

### Scope

6. On World / Agents, the selector lists every vendor and `MAL`. The default is the first vendor id in sort order. The sub-tab shows only the selected vendor's products, or only the `MAL` row.
7. On World / Pops, the selector lists every Pop. The sub-tab shows only the selected Pop and its links.
8. World / Summary shows simulation context, the world totals the snapshot supports, and the `MAL` row. World / Controls shows the target selector and the four gate buttons, and a gate command still requires an explicit target.
9. On Books / Ledgers and Accounts / Balances, the selector lists `All` and every product. The default is the first product id in sort order. One product shows only that product's rows. `All` shows every product.
10. On Accounts / Balances, selecting a product whose containers are scoped to a Pop shows a Pop selector defaulting to the first Pop that has a row. Selecting a product with no such container hides that selector.
11. No selector option is a vendor, product or Pop id written into the client. A world whose snapshot has different ids fills the selectors from that snapshot.
12. Changing a selector updates the sub-tab without waiting for the next tick. A selected value that disappears from the snapshot moves to the default.

### Detail panes

13. Selecting an obligation shows every field of that invoice in the detail pane, and the latest settlement when one exists. The action buttons still follow the selected invoice.
14. Selecting a message shows every field of that message, including the body, the read state and the correlation ids. Mark read and drill-through behave as before.
15. Selecting a Logs line that came from a stream event shows the event name and every payload field. Selecting a client notice shows the line text and states that it has no event payload.
16. With no row selected, each new detail pane says that no row is selected. When the selected row leaves the list, the pane returns to that state.
17. A bracketed path or id in a detail pane is shown in full.
18. Pipeline, Books and Accounts detail panes still show the selected line's payload.

### Delivery

19. No file under `engine/` or `configs/` changes. The full test suite passes.
20. Tests cover criteria 1–18.
21. The existing World, Books and Accounts tests are updated to the sub-tab that now holds the content they assert.

## Out of scope

- New primary sections or changes to `F1`–`F7`.
- Filters on the movement logs.
- Compare-by-tick and compare-by-date.
- Expand and collapse inside a product's rows, beyond the scope selectors.
- The web UI.
- Server history browsing (handoff `84`).

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement `docs/spec/90-tui-section-layout-handoff.md` after handoff `82` is delivered. Read `CLAUDE.md` and the chapters listed under Read first before changing code.

Split World into Summary, Agents, Pops and Controls; Books into Ledgers and Movements; Accounts into Balances and Movements. Fill every scope selector from the snapshot. Add a detail pane for the selected row on Obligations, Messages and Logs. Keep `F1`–`F7`, the run-controls strip, and the history window from handoff `82`.

Change only `client/` and `tests/test_tui.py`. Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
