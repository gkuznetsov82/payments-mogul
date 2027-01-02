# World Builder learning path

**Status:** Ready. Binding with ADR-0012 decision 23.
**Binding level:** Brief that an MCP host or a human author can read before calling World Builder tools. It is not a second schema. Chapters `40`, `50`, `74`, `97`, `99`, and `101` win on any conflict.

## Purpose

Tell another AI tool, or a new author, what Payments Mogul World Builder is and how to work with it, without reading the whole repository.

The MCP server serves this brief as the resource `payments-mogul://brief`.

---

## What this product is

Payments Mogul simulates a retail-payments market. A world is a YAML config: vendors, products, Pops, links, pipeline profiles, fees, and settlement. The simulation loader accepts or rejects that file with stable codes (`E_*`, `W_*`).

World Builder is a separate local app. It loads a world, validates it, draws topology and pipeline graphs, edits the world through named operations, and exports a loader-accepted YAML. It does not run the simulation. The page has six views: World, Graph, Kits, Checks, Assistant, and Draft. World is the home. Graph is the visualization.

---

## How to work

1. Open or create a session.
2. Read `get_world_summary` and `list_diagnostics`.
3. Propose changes with `preview_operations`. Do not send a replacement YAML document as the edit.
4. Ask the user to confirm. `apply_preview` without confirm is refused.
5. Tell the user about any route mismatch or companion fix in the preview. A valid world can still have a purchase that does not lower a balance.
6. `undo_last` reverses the last applied batch after the user confirms.
7. Save the draft if the session will continue later. `export_world` works only when diagnostics have no hard error.

A draft may be invalid while the author finishes a multi-step change. Export may not.

---

## Parties

| Party | What it is |
|---|---|
| Vendor | An institution. Owns one or more products. |
| Product | The thing that routes, holds balances, or accepts spend. Class decides required fields. |
| Pop | An aggregate consumer segment. Holds instruments and spends at channels. |
| Channel | A `SinkChannelProduct`. The Pop spends here, not at the issuer. |
| Custodian | A `CustodianProduct`. Holds deposit claims. The shipped world includes a default bank by naming convention only. |
| `MAL` | Market At Large. Built in. Rename only. |

Kits create a usable party in one batch: custodian bank, prepaid issuer, funding rail, path sink, channel, four-party card path, banked Pop, instrument link, channel link. The four-party card path also settles purchases and refunds at the scheme. Leave a kit's intent ids out unless the user named them or the kit asks for a choice; the kit reads them from the world.

---

## Money facts an author must name

For every amount the world opens or pays, name the profile and field, the holder, the opening amount, the payment source, and the runtime resolution. Chapter `97` has the table. Do not invent a container because its name looks right.

---

## Fees

A fee uses `count_cost`, `amount_percentage`, or both, and fires on an intent the profile already handles. Interchange is outside this World Builder delivery.

Confidential processor and MCBS documents stay in the local vault. Parse them with the fee-document tools. Do not ask the user to paste a real manual into the repository.

---

## What not to do

- Do not hardcode a vendor, product, or Pop id as a rule of the engine.
- Do not treat validation as optional.
- Do not write confidential source documents into git.
- Do not call another MCP server from World Builder. If the host has a query server, read it in the host, then propose World Builder operations with those numbers.

---

## Where to read next

- Config contract: `docs/spec/40-yaml-config.md`
- Validation codes: `docs/spec/50-validation-rules.md`
- Viewer: `docs/spec/74-world-builder-config-designer.md`
- Editor: `docs/spec/97-world-builder-editor.md`
- Fee documents: `docs/spec/99-world-builder-fee-documents.md`
- MCP: `docs/spec/101-world-builder-mcp.md`
