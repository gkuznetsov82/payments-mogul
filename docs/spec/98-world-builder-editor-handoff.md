# World Builder Editor Handoff

**Status:** Ready for implementation.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0012 and chapters `40`, `50`, `74`, `97`, `101`, and `102`.

## Problem

World Builder visualizes a config and exports it. It does not create or change agents, Pops, pipelines, or prices. Hand-editing YAML cannot carry a large change through the current validation rules. The details pane dumps raw analysis JSON. A long edit cannot be saved while the draft is still invalid. The owner asked for edit actions, saved drafts, structured widgets, guided delete, and a way to describe a world in ordinary language to an LLM using the user's own credentials.

## Scope

- Session, preview, apply, undo, redo, save draft, reopen draft, and an export gate.
- The operation catalog, rename rules, guided delete, and kits.
- Structured inspect and edit widgets on the existing World Builder UI. Raw `attrs` stay collapsed.
- MCP tools, resources, and prompts on the stdio contract in `101`, including the learning-path brief in `102`.
- An in-app assistant with a session-only user key and an OpenAI-compatible adapter.
- Tests and release notes.

Work is committed on branch `world-builder`. Specs for this workstream stay on that branch until the owner merges it.

Read first:

- `72-adr/0012-world-builder-editor-and-assistant.md`
- `97-world-builder-editor.md`
- `101-world-builder-mcp.md`
- `102-world-builder-learning-path.md`
- `74-world-builder-config-designer.md`
- `40-yaml-config.md`
- `50-validation-rules.md`

## Must not change

- Simulation rules, shipped configs, validation codes, and the simulation API.
- The play UI and the TUI.
- `v0_viewer` load, validate, visualize, and export of an unchanged document, except that the details pane becomes structured as `97` states.
- The YAML contract. The editor authors fields chapter `40` already defines.
- Interchange and scheme pass-through.

## Money

This handoff adds no money movement. Kits and operations write the fields in `97` §Money facts the editor must be able to name. Opening amounts, holders, payment sources, and runtime resolution stay the contracts of ADR-0005 and ADR-0008.

## Acceptance criteria

The criteria are those of `97` §Acceptance criteria (`v0.5_editor`), items 1–20, and `101` §Acceptance criteria, items 1–8.

## Out of scope

Server upload of a world. Multi-user drafts. A formula language. Cohort vintages. Confidential fee-document parsing, which is handoff `100`. Interchange. Merging `world-builder` to `main`.
