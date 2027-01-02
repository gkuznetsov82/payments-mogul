# World Builder

World Builder is a local app, separate from the simulation. It loads a world config, validates it with the simulation loader, draws it, edits it through named operations, and exports a YAML the loader accepts. It does not run the simulation.

Specs: `docs/spec/74-world-builder-config-designer.md` (viewer), `docs/spec/97-world-builder-editor.md` (editor), `docs/spec/101-world-builder-mcp.md` (MCP), `docs/spec/102-world-builder-learning-path.md` (brief), `docs/spec/104-world-builder-views.md` (page).

## Run the app

From the Payments Mogul checkout:

```text
uvicorn engine.world_builder.service:app --port 8090
```

The UI is at `http://127.0.0.1:8090/`. The same process serves the viewer endpoints (`/validate`, `/normalize`, `/analyze`) and the editor session API (`/session/...`, `/drafts`, `/operations`).

## The page

The page has six views. One is open at a time.

| View | What it holds |
|---|---|
| **World** | The home view: the list of parties and config sections, and the labeled fields of the selection. In Edit the fields are a form. |
| **Graph** | The topology or pipeline graph, with its minimap. A visualization; **Open fields** shows the selection in World. |
| **Kits** | The kit catalogue and the form of the chosen kit. |
| **Checks** | The diagnostics. **Open party** shows the party in World; **Show on graph** centers the graph target. A diagnostic the loader gives no single location for (its warnings, and an error whose path names a list and no row of it, such as `world.pops[].product_links`) names the party whose id its message quotes, when that is one vendor, product or Pop of the draft; otherwise the row says it has no graph target. An id is read as the exact quoted text, so an id that holds an apostrophe is read whole. |
| **Assistant** | The design assistant. |
| **Draft** | The draft YAML, open and paste, Validate, Normalize, Analyze, and the normalized preview. |

The bar above the views shows the draft name, the validity badge, and whether the draft is saved. **Undo**, **Save draft** and **Export** stay on it. Its menu holds New world, Open a template, Open YAML, Reopen draft, Close, Redo, and the Inspect / Edit switch. The banner of a draft with hard errors shows on every view.

## Drafts

**Save draft** writes the current document, valid or not, to a local draft file. A saved draft is not an export. Export is refused while the draft has a hard error.

- Default directory: `~/.payments-mogul/world-builder/drafts/`
- Another directory: set `PAYMENTS_MOGUL_WB_DRAFTS_DIR`

The directory is outside the repository. When the process stops with unsaved changes, each such draft is written there as an autosave draft.

## Editing

A change is a batch of named operations. **Preview** applies the batch to a copy and shows the difference, the loader's diagnostics, and the money facts the batch names. **Confirm** makes it the draft. **Undo** and **Redo** walk the applied batches.

### Forms

Operation and kit forms are generated from the operation catalog, at every depth: an object is a group of fields, a list is a set of rows, a map is a set of key and value rows. An argument that names an existing vendor, product, Pop, profile, role, intent, fee, demand, container or ledger is a picker of the entries of the draft. Required fields and required money facts are marked before submit. A raw JSON input remains only for `fees[].filter`.

Three pickers offer only the entries that can work. The author may still type an id a picker does not offer.

| Picker | Offers | Entry field of `helpers.references` |
|---|---|---|
| Issuer profile | Profiles that post on `customer_funds` | `profile` entries: `posts_customer_funds` |
| Funding rail | Products whose profile declares `Load` | `product` entries: `declares_load` |
| Custodian role | Roles that resolve to a `CustodianProduct` | `role` entries: `resolves_to_class` |

The argument's `x-ref` names the condition in `where`. On a role selector the condition sits on the `product_id` part: the funding rail of a new instrument in `create_product` and `create_vendor` (`entity_roles.funding_rail_product`) carries it. A role the author names, and the selector of `set_role_binding`, offer every product, since the role is not known to be a funding rail.

### What a preview reports

Besides the diff and the diagnostics, a preview carries three editor findings. None is a validation code, and none blocks Confirm or Export.

- **Route mismatches** (`route_mismatches`). A purchase or a refund reaches an instrument under an intent id its issuer profile does not post on. Each entry names the channel, the instrument, the message, the id that arrives, the ids the profile posts on, and the consequence: the purchase does not lower the balance, or the refund does not raise it. The report follows what the run posts. A purchase moves the balance when the profile posts on an id the message arrives under, or on an id the profile forwards it as, and that posting debits the holder's `customer_funds` row. A refund moves it when such a posting credits that row. The other ledger of the posting may be any ledger. A posting whose `amount_basis` is `fee_amount` is not such a posting: the run posts it for a fee only, and posts nothing when its trigger is an intent id. The page shows mismatches as warnings above the diff.
- **Companion fixes** (`companion_fixes`). Each entry is `{fix_id, kind, code, text, operations}`. The editor never applies a fix unasked, and never applies an offer unasked. The author adds the entry's operations to the batch and previews again.
  - `kind: "fix"` repairs the validation code `code`. Two cases are offered: a second product added to a vendor that fee or settlement contracts name without a product (`E_INVOICE_PARTY_PRODUCT_MISSING`), and a load debtor out of step with whether any Pop is banked (`E_POP_SETTLEMENT_INVALID`).
  - `kind: "offer"` is an optional change. Its `code` is null. See **Other load fees** below.
- **Withheld fixes** (`withheld_fixes`). Each entry is `{code, reason, text}`: the validation code a fix would have repaired, a stable reason, and a text that says no fix is offered, for which contract sides, and why. The list is present on every preview and is empty when nothing was withheld.

A fix changes who is named on a contract. It opens no money.

- **Second product.** Each contract side that names the vendor alone is pointed at a role that names the product the vendor owned before the batch. The fix uses a role that already names that product, or binds a new one. The original role stays.
- **No new role on an instrument for another product.** When a settlement demand is paid, the simulation runs the items it triggers at every product the instrument names by `product_id`. A new role that names a product the instrument does not name yet would make that product settle the instrument's demands too. Such a side gets no fix. The preview says so in `withheld_fixes`, with the reason `would_add_product_to_settlement_chain`, whether or not a fix repairs other sides. The loader's error stands for that side.
- **Load debtor.** With a banked Pop the debtor of `sd_load_pop_to_rail` becomes `load_payer`, and the demand and `fee_funding_rail_load` also trigger on `Load-Funding`. With no banked Pop the debtor becomes `ctx.pop`.
- **Other load fees.** A custodian forwards a banked `Load` to the rail as `Load-Funding`. `kit_bank_pop` and the debtor fix add that trigger to `sd_load_pop_to_rail` and to `fee_funding_rail_load` only. Any other fee of that rail whose triggers include `Load` and omit `Load-Funding` does not accrue on a banked load. The preview names each such fee in an offer (`fix_id` `load_funding_trigger:<profile>/<fee>`) whose one operation is `update_fee` with the trigger added. The fee stays as written unless the author accepts the offer, so a fee meant for unbanked loads only is left alone. Accepting changes no opening amount and no payment source. The offer is made when the first Pop is banked, when the debtor fix is offered, and when the batch created or changed that rail profile while a Pop is banked.

A preview note carries `kind`, `message`, `operation` (the operation that wrote it), and `from_kit` (the kit that operation ran in, or null).

### Kits

A kit is a named batch of primitive operations. The preview shows the expanded batch.

- A kit reads an omitted purchase, refund or authorization intent id from the routes and issuer profiles the document already has, and the preview says where it was read. The purchase ids of an issuer profile are the triggers of its postings that debit `customer_funds`, its refund ids the triggers of those that credit it, and an id the profile forwards counts when the forwarded id is one. The trigger of a posting whose `amount_basis` is `fee_amount` is neither. When the document gives several candidates for a purchase or refund id that moves money, the preview is refused with `missing_argument` and lists them; the form offers them. An id the author gives is always used.
- An omitted authorization id is read from existing routes. When they give no single answer, the candidates are the destination's incoming intent ids that no channel yet delivers for that authorization. One candidate is used, and the preview says so. Several, or none while the destination declares incoming ids, are refused with `missing_argument` and list the destination's ids: the id is asked, not guessed. The kit's own suggestion is used only when the destination declares no incoming id, and the kit then declares that id on the destination.
- `kit_prepaid_issuer` also binds the roles existing routes read through `ctx.instrument.<role>`, including the roles a fee or a settlement demand on a route reads that way. `instrument_roles` names a selector where the document gives several; a role the kit cannot copy and the author did not give is refused with `missing_argument`. The kit declares the `Onboard` intent, and an onboarding fee can be attached.
- `kit_prepaid_issuer` declares the purchase and refund intent ids it posts on as incoming intents of its own profile, with no onward route. An issuer built before any channel therefore loads. A route added later that delivers a different id is reported as a mismatch. The loader still rejects a posting whose trigger no profile declares or forwards (`E_FEE_TRIGGER_UNKNOWN`).
- Two roles of one party a kit creates may not share a name. Such a call is refused and names both arguments. The kit does not keep one binding and drop the other.
- `kit_four_party_card_path` settles purchases and refunds at the scheme: a purchase demand from the instrument to the scheme, the reverse refund demand, and one settlement container on the scheme. `scheme.settlement_opening_amount` is a required money fact; `0` is allowed. `kit_channel` and `kit_path_sink` used alone author no settlement.
- A kit that opens or pays money names the profile and field, the holder, the opening amount, the payment source, and the runtime resolution. An omitted fact is refused by name.

### Delete

A delete takes `on_reference`: `refuse` (default), `rebind`, `remove_dependents`, or `cascade`. A refusal lists the remaining references and the paths that can be used. For each path that cannot, it gives the reason, and the dialog shows that path disabled.

- **Last product of a vendor.** `cascade` also deletes the vendor and lists it. The other paths are refused unless the same batch adds another product to the vendor or deletes the vendor. When a batch deletes a last product, adds one, and deletes that one too, the refusal is raised for the delete that leaves the vendor empty.
- **`delete_pop`** does not offer `rebind`. `remove_dependents` removes the Pop's opening claim row.

## Design assistant

The in-app assistant calls an OpenAI-compatible endpoint with a key the user types. The key is held in process memory only and is dropped on Disconnect, when the session closes, and when the process ends. If the endpoint repeats the key in a reply, a tool call or an error, World Builder shows `[redacted]` in its place. A key shorter than 8 characters is treated as a placeholder for an endpoint that needs no key, and is not masked in replies. The assistant status says which case holds in `key_scrubbed`.

The assistant is the Assistant view. It proposes previews. It cannot confirm, undo or export; the user does those in the page. It tells the user about route mismatches, companion fixes and withheld fixes in a preview. An offer is optional: the assistant names the fee and leaves it as written unless the user accepts. It leaves a kit's intent ids out unless the user named them, and asks the user to choose when a kit lists candidates, an authorization id included.

## MCP server

World Builder is an MCP server over stdio. An MCP host (Claude Code, Cursor, Claude Desktop, or another) launches it and its model calls the tools below. The server uses the standard library only.

Launch command:

```text
python -m engine.world_builder.mcp
```

Stdout carries only MCP messages. Logs go to stderr; `--log-level` (`debug`, `info`, `warning`, `error`; default `warning`) sets their level. At every level the HTTP client loggers (`httpx`, `httpcore`) stay at `info` or above, so no request or response header, and so no assistant key, is written to the log. The process binds no port.

### Host config

Claude Code, Cursor, and Claude Desktop take this shape. The file differs by host.

```json
{
  "mcpServers": {
    "payments-mogul-world-builder": {
      "command": "python",
      "args": ["-m", "engine.world_builder.mcp"]
    }
  }
}
```

Python must be able to import `engine`. Use one of these:

- **Checkout as working directory.** The host starts the command in the Payments Mogul checkout. Add `"cwd": "/path/to/payments-mogul"` where the host config has that key, or start the host from the checkout.
- **Installed module path.** The host starts the command anywhere, and the command finds the module by path. Add `"env": {"PYTHONPATH": "/path/to/payments-mogul"}`, or name the interpreter of an environment where the checkout is on the path, for example `"command": "/path/to/venv/bin/python"`.

The resource `payments-mogul://brief` is read from `docs/spec/102-world-builder-learning-path.md` of the checkout the module is in.

### Watch in the browser

```text
python -m engine.world_builder.mcp --with-ui [--port 8090]
```

`--with-ui` also serves the World Builder app from the same process, on `127.0.0.1` only. The default port is `8090`. The host and the browser then share sessions:

- `open_session` with no source attaches to the draft the UI has open.
- If the UI has no draft open, the session the host opens becomes the draft the UI shows.
- A preview the host creates is listed in that session. The user confirms it in the UI.
- A change made in the page moves the session's revision, so a host's `undo_last` for the revision it read is refused.

Without `--with-ui` the MCP process has its own sessions. It is not attached to a World Builder started separately. `open_session` says which case applies. Move a draft between two processes with `save_draft` and Reopen draft.

### Tools

| Tool | Changes | Arguments |
|---|---|---|
| `open_session` | opens a session | one of `yaml_text`, `template`, `draft_id`, or none; optional `label` |
| `get_world_summary` | nothing | `session_id` |
| `get_entity` | nothing | `session_id`, `kind`, `id`, optional `profile_id` |
| `list_diagnostics` | nothing | `session_id` |
| `list_operations` | nothing | `session_id`, optional `group`, `names`, `detail` |
| `explain_diagnostic` | nothing | `session_id`, `code` |
| `preview_operations` | nothing | `session_id`, `operations` (a list of `{op, args}`) |
| `apply_preview` | the draft, after confirm | `session_id`, `preview_id`, `confirm` or `confirm_token` |
| `undo_last` | the draft, after confirm | `session_id`, `revision`, `confirm` |
| `save_draft` | a local draft file | `session_id`, optional `label` |
| `list_drafts` | nothing | none |
| `export_world` | nothing | `session_id` |

These are the twelve editor tools. Every result is JSON. It includes `session_id`, and a preview includes `preview_id`.

A refused tool has `isError: true`. Its result is `ok: false`, a stable `reason`, and a `message`. `confirmation_required` refuses an apply or an undo that was not confirmed. `export_refused` refuses an export the loader would reject and lists the blocking errors. Any other refusal keeps the reason the session or the operation returns; a refused batch has reason `operation_refused` and carries the operation's own refusal in `refusal`. A refusal carries no document: `yaml_text`, `document` and `normalized_yaml` never appear in one.

`list_operations` with only `session_id` returns an index of names and argument names. Give `group` or `names` for the argument schemas. The whole catalog is the resource `payments-mogul://operations`.

`preview_operations` returns the diff, the diagnostics, the money facts, the notes, and the `route_mismatches`, `companion_fixes` and `withheld_fixes` of the preview in full. Each note carries `kind`, `message` and `operation`. The model tells the user about all three findings, and the `next` text of the result names each list that is not empty. To accept a fix, it previews the same batch again with the fix's operations added. An entry of kind `offer` is optional: the model asks the user, and the fee stays as written unless the user accepts.

No tool takes YAML as an edit, and no tool writes a world file. The fee-document tools of chapter `99` are not in this delivery.

### Confirmation

A change is always a preview first. `preview_operations` does not change the draft.

`apply_preview` is refused unless one of these holds:

- `confirm` is the boolean `true`. The model sets it only after the user confirmed that preview. Configure the host to ask the user before this tool runs.
- `confirm_token` is the token the editor UI issued for that preview.

Any other value is refused with reason `confirmation_required`. A stale preview is refused; preview again.

### Undo

`undo_last` reverses the last applied batch, as Undo in the page does. It is refused unless both of these hold:

- `confirm` is the boolean `true`. The model sets it only after the user confirmed the undo. Otherwise the reason is `confirmation_required`.
- `revision` is the session's current revision. `open_session`, `apply_preview`, `list_diagnostics` and `undo_last` return it. Otherwise the reason is `stale_revision`, so a repeated call, or a change made in the page, cannot undo the wrong batch.

With no applied batch the reason is `nothing_to_undo`. The result has the new `revision` and `undone.operations`, the calls of the batch that was undone. Redo is in the page; there is no redo tool.

### Export

`export_world` returns the normalized YAML as `yaml_text`, under the same gate as **Export** in the page: only when the diagnostics have no hard error. A refusal has reason `export_refused` and lists the blocking errors in `errors`. The tool writes no file and does not change the draft; an export is not a save.

### Resources

| URI | Content |
|---|---|
| `payments-mogul://brief` | The text of `docs/spec/102-world-builder-learning-path.md` |
| `payments-mogul://operations` | The operation catalog of the open session, or the blank catalog when no session is open |
| `payments-mogul://session/{session_id}/summary` | The same summary `get_world_summary` returns |

### Prompts

| Prompt | Purpose |
|---|---|
| `design_world` | Start from the brief, read the summary, propose operations, report route mismatches, companion fixes, offers and withheld fixes, wait for confirm |
| `add_party` | Create one kit party and name any missing money facts. Argument: `kind` |
| `fee_from_document` | The local fee-document workflow of chapter `99`. Its tools arrive with a later delivery |

No resource or prompt contains a rate or a file from a local vault.

### Check a host

`tests/test_world_builder_mcp.py` drives the server with raw JSON-RPC and with the official MCP Python SDK client. `tools/wb_mcp_node_host_check.mjs` drives it with the official TypeScript SDK client. That SDK is not a dependency of this repository. Install it in a scratch directory and run the script from there:

```text
mkdir /tmp/wb-mcp-host && cd /tmp/wb-mcp-host
npm init -y && npm install @modelcontextprotocol/sdk
node /path/to/payments-mogul/tools/wb_mcp_node_host_check.mjs
```
