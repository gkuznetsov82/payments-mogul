# World Builder Fee Documents Handoff

**Status:** Ready for implementation. Starts after handoff `105` is delivered, so the fee-document tools land in the views of chapter `104`.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0012 and chapter `99`.

## Problem

The owner wants to give World Builder a confidential processor contract or an MCBS guide and receive a fee schedule in World Builder terms. Interchange is outside this handoff. Those documents cannot live in the public repository. A model reading a PDF is not a parser.

## Scope

- Local vault and synthetic fixtures.
- Parser adapters, catalogue, billing link, fee template, and import preview.
- MCP tools and the assistant workflow.
- Documents and Template panels.
- Tests and release notes.

Work is committed on `main`. `world-builder` was merged to `main` on 2026-12-31.

Read first:

- `72-adr/0012-world-builder-editor-and-assistant.md`
- `99-world-builder-fee-documents.md`
- `97-world-builder-editor.md`
- `101-world-builder-mcp.md`
- `102-world-builder-learning-path.md`

## Must not change

- Simulation fee runtime, shipped configs, and validation codes.
- The public repository must not gain a real MCBS or processor document or rate.
- Interchange and IRF pass-through.

## Money

A runnable imported fee uses the existing fee accrual and payment path. Creditor receipt, debtor payment source, and runtime resolution stay the contracts of chapters `33` and `40` and ADR-0008. This handoff adds no new money movement.

## Acceptance criteria

The criteria are those of `99` §Acceptance criteria, items 1–11.

## Out of scope

Fee-runtime extensions, including fee filters. Interchange and scheme pass-through. Real confidential fixtures.
