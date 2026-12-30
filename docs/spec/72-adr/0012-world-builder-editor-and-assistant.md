# ADR 0012: World Builder editor and design assistant

- **Status:** Proposed
- **Date:** 2026-12-29
- **Builds on:** ADR-0008 (money storage), ADR-0009 (World Builder remains a separate app)
- **Acceptance:** Opened by the owner on 2026-12-29. The owner asked for a `world-builder` branch, for the next World Builder to edit configs rather than only visualize them, for the create and modify actions that proper world building needs, and for a recommendation on how World Builder talks to an LLM when the user brings their own credentials. Owner decisions below are recorded from that request. Architect-derived decisions are recommendations until the owner rules them.

## Context

World Builder `v0_viewer` (chapters `74` and `75`) loads a YAML world, validates it with the simulation loader, draws topology and pipeline graphs, and exports normalized YAML. It does not change the document. Authors still edit YAML by hand. The current contract has more than a hundred hard validation codes, cross-entity checks, and money-storage rules that a large change cannot keep consistent by typing.

The owner wants the next World Builder to create and modify agents, Pops, pipelines, pricing, and the rest of a world. The owner also wants a path where a user describes a world in ordinary language and an LLM guides the completion, using credentials the user supplies.

A free-form YAML editor would repeat the same failure: the author can write a document the loader rejects, and the graph would lag the text. An LLM that emits YAML has the same problem, plus the risk of inventing ids, skipping opening amounts, or writing a payment source the profile does not declare.

## Decision

### Owner decisions (2026-12-29)

1. **The next World Builder edits worlds.** Visualization stays. Creation and modification of the config are in scope.
2. **The work lives on branch `world-builder`.** Specs and later implementation for this workstream are committed there. They are not merged to `main` until the owner says so.
3. **The user may bring their own model credentials.** World Builder does not require a project-owned model account.

### Architect-derived decisions (recommended)

4. **Edits are named operations on a structured document.** Each operation names the entity, the field, and the new value. The service applies the operation, then runs the same loader validation the simulation uses. The UI and any assistant call operations. They do not splice YAML text.
5. **A draft may be invalid. An export that the loader would reject is refused.** The author can complete a multi-step change while diagnostics stay visible. Export and "ready to run" require a document the loader accepts.
6. **Every mutation is previewed, then confirmed.** Preview returns the proposed document, the validation report, and the graph difference. Confirm applies that preview. Undo restores the previous document.
7. **Composite kits sit on top of primitive operations.** Creating a prepaid issuer, a custodian bank, a channel, a funding rail, or a four-party card path is one kit. The kit expands to primitives that set every required field, including opening amounts and payment sources. A primitive that would leave a required companion unset is refused, and the diagnostic names the missing companion.
8. **Rename rewrites references.** Changing a `vendor_id`, `product_id`, `pop_id`, profile id, fee id, demand id, ledger ref, or container ref updates every reference the loader would otherwise report as missing.
9. **Delete is refused while references remain,** except inside a named kit delete that lists every dependent it will remove. The refusal lists the references.
10. **World Builder exposes an MCP server** whose tools are the read and edit operations of this ADR. Cursor, Claude Desktop, and any other MCP client can drive the open draft. The user's existing client subscription is the credential. The model never receives a write path that bypasses preview and validation.
11. **World Builder also offers an in-app assistant with bring-your-own key,** for use without an MCP client. The key is held by the local World Builder process for the session. It is not written into the world YAML, the export, logs, or the browser's persistent storage. The assistant may call only the same operations. It proposes a batch; the user confirms.
12. **The assistant is given a structured world summary, the operation catalog, and the current diagnostics.** It is not given a license to invent validation. When a request is incomplete, it asks for the missing money facts: profile, field, holder, opening amount, payment source, and how runtime resolves them.
13. **This ADR adds no simulation rule and no money movement.** Every amount the editor writes is a field chapter `40` already defines. Runtime resolution stays the contract of ADR-0005, ADR-0007, and ADR-0008.
14. **World Builder stays a separate app** from the play UI (ADR-0009 decision 7). It does not start a simulation and it does not write the simulation server's config path. Upload of a finished world to a running server stays `v1.0_integrated`.

Normative wording lives in `74-world-builder-config-designer.md` and `97-world-builder-editor.md`. The handoff is `98-world-builder-editor-handoff.md`, and it stays not ready until the owner accepts this ADR.

## Alternatives considered

- **Keep YAML as the only editor, and add a text pane.** Rejected as the primary path. It leaves the validation burden on the author.
- **Let the UI write YAML and re-validate.** Rejected. Two writers of the document drift, and an assistant would become a third.
- **Let the LLM emit a full YAML document.** Rejected. The model can omit an opening row, invent a container name, or skip a claim. Operations force those facts to be named.
- **MCP only, with no in-app assistant.** Viable, and the better path when the user already works in Cursor. Rejected as the only path, because World Builder is also used as a standalone page.
- **In-app assistant only, with a project API key.** Rejected. The owner asked for user-supplied credentials, and a shared project key is a different product.
- **Store the user's API key in the browser.** Rejected. The local World Builder process is the only holder, and only for the session.

## Consequences

- Authors change a world through forms, graph actions, kits, and an assistant, all of which call the same operations.
- A large change can be drafted while invalid, then closed until the loader accepts it.
- An MCP client can design a world without a second copy of the schema.
- The in-app assistant needs a provider adapter. The first adapter is an OpenAI-compatible chat-completions endpoint, which covers several providers with one key and one base URL. Other adapters can follow without changing the operation catalog.
- `world-builder` must absorb later `main` contract changes, the same way `web-client` does.

## Structural exception

The no-branching rule in `CLAUDE.md` is lifted for this workstream on branch `world-builder`, by the owner's instruction of 2026-12-29. Specs for this workstream land on `world-builder` with the implementation, because the owner asked for the specification on that branch. The exception ends when the owner merges `world-builder` to `main` or retires the branch.

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of decisions 4–14 | Owner | Open |
| 2 | Numbered chapter `97` and handoff `98` | Architect | Drafted on `world-builder` 2026-12-29. Handoff not ready. |
| 3 | Implementation of the editor | Claude | Waits for an accepted ADR and a ready handoff. |
