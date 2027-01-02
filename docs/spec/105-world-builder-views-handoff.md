# World Builder Views and Kit Review Handoff

**Status:** Ready 2027-01-02. Not delivered.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0012 decisions 32–40 and chapters `74`, `97`, `101`, and `104`.

## Problem

The World Builder page is unreadable on a smaller screen. The graph, the fields, the kits, the checks, the assistant, and the draft share one three-column layout. The minimap draws the viewport rectangle and does not show the nodes outside that view.

The delivery review of the handoff `98` fixes also left kit rules the owner has now ruled. A mismatch warning can disagree with the engine. A new channel can take authorization ids the destination does not receive. Banking a Pop can stop a rail fee that triggers on `Load`. The issuer kit can omit a role a fee or a settlement demand reads from the instrument. Two roles of one kit party can share a name. An issuer built before any route posts on ids no profile declares, and the loader on `main` answers `E_FEE_TRIGGER_UNKNOWN`.

## Scope

- The six views, the chrome, the readable graph, and the minimap of chapter `104`.
- The kit and preview rules of ADR-0012 decisions 32–38, written in `97`.
- The note shape and the MCP refusal shape the review asked to record.
- Tests, the rebuilt bundle in `engine/world_builder/ui/`, and release notes.

Work is committed on `main`. `world-builder` was merged to `main` on 2026-12-31. Start from current `origin/main`.

Read first:

- `104-world-builder-views.md`
- `72-adr/0012-world-builder-editor-and-assistant.md` decisions 32–40
- `97-world-builder-editor.md` §Fitting kits to existing routes, §Companion fixes, §Editor UI
- `74-world-builder-config-designer.md` §Visualization interaction minimums
- `101-world-builder-mcp.md`
- `102-world-builder-learning-path.md`

## Must not change

- Simulation rules, shipped configs, validation codes, and the simulation API.
- The play UI and the TUI.
- The YAML contract. The editor authors fields chapter `40` already defines.
- ADR-0008 decision 102. A posting trigger that matches no declared or forwarded intent stays `E_FEE_TRIGGER_UNKNOWN`.
- ADR-0008 decision 107. A short clearing transfer stays as that decision leaves it.
- Interchange and scheme pass-through.
- Fee-document tools. Handoff `100` starts after this handoff, so those tools land in the views of `104`.

## Money

This handoff adds no kind of money movement.

When the author accepts the offered `Load-Funding` trigger on a rail fee, the fee's profile, holder, opening amount, and payment source stay as that fee already authors them. Runtime then accrues the fee when a banked `Load` arrives as `Load-Funding`, as well as when an unbanked `Load` arrives as `Load`. A fee the author leaves unchanged keeps its current triggers and does not accrue on `Load-Funding`.

The issuer settlement claim, its holder, its opening amount, the correspondent cash behind it, and the refund transfer stay the contract of ADR-0008. This handoff does not change that float.

## Acceptance criteria

The criteria are those of `104` §Acceptance criteria, items 1–10, and `97` §Acceptance criteria, items 31–38.

## Delivery

1. **Views** (decisions 39–40; chapter `104`). Replace the three-column page with the six views. Repair the minimap so every node of the shown graph is a mark.
2. **Mismatch and kit ids** (decision 32; `97` criteria 31). Count a posting that moves the holder's `customer_funds` row, and an id the instrument's own profile forwards.
3. **Authorization ids** (decision 33; criterion 32). Ask when the destination's unused incoming ids do not give one answer.
4. **Banking and other load fees** (decision 34; criterion 33). Name each other rail fee that triggers on `Load` and offer to add `Load-Funding`. Do not add that trigger unless the author accepts.
5. **Contract roles** (decision 35; criterion 34). Bind the roles a fee or settlement demand on the route reads through `ctx.instrument.<role>`.
6. **Shared role names** (decision 36; criterion 35). Refuse the kit and name both arguments.
7. **Issuer ids declared** (decision 37; criteria 3, 24, and 36). Declare the purchase and refund ids the issuer kit posts on.
8. **Pickers and withheld fixes** (decision 38; criteria 37–38). Narrow the issuer-profile, funding-rail, and custodian-role pickers. When a companion fix is withheld, the preview says why.
9. **Recorded shapes.** A preview note carries `kind`, `message`, and `operation`. A refused MCP tool returns `ok: false`, `reason`, and `message`.

Replace the behavior these rules change. Keep no flag for the old page or the old kit matching. Migrate the tests that relied on them.

**Manual checks.** Record both in the release notes.

- Open the default world at 1280 by 800 and at 1024 by 768. Walk World, Graph, Kits, Checks, Assistant, and Draft. On Graph, pan so a node leaves the viewport and confirm that the minimap still shows that node's mark.
- Attach the MCP server to Claude Code once, or say in the release notes that no host was available.

Deliver tests for every new criterion, the rebuilt bundle, and a new release-notes entry.

## Out of scope

Server upload of a world. Multi-user drafts. A formula language. Cohort vintages. Confidential fee-document parsing. Interchange. A change to decision 107. A phone layout beyond the stacking rule of `104`.
