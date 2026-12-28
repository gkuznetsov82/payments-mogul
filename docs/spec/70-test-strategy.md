# Test Strategy

**Status:** Draft

## Purpose

What to automate where: economics properties, API contracts, UI smoke.

## Web client (ADR-0009)

**Binding:** required when handoff **`93`** is delivered.

- Frontend tests use Vitest and Testing Library, with mocked `fetch` and `EventSource`. They cover session join, run controls, each operator section, obligation actions, Older / Live, and keyboard section switching.
- A pytest asserts that `GET /` serves the built UI or the missing-build page, and that existing API routes still answer.
- The existing Python suite, including TUI tests, still passes. This handoff does not edit the TUI.

## Contents (to complete)

- Unit vs integration boundaries
- Golden scenario tests (`42-fixtures-and-snapshots.md`)
- API contract tests
- Frontend testing scope (minimal vs full)
