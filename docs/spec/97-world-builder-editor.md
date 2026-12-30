# World Builder editor

**Status:** Ready. Binding with accepted ADR-0012.
**Binding level:** Product and contract spec for World Builder `v0.5_editor`. Simulation behavior stays in chapters `31`, `33`, `40`, and `50`.

## Purpose

Specify how World Builder creates and modifies a world config. Chapter `74` remains the contract for load, validate, normalize, visualize, and export. This chapter adds the edit document, the operation catalog, kits, rename and guided delete, saved drafts, structured inspect widgets, and the design assistant.

**Cross-references:** World Builder viewer **`74`**; config **`40`**; validation **`50`**; agents **`31`**; pipeline **`33`**; ADR-0008 money storage; ADR-0012; MCP **`101`**; learning path **`102`**.

---

## Problem

`v0_viewer` shows a world. It does not change one. Hand-editing YAML cannot keep the current validation set consistent across a large change: a new issuer needs a profile, role bindings, claims, a correspondent, customer-funds cash, a funding rail, and Pop links, and each of those has its own error code.

---

## Scope

### In scope for `v0.5_editor`

- An in-memory draft document, opened from a file, a shipped template, a blank `v3_runtime` skeleton, or a saved local draft.
- Named create, modify, rename, clone, and delete operations for every authorable section of chapter `40` that the current loader accepts.
- Kits that create a usable party in one confirmed batch.
- Preview, confirm, undo, and redo.
- Save and reopen of a draft, including a draft that still has hard errors.
- Structured inspect and edit widgets for the selected party. The raw analysis payload is a collapsed secondary view.
- Forms and graph actions that call those operations.
- Guided delete when references remain: cancel, rebind, remove dependents, or cascade.
- Diagnostics that stay live after every confirmed batch.
- Export of a loader-accepted document, as `74` already requires.
- An MCP server and an optional in-app assistant, both limited to the same operations.
- Local fee-document tools, specified in `99`, that turn a confidential processor or MCBS document into a fee template and then into the fee operations of this chapter.

### Non-goals

- Changing simulation rules, validation codes, or the YAML contract.
- Writing the simulation server's config, or reloading a running world.
- Multi-user editing.
- A second validator in the UI or in the assistant.
- Procedural generation of a whole market. The assistant guides authoring; it does not replace the operation catalog.
- Interchange, merchant discount, and fee formulas that chapter `21` has not yet made runtime-binding. `formula_ref` may be authored as a string the schema already accepts; the editor does not invent formula semantics.
- ADR-0010 cohort vintages. Those fields are not in the loader yet.

---

## Document model

- The service holds one draft per editor session: the current YAML text, the parsed object when parse succeeds, the latest validation report, and the latest analysis graph.
- Operations apply to the parsed object. The service then serializes, normalizes for preview, and validates with the same loader path as `POST /validate`.
- A draft that fails hard validation stays open. The graph shows the parseable structure, as `74` already requires. Export is refused until `valid` is true.
- Save writes the current document, including an invalid draft, to a local draft file. Default directory is outside the repository, for example `~/.payments-mogul/world-builder/drafts/`. Reopen restores that draft, its diagnostics, and undo history when the save included it. Closing the process with unsaved changes asks the author to save, discard, or cancel.
- Git ignores a drafts directory if one is created inside the tree by mistake. A saved draft is not an export.
- Unknown keys the loader rejects stay rejected. The editor does not keep a parallel schema.
- `MAL` is not created. Every world has it. The editor may rename it through `world.mal`.
- Built-in containers `pop_cash` and the `MAL` sink are not authored.

### Session API

The viewer endpoints of `74` stay. The editor adds:

| Endpoint | Role |
|---|---|
| `POST /session/open` | Open a draft from YAML, from a named template (`blank_v3`, `prototype_v3_runtime_example`, `v3_pipeline_full`), from a saved draft id, or from an empty session. Returns `session_id`, the document, validation, and analysis. |
| `GET /session/{id}` | Current document, validation, analysis, undo depth, dirty flag. |
| `POST /session/{id}/preview` | Apply a list of operations to a copy. Returns the proposed document, validation, analysis, and a field-level diff. The session document is unchanged. |
| `POST /session/{id}/apply` | Apply a previously previewed batch, identified by `preview_id`. Rejects a stale preview. |
| `POST /session/{id}/undo` | Restore the document before the last applied batch. |
| `POST /session/{id}/redo` | Reapply the last undone batch. |
| `GET /session/{id}/operations` | The operation catalog: name, arguments, required companions, and the validation codes the operation is written to satisfy. |
| `POST /session/{id}/save` | Write the current draft, valid or not, to the local drafts directory. Returns `draft_id` and path. |
| `GET /drafts` | Saved drafts: id, label, saved-at, valid flag. |
| `POST /session/{id}/export` | Normalized YAML, refused when validation has any hard error. |

An operation the catalog does not name is rejected. A batch is atomic: if any operation in the batch cannot be applied to the object, the preview fails and the draft is unchanged. Validation errors after a successful object edit do not roll the preview back; they are returned so the author can see what the batch still leaves open. Confirming a batch whose preview still has hard errors is allowed, because a draft may be invalid. Exporting it is not.

---

## Operation catalog

Each operation below is mandatory for `v0.5_editor`. Argument names match chapter `40`. Money fields accept a scalar in `money.default_currency` or a `{amount, currency}` object, as the loader already does. The editor writes the form the current document already uses.

An operation that creates an entity requires a stable id that is unused in the document. The service does not invent a vendor, product, or Pop id unless the caller asks for a suggested id; a suggestion is returned by `GET /session/{id}/operations` helpers and is never applied until preview.

### Document and scenario

| Operation | Creates or changes |
|---|---|
| `set_scenario` | `scenario.id` (must stay `prototype_vendor_pop_v1`), `seed`, `market_id`, `start_date` |
| `set_simulation` | tick pacing, intake window, history depths, rounding, `amount_scale_dp`. `agent_method_order` stays `["Onboard", "Transact"]`. `agent_iteration_policy` stays `stable_sorted_ids`. |
| `set_control_defaults` | `accepting_onboard`, `accepting_transact` |
| `set_money` | `money.default_currency`, `amount_rounding_mode`, `enforce_money_object` |
| `set_currency_catalog` | catalog source path and format, local overrides flag |
| `set_fx` | local file source, Frankfurter sources, `source_policy`, `source_refs` |
| `set_mal` | `world.mal.mal_id`, `world.mal.mal_label` |

### Calendars and regions

| Operation | Creates or changes |
|---|---|
| `create_calendar` / `update_calendar` / `delete_calendar` | `calendar_id`, weekend profile, holiday sources, policy, non-working overrides. Delete follows §Delete. |
| `create_region` / `update_region` / `delete_region` | `region_id`, `calendar_id`, label. Delete follows §Delete. |
| `set_vendor_region` / `set_pop_region` | `region_id` on that entity |

Calendar runtime stays deferred. The editor still authors the fields the loader validates.

### Vendors and products

A vendor must keep at least one product (`E_WORLD_MISSING_VENDOR`). `create_vendor` therefore takes the vendor fields and the first product. `delete_product` is refused when it would leave the vendor with no product.

| Operation | Creates or changes |
|---|---|
| `create_vendor` | `vendor_id`, `vendor_label`, `operational`, optional `region_id`, and one product |
| `update_vendor` | label, `operational`, `region_id` |
| `delete_vendor` | Removes the vendor and its products. Follows §Delete while a Pop link, a role binding, a custodian reference, or a deposit opening row names the vendor or one of its products. |
| `clone_vendor` | Copies the vendor and its products under new ids. Role bindings that pointed at the source products are rewritten to the copies. Bindings that pointed outside the vendor stay pointed outside. |
| `create_product` | Adds a product to an existing vendor. Required fields depend on `product_class` (see class rules below). |
| `update_product` | label, friction, class-specific fields listed below |
| `delete_product` | Follows §Delete while a link, binding, claim opening, or custodian reference names it. |
| `clone_product` | Copies the product onto the same or another vendor under a new `product_id`, and rewrites `self_product` when that role named the source. |
| `bind_pipeline_profile` | `pipeline_profile_id` |
| `set_role_binding` | One `entity_roles` entry: role name and exactly one selector (`agent_id`, `product_id`, or `local`) |
| `clear_role_binding` | Removes one role |
| `set_default_product_role` | `default_product_role` |
| `set_container_opening` | One `value_container_balances[]` row: `container_ref`, `opening_amount`, `currency`. Refused for a context-scoped container. |
| `clear_container_opening` | Removes that row |
| `set_product_claim` | One `claims[]` entry: `claim_ref`, `custodian_role` |
| `set_settlement_claim_ref` / `set_fee_claim_ref` | `{custodian_role, claim_ref}` matching `claims[]` |
| `set_deposit_opening` | One `deposit_opening_balances[]` row on a `CustodianProduct`: `holder_id`, `claim_ref`, `opening_amount`, `currency` |
| `clear_deposit_opening` | Removes that row |

Class rules the create and update operations enforce before the loader runs, so the form can say what is missing:

| `product_class` | Required on the product |
|---|---|
| `GenericProduct` | id, label. Pipeline binding when the world has a pipeline. |
| `RetailPayment-Card-Prepaid` | friction ranges when the author sets them; `balance_container_ref` when the instrument holds balances; `funding_rail_product` when a balance container is set; `correspondent_product`, `claims[]`, `settlement_claim_ref`, `fee_claim_ref` under ADR-0008 |
| `SinkProduct` | pipeline binding when the world has a pipeline |
| `SinkChannelProduct` | `accepted_instrument_classes`, `message_pattern`, `served_needs`, `coding_table` with `default`. `dual_message` also requires `capture_delay_days`. |
| `CustodianProduct` | pipeline binding; exactly one context-scoped deposit container on the profile; a cash container; `deposit_opening_balances` only on this class |

`create_product` for a class that needs a profile either takes an existing `pipeline_profile_id` or is refused until the profile exists. Kits create the profile and the product together.

### Pops

| Operation | Creates or changes |
|---|---|
| `create_pop` | `pop_id`, label, `pop_count`, `daily_onboard`, `daily_active`, `daily_transact_amount`, `refund_to_purchase_ratio`, `own_funds`, a non-empty `spending_needs` list whose shares sum to 1, optional `region_id`. `product_links` may start empty only when the author will add them before export; a world with no Pop is `E_WORLD_MISSING_POP`. |
| `update_pop` | label, counts, rates, spend amount, refund ratio, region |
| `delete_pop` | Follows §Delete while a custodian opening row names the Pop. |
| `clone_pop` | Copies the Pop under a new `pop_id`, including links, needs, and own funds. Does not copy a custodian opening row; the author sets the new opening with `set_deposit_opening`, and the kit `bank_pop` does both. |
| `set_own_funds` | `opening_amount`, `daily_income`, optional `custodian_product`, `cash_share`, `claim_ref` |
| `bind_pop_custodian` | Sets `custodian_product` and requires `cash_share`. When `cash_share` is below 1, the same batch must include the matching `set_deposit_opening` on that custodian, amount `(1 - cash_share) × opening_amount × pop_count`. |
| `unbind_pop_custodian` | Clears the custodian, sets `cash_share` to 1, and clears the Pop's opening row when one exists. |
| `create_spending_need` / `update_spending_need` / `delete_spending_need` | geography, category, presence, share, `avg_ticket`. After the batch, shares must sum to 1. |
| `create_product_link` / `update_product_link` / `delete_product_link` | instrument `(vendor_id, product_id)`, `known`, `onboarded_count`, `load_target_amount`, `loads_per_month`, `withdraws_per_month`, `opening_balance`, `daily_attrition` |
| `create_channel_link` / `update_channel_link` / `delete_channel_link` | channel `(vendor_id, product_id)`, `known`, `spend_share`. The sum of one Pop's `spend_share` stays at most 1. |

`daily_load`, `daily_withdraw`, and `daily_transact_count` are retired. The editor does not offer them.

### Pipeline profiles

| Operation | Creates or changes |
|---|---|
| `create_pipeline` | Adds the `pipeline` section with `pipeline_schema_version` `v3_runtime` when the document has none |
| `create_profile` / `clone_profile` / `delete_profile` | `pipeline_profile_id` and empty rule lists, or a copy. Delete follows §Delete while a product binds the profile. |
| `rename_profile` | Rewrites every product `pipeline_profile_id` |
| `add_intent` / `update_intent` / `delete_intent` | `intent_id` and its destinations |
| `add_destination` / `update_destination` / `delete_destination` | `destination_role`, `outgoing_intent_id`, value-date policy and offset, `amount_basis`, `currency_mode`, `routing_completion_mode` |
| `add_ledger` / `update_ledger` / `delete_ledger` | `ledger_ref`, `path_pattern`, optional `normal_side` |
| `add_posting_rule` / `update_posting_rule` / `delete_posting_rule` | trigger, source and destination ledger refs, amount basis, value date |
| `add_container` / `update_container` / `delete_container` | `container_ref`, `path_pattern` |
| `add_asset_transfer` / `update_asset_transfer` / `delete_asset_transfer` | trigger; each side exactly one of a container ref or a claim end; amount basis; value date |
| `add_fee_sequence` / `delete_fee_sequence` | `sequence_id` |
| `add_fee` / `update_fee` / `delete_fee` | fee id, triggers, beneficiary and payer roles, product role, date policies, drivers, optional non-payment sequence |
| `add_settlement_demand_sequence` / `delete_settlement_demand_sequence` | `sequence_id` |
| `add_settlement_demand` / `update_settlement_demand` / `delete_settlement_demand` | demand id, triggers, creditor and debtor roles, dates, `netting`, drivers, optional non-payment sequence |
| `add_payment_policy` / `update_payment_policy` / `delete_payment_policy` | category `fee` or `settlement_demand`; exactly one of `source_container_ref` or `source_claim`; autopay, hold, grace, non-payable |
| `add_ledger_map` / `update_ledger_map` / `delete_ledger_map` | ledger ref; exactly one of `container_ref` or a claim (`custodian_role` and `claim_ref`); `mapping_mode` |
| `add_non_payment_step` / `update_non_payment_step` / `delete_non_payment_step` | step on one fee or one demand: `warning`, `penalty`, or `disable_tx`, with the fields ADR-0007 requires |

A destination `outgoing_intent_id` may not be a reserved channel message id or a Pop-emitted root id. A synchronous destination uses `same_day`.

### Pricing

Pricing in the current contract is the fee and settlement-demand drivers, plus the non-payment terms on those contracts. The editor treats them as first-class modify actions:

| Operation | Changes |
|---|---|
| `set_fee_price` | `count_cost`, `amount_percentage`, and/or `formula_ref` on one fee. At least one driver remains. |
| `set_demand_price` | the same drivers on one settlement demand |
| `set_fee_parties` | `beneficiary_role`, `payer_role`, `beneficiary_product_role` |
| `set_demand_parties` | `creditor_role`, `debtor_role` |
| `set_demand_netting` | `netting` |
| `set_payment_terms` | issue date, due date, settlement date, and `settlement_trigger_event` on a fee or demand |
| `set_non_payment_sequence` | replaces the sequence on one fee or demand |

The shipped default world's late-payment terms are ordinary authored sequences. The editor can add, change, or remove them. It does not hardcode those amounts.

### Rename

| Operation | Rewrites |
|---|---|
| `rename_vendor` | `vendor_id` on the vendor, every product link, channel link, role selector `agent_id`, and Pop `custodian_product.vendor_id` |
| `rename_product` | `product_id` on the product, links, role selectors, `custodian_product.product_id`, and `deposit_opening_balances[].holder_id` when the holder is that product |
| `rename_pop` | `pop_id` and every deposit opening `holder_id` that named the Pop |
| `rename_fee` / `rename_demand` | the id and every `trigger_ids` / `trigger_id` that named it, including a later demand, posting, or transfer |
| `rename_ledger` / `rename_container` | the ref and every rule, map, opening row, and `balance_container_ref` that named it |

A rename that would collide with an existing id is refused.

### Delete

A delete operation takes `on_reference`, default `refuse`.

| `on_reference` | What the preview does |
|---|---|
| `refuse` | If any reference remains, the preview fails and lists every reference. Nothing is removed. |
| `rebind` | Requires `rebind_map`: each remaining reference is pointed at another valid target of the same kind. A missing or invalid target fails the preview. |
| `remove_dependents` | Removes the dependent links, openings, and bindings that name the target, then deletes the target. Parties that can stand without those dependents stay. |
| `cascade` | Also deletes dependents that cannot stand without the target, for example a product when its last remaining use is the deleted profile, or a vendor's products when the vendor is deleted. The preview lists every entity the cascade will remove. |

The author chooses the path in the UI. The assistant may propose a path. Confirm applies the previewed batch. A silent delete of referenced entities is refused. `delete_product` that would leave a vendor with no product is refused unless the same batch adds another product or deletes the vendor.

---

## Kits

A kit is a named batch of primitive operations. Preview shows the expanded batch. The author confirms the batch as a whole.

| Kit | What it authors |
|---|---|
| `kit_custodian_bank` | Vendor, `CustodianProduct`, custodian profile (cash container, one `{ctx.holder}` deposit container, payment policies sourced from cash, `Load` forwarded as `Load-Funding` to `ctx.instrument.funding_rail_product`), cash opening, role bindings `self_agent` and `self_product` |
| `kit_prepaid_issuer` | Vendor, prepaid product, issuer profile (customer-funds ledger and container with `{ctx.holder}`, `customer_funds_cash_container`, settlement and fee claims, load and withdraw demands and postings, spend and refund postings), `funding_rail_product`, `correspondent_product`, opening customer-funds cash |
| `kit_funding_rail` | Vendor, sink product, rail profile (`Load`, `Load-Funding`, `Withdraw-Payout`, `sd_load_pop_to_rail` with debtor `load_payer` or `ctx.pop` as the world requires, `sd_withdraw_rail_to_pop`, `netting` false, fee receipt policy) |
| `kit_path_sink` | Vendor, sink product, and a profile that forwards the named incoming intents to a named destination role. Used for acquirer, scheme, and processor. |
| `kit_channel` | Vendor, `SinkChannelProduct`, acceptance, message pattern, served needs, coding table, channel profile with the message ids that pattern requires |
| `kit_four_party_card_path` | Channel, acquirer, scheme, and processor kits, wired so a card `Spend` reaches `ctx.instrument` |
| `kit_bank_pop` | Pop own funds bound to a custodian, `cash_share`, and the custodian opening row |
| `kit_attach_instrument` | Product link from a Pop to an instrument, with load target, cadence, opening balance, and attrition |
| `kit_attach_channel` | Channel link from a Pop to a channel, with `spend_share` |

Kit defaults are suggestions shown in the preview. They are not engine constants. The shipped default world is a template the author may open; a kit does not copy its ids.

A kit that moves or opens money names, in the preview:

- the profile and field,
- the holder,
- the opening amount,
- the payment source,
- the runtime resolution already defined by ADR-0005 and ADR-0008.

If the author omits one of those, the kit preview fails and names the missing fact. The kit does not pick a container by its name.

### Money facts the editor must be able to name

This chapter adds no money movement. The table is the authoring map for amounts the operations write.

| Amount | Profile and field | Holder | Opening | Payment source | Runtime resolution |
|---|---|---|---|---|---|
| Pop cash | built-in `pop_cash`; authored as `own_funds.opening_amount` and `cash_share` | the Pop | `cash_share × opening_amount × pop_count` | the Pop's cash | income split; `Load` remainder; `MAL` |
| Pop bank claim | custodian `deposit_opening_balances[]` | `pop_id`, `own_funds.claim_ref` | `(1 - cash_share) × opening_amount × pop_count` when `cash_share` < 1 | the custodian cash behind that row | claim first, then cash |
| Instrument opening balance | `product_links[].opening_balance` | the Pop, on the instrument | the link amount | issuer `customer_funds_cash_container` | already settled; `E_OPENING_CASH_SHORT` if cash is short |
| Issuer customer-funds cash | issuer `value_container_balances` for `customer_funds_cash_container` | the issuer product | at least the sum of link opening balances | that cash container | backs customer-funds claims |
| Issuer settlement claim | custodian opening row; product `settlement_claim_ref` | issuer `product_id` | authored opening | correspondent cash | settlement payments and spend transfers |
| Issuer fee claim | custodian opening row; product `fee_claim_ref` | issuer `product_id` | authored opening | correspondent cash | fee payments |
| Custodian cash | custodian cash container opening | the custodian product | at least the sum of deposit openings | that cash container | `E_CUSTODIAN_CASH_SHORT` |
| Path-sink or rail vault | that product's container opening | the product | authored opening | the container named by its payment policy | existing settlement rules |
| Load | rail `sd_load_pop_to_rail` | debtor `load_payer` or `ctx.pop` | none at authoring; amount comes from the accepted Load | Pop claim and/or cash | ADR-0008 |
| Withdraw | issuer `sd_withdraw_issuer_to_rail`, then rail `sd_withdraw_rail_to_pop` | the Pop | none | issuer settlement path, then rail | ADR-0008 decisions 93–95 |
| Fee | fee contract drivers | creditor product | none | creditor receipt: claim or payment policy | invoice, then autopay or operator pay |
| MAL absorption | built-in `sd_mal_absorb` | the Pop | none | Pop own funds | not authored |

---

## Editor UI

The viewer of `74` stays. The editor adds:

- **New world**, **Open**, **Save draft**, **Reopen draft**, **Export**.
- A mode switch: Inspect and Edit.
- In both modes, the details pane shows labeled fields for the selected vendor, product, Pop, link, profile, fee, demand, container, or ledger. The current raw `attrs` JSON dump is not the main content. A collapsed **Raw analysis payload** view may still show `attrs`.
- In Inspect, those fields are read-only. A kit catalogue names each kit and the party shape it creates, so a prepaid issuer, custodian, channel, or rail is recognisable on the graph.
- In Edit, the same pane is a form. Saving the form previews one operation or a small batch.
- Graph actions: add vendor, add product, add Pop, connect a product link, connect a channel link, bind a role. Each action opens the form for that operation.
- A kit menu for the kits above.
- A delete dialog that lists remaining references and offers cancel, rebind, remove dependents, and cascade. The chosen path is previewed before confirm.
- A diagnostics list that updates after every preview and every confirm. Selecting a diagnostic still focuses the graph, and in Edit it also opens the form field the diagnostic names when the location is known.
- Undo and redo.
- A draft banner when the document has hard errors: the world can be edited, saved, and visualized, and it cannot be exported.
- An Assistant panel, described below.

The UI calls the session API. It does not apply validation rules of its own beyond required-field hints that match the class table.

---

## Design assistant

### What the user asked for

The user wants to describe a world in ordinary language and have a model guide the completion, using credentials the user supplies. The owner also named a fee use case: supply a processor contract or billing sample, or an MCBS manual, and ask for that agent's fee schedule. That flow is specified in `99`. The documents stay in a local vault. The assistant calls parser and catalogue tools. It does not treat a pasted PDF as the schedule.

### Recommended integration

Two surfaces, one operation catalog.

**1. MCP server (primary, including "talk to the model I already use").**

World Builder runs a local MCP server beside the editor service. The tools are:

- read: `get_world_summary`, `get_entity`, `list_diagnostics`, `list_operations`, `explain_diagnostic`
- draft: `save_draft`, `list_drafts`
- propose: `preview_operations`
- commit: `apply_preview`, only with a confirmation token the editor UI issued, or with an explicit `confirm: true` that the MCP client is configured to require from the user
- learning: MCP resources and prompts, including the brief in `102`
- fee documents, after chapter `99`: `ingest_local_document`, `list_catalogues`, `search_catalogue`, `get_catalogue_entry`, `link_billing_extract`, `propose_fee_template`, `preview_fee_template_import`

The user adds that MCP server to Cursor, Claude Code, Claude Desktop, or another MCP host. The user talks to the model in that host. The model calls World Builder tools. The user's existing client login is the credential. World Builder does not see that credential. The host may attach other MCP servers in the same session. The interoperability contract is `101-world-builder-mcp.md`.

This is the right reading of "connecting to your MCP". MCP is how a model client calls tools. World Builder should be the tool server. The model stays in the client the user already pays for.

**2. In-app assistant with bring-your-own key (standalone page).**

When no MCP client is in use, the Assistant panel asks for:

- provider kind: `openai_compatible` in the first delivery,
- base URL,
- API key,
- model name.

The World Builder process calls that endpoint. The key lives in process memory for the session. Clearing the session, closing the process, or pressing Disconnect drops it. The key is never written to the world file, the export, application logs, or `localStorage`.

The first delivery uses one OpenAI-compatible adapter because several providers accept that shape with a user key and a base URL. A later adapter may add another provider. The operation catalog does not change.

### Assistant rules

- The assistant receives the world summary, the catalog, and the diagnostics. It may request one entity in full.
- It proposes operations. It does not return a replacement YAML document as the edit.
- A proposal is previewed. The user confirms in World Builder. An MCP client that auto-applies without confirmation is outside the supported setup; the server still validates, and the editor still records the batch for undo.
- When the user asks for a party that moves money, the assistant asks for any missing fact in the money table before it proposes the kit.
- The assistant cites validation codes from the preview. It does not declare a world valid on its own.
- The assistant does not invent a vendor id as a rule of the world. Ids it suggests are ordinary authored ids.
- No project telemetry sends the world or the key to a service the user did not configure.

### What not to do

- Do not embed one vendor SDK as the only path.
- Do not let the model call `POST /validate` and then write YAML around it.
- Do not put the API key in the browser page's persistent storage.
- Do not send the full YAML on every turn when the summary and the named entity are enough. The summary includes ids, classes, links, profiles, fees, demands, opening amounts, and diagnostics.

---

## Acceptance criteria (`v0.5_editor`)

1. A blank `v3_runtime` skeleton can be opened, and `create_vendor` plus `create_pop` can be previewed.
2. Every operation in the catalog can be previewed on `configs/prototype_v3_runtime_example.yaml` or refused with a named reason.
3. `kit_prepaid_issuer`, `kit_custodian_bank`, `kit_funding_rail`, `kit_channel`, and `kit_bank_pop`, applied to a skeleton that already has the parties those kits depend on, produce a document the loader accepts after the matching links and openings are set.
4. Preview of a batch that omits a Pop claim opening row returns `E_POP_CLAIM_OPENING_INVALID` or the kit's missing-fact refusal, and the session document is unchanged.
5. Confirming a preview updates the graph. Undo restores the previous graph and YAML.
6. `rename_product` on an instrument updates Pop links, role bindings, and custodian opening `holder_id` rows that named it.
7. `delete_product` with default `on_reference` is refused while a Pop link names the product, and the refusal lists that link. The same delete previewed with `remove_dependents` lists the link it will remove. Confirm applies that batch. Undo restores the product and the link.
8. Export is refused while any hard error remains, and succeeds after the author closes those errors. The exported YAML loads in the simulation loader.
9. The UI never reports a world valid when `POST /validate` does not.
10. The MCP tools can read the open session, preview a batch, and apply it only after confirmation. An unconfirmed apply is refused.
11. The in-app assistant, given a configured key, can propose `set_fee_price` on an existing fee. The proposal appears as a preview. The key does not appear in the exported YAML or in the service log.
12. Disconnecting the assistant drops the key from the process.
13. `v0_viewer` load, validate, visualize, and export still work on a document the editor did not change.
14. No simulation outcome changes. The editor writes config the current loader already accepts.
15. An invalid draft can be saved and reopened. The reopened session shows the same hard errors. Export of that draft is still refused.
16. Closing a dirty session asks to save, discard, or cancel.
17. Selecting a product, Pop, fee, or profile in Inspect shows labeled fields. The raw `attrs` JSON is not the main content of the pane.
18. Inspect shows the kit catalogue. Applying a kit remains an Edit action.
19. A delete with `rebind` that names a missing target fails preview and leaves the session unchanged.
20. MCP `resources/list` includes `payments-mogul://brief`, and that resource is the text of `102`.

---

## Delivery order

1. Session, preview, apply, undo, save, reopen, export gate.
2. Primitive operations for scenario, world parties, links, money, and MAL.
3. Pipeline, pricing, and non-payment operations.
4. Rename, clone, guided delete, and kits.
5. Structured inspect widgets, editor forms, and delete dialog on the existing graph.
6. MCP server, including resources and prompts from `101` and `102`.
7. In-app assistant with the OpenAI-compatible adapter.
8. Local fee-document tools of chapter `99`, after `add_fee` and `set_fee_price` exist.

Each step keeps `v0_viewer` working. The assistant steps may ship after the editor if the owner wants the forms first.

---

## Deferred

- Upload of a finished world to the simulation server (`v1.0_integrated`).
- Multi-user drafts.
- A formula editor for `formula_ref`.
- Calendar-driven runtime.
- ADR-0010 cohort fields.
- Assistant adapters beyond OpenAI-compatible, until the owner asks for a named provider.
