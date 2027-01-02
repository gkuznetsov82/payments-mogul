# Test Strategy

**Status:** Draft

## Purpose

What to automate where: economics properties, API contracts, UI smoke.

## Web client (ADR-0009)

**Binding:** required. Handoff **`93`** is delivered and merged.

- Frontend tests use Vitest and Testing Library, with mocked `fetch` and `EventSource`. They cover session join, run controls, each operator section, obligation actions, Older / Live, and keyboard section switching.
- The delivery was built and tested on Node 22.
- A pytest asserts that `GET /` serves the built UI or the missing-build page, and that existing API routes still answer.
- The existing Python suite still passes for every test this handoff can affect. This handoff does not edit the TUI. Pre-existing TUI failures that also fail on the handoff's base commit stay outside this handoff.
- Handoff `94`: frontend tests cover each new filter, Clear filters, closed obligations from history, disabled actions on a closed row, the merged World / Agents gates, and the in-app links from Ledgers, Balances, World and the detail panes. The TUI is unchanged. Delivered on `web-client` 2026-12-29.
- Handoff `95`: frontend tests cover key `8`, the hop control from `0` through `8`, the hop-`0` and hop-`1` sets, refocus, the default layers, a money-flow sum for the committed tick, and the message when that tick's flows are not held. A pytest asserts `bound_products` on the default world and an empty array on a product that binds no product. The TUI is unchanged. Simulation outcomes are unchanged. Delivered on `web-client` 2026-12-30.
- Handoff `96`: frontend tests cover the two gate groups, the disabled current action, each container kind on the default world, and the links from a claim row, cash in hand, bank claim and instrument balance. The TUI is unchanged. Delivered on `web-client` 2026-12-30.
- Handoff `103`: frontend tests cover choosing a focus that is not on screen, pan and zoom bounds, a dragged node that stays put across a tick, non-overlapping boxes at hop `2`, the Transfers and Payments labels, a motion mark on a newly committed tick, and `Open in Flows` from World, Balances, Ledgers, Pipeline and a detail pane. The TUI is unchanged. Simulation outcomes are unchanged.
- Handoff `98`: World Builder tests cover preview without mutation, confirm, undo, save and reopen of an invalid draft, rename rewrite, default delete refusal, guided delete with `remove_dependents`, kit expansion, structured inspect fields, export refusal on hard errors, MCP confirm, MCP brief resource, and that an assistant key is absent from export and logs. `v0_viewer` load, validate, and export still pass.
- Handoff `100`: synthetic MCBS and processor fixtures parse locally; billing link marks unresolved and ambiguous codes; runnable lines import through preview; logs and default assistant payloads contain no source rates or raw manual text. No real confidential document is a fixture.
- Handoff `98`, MCP: a stdio host can list and call World Builder tools, resources, and prompts; preview does not mutate; apply without confirm is refused.
- Handoff `98`, review fixes: kits added to the default world are run in the simulation and move `customer_funds`; a kit-built four-party world settles purchases and refunds; tests also cover route mismatches, structured forms, cascade of a last product, companion fixes, and MCP undo and export.
- Handoff `105`: page tests cover the six views at 1280 by 800 and the stacked World view at 1024 by 768, a readable opening zoom on Graph, minimap marks for nodes outside the viewport, Find a node moving the viewport, and Open fields / Show on graph. Kit tests cover decisions 32–38, including an issuer kit on a skeleton with no channel and a differently named load fee that stays unchanged until the author accepts `Load-Funding`.

## Contents (to complete)

- Unit vs integration boundaries
- Golden scenario tests (`42-fixtures-and-snapshots.md`)
- API contract tests
- Frontend testing scope (minimal vs full)
