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

## Contents (to complete)

- Unit vs integration boundaries
- Golden scenario tests (`42-fixtures-and-snapshots.md`)
- API contract tests
- Frontend testing scope (minimal vs full)
