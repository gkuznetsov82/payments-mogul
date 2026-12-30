# World Builder Editor Handoff

**Status:** Not ready. Waits for owner acceptance of ADR-0012.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0012 and chapters `40`, `50`, `74`, and `97`.

## Problem

World Builder visualizes a config and exports it. It does not create or change agents, Pops, pipelines, or prices. Hand-editing YAML cannot carry a large change through the current validation rules. The owner asked for edit actions, and for a way to describe a world in ordinary language to an LLM using the user's own credentials.

## Scope

When this handoff is marked ready, it delivers `v0.5_editor` as chapter `97` states:

- Session, preview, apply, undo, redo, and an export gate.
- The operation catalog, rename and delete rules, and kits.
- Editor forms and graph actions on the existing World Builder UI.
- MCP tools over the same operations, on the stdio contract in `101`.
- An in-app assistant with a session-only user key and an OpenAI-compatible adapter.
- Tests and release notes.

Work is committed on branch `world-builder`. Specs for this workstream stay on that branch until the owner merges it.

Read first:

- `72-adr/0012-world-builder-editor-and-assistant.md`
- `97-world-builder-editor.md`
- `101-world-builder-mcp.md`
- `74-world-builder-config-designer.md`
- `40-yaml-config.md`
- `50-validation-rules.md`

## Must not change

- Simulation rules, shipped configs, validation codes, and the simulation API.
- The play UI and the TUI.
- `v0_viewer` load, validate, visualize, and export of an unchanged document.
- The YAML contract. The editor authors fields chapter `40` already defines.

## Money

This handoff adds no money movement. Kits and operations write the fields in `97` §Money facts the editor must be able to name. Opening amounts, holders, payment sources, and runtime resolution stay the contracts of ADR-0005 and ADR-0008.

## Acceptance criteria

The criteria are those of `97` §Acceptance criteria (`v0.5_editor`), items 1–14. This handoff is not ready for implementation until the owner accepts ADR-0012 and those criteria.

## Out of scope

Server upload of a world. Multi-user editing. A formula language. Cohort vintages. Confidential fee-document parsing, which is handoff `100`. Merging `world-builder` to `main`.
