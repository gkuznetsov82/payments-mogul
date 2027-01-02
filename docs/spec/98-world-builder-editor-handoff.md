# World Builder Editor Handoff

**Status:** Delivered and merged to `main` on 2026-12-31. The owner ruled the review of those fixes on 2027-01-02. The follow-up is handoff `105`.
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

This delivery was committed on branch `world-builder`. The owner merged that branch to `main` on 2026-12-31. Later World Builder work lands on `main`.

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

This handoff adds no kind of money movement. Kits and operations write the fields in `97` §Money facts the editor must be able to name. Opening amounts, holders, payment sources, and runtime resolution stay the contracts of ADR-0005 and ADR-0008.

## Acceptance criteria

The criteria are those of `97` §Acceptance criteria (`v0.5_editor`), items 1–30, and `101` §Acceptance criteria, items 1–10.

## Review fixes (2026-12-30)

ADR-0012 decisions 24–31. The contract is in `97` and `101`. The limits in §Must not change still apply.

1. **Kits fit existing routes** (decision 24; `97` §Fitting kits to existing routes; criteria 21–24). Read omitted intent ids from the document, add `instrument_roles` to `kit_prepaid_issuer`, and report `route_mismatches[]` after the whole batch. Follow routes with the same resolution the loader uses.
2. **Settlement and `Onboard`** (decision 25; `97` §Settlement in the four-party kit; criteria 25–26). Author the two scheme demands, the scheme container and its policies, and the three money facts. Declare `Onboard` in `kit_prepaid_issuer`.
3. **Structured forms** (decision 26; `97` §Editor UI; criterion 27). Publish the missing shapes, reference kinds, and money-fact marks in the catalog and generate the controls from them.
4. **Last product** (decision 27; `97` §Delete; criterion 28).
5. **Companion fixes and `delete_pop`** (decisions 28–29; criteria 29–30).
6. **MCP undo and export** (decision 30; `101` criteria 9–10). The in-app assistant gets neither tool.
7. **Cleanup** (decision 31). Remove `test_c14_nothing_the_simulation_runs_on_is_changed`. Show for this pass, in the release notes, that no simulation path changed. Update the kit descriptions, the MCP prompts, the assistant instructions, and `engine/world_builder/README.md`.

Replace the behavior these fixes change. Keep no flag for the old kit arguments or the old delete rule, and migrate the tests that relied on them.

**Manual checks.** Record both in the release notes.

- Attach the MCP server to Claude Code once. Open the default world, preview and apply a change, undo it, and export.
- Run the in-app assistant once against a real OpenAI-compatible provider and have it propose a fee change. If no key is available to you, say so in the release notes and leave that check to the owner. Do not read credentials from another tool.

Deliver tests for every new criterion, the rebuilt bundle in `engine/world_builder/ui/`, and a new release-notes entry.

## Out of scope

Server upload of a world. Multi-user drafts. A formula language. Cohort vintages. Confidential fee-document parsing, which is handoff `100`. Interchange. Merging `world-builder` to `main`.
