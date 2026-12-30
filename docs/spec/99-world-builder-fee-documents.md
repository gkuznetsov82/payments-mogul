# World Builder fee documents

**Status:** Draft. Binding after ADR-0012 is accepted.
**Binding level:** Product and contract spec for local fee-document tools used by World Builder. Simulation fee runtime stays in chapters `21`, `33`, and `40`.

## Purpose

Specify the tools that parse confidential pricing documents on a local World Builder instance and reflect them as fee schedules in World Builder terms.

The owner named the use case on 2026-12-29:

- Give the assistant a processor contract or billing sample, and ask it to turn that into the fee schedule of that processor agent.
- Give the assistant a Mastercard MCBS manual or pricing guide, or an IRF manual, and ask it to generate scheme fees or interchange pricing.

Those documents are confidential. They stay on the local instance. They do not enter the public repository. The product ships the tools. The user who holds the documents supplies the files.

**Cross-references:** editor **`97`**; ADR-0012; config fees **`40`**; fee economics **`21`**; pipeline **`33`**. The 2026-12-22 MCBS ideation note is not a contract. This chapter promotes the parts the owner asked for.

---

## Problem

A scheme pricing guide, an interchange manual, and a processor bill are long, regular, and confidential. Pasting them into a chat and asking for YAML skips both the parser and the fee contract. The model can invent a rate, drop a tier, or write a driver the runtime does not execute. The files also cannot be committed so that every clone of the repository holds them.

---

## Scope

### In scope

- A local vault for source documents, catalogues, billing profiles, and fee templates.
- Parser adapters for the document families named below.
- A scheme-neutral catalogue schema, so a later Visa adapter can write the same shape.
- Linking a billing extract to a catalogue, when the user has both.
- A fee template in World Builder terms: runnable lines and parked lines.
- Import of a template into the open world through the editor preview path.
- MCP and in-app assistant tools that call these steps. The model does not parse the PDF itself.
- Synthetic fixtures for tests. No real rates.

### Non-goals

- Shipping any real MCBS, IRF, Visa, or processor document or rate.
- Changing fee runtime in this chapter. Tiers, period minima, IRF filters, and interchange settlement stay with `21` and `40` until those chapters make them binding.
- OCR of a scan with no text layer, in the first delivery. The tool reports that the document has no usable text.
- Sending a confidential file to a hosted model by default.
- A public catalogue of scheme prices.

---

## Local vault

- Default vault path is outside the repository, under the user's home directory, for example `~/.payments-mogul/world-builder/vault/`. The editor may be pointed at another local directory.
- The vault holds `sources/`, `catalogues/`, `billing/`, and `templates/`.
- World Builder never copies a vault file into the git working tree.
- `.gitignore` excludes a vault directory if one is created inside the tree by mistake.
- Logs record document family, edition, page count, and catalogue id. They do not record rates, event descriptions, ICA numbers, invoice numbers, or explanatory text.
- Export of a world YAML may contain rates the user confirmed into that world. That YAML is the user's file. World Builder does not publish it.

---

## Document families

Each family has one adapter. An unknown family is refused. The user may still attach the file for the assistant to discuss, but no catalogue is written until an adapter exists.

| Family id | Typical source | What the adapter extracts |
|---|---|---|
| `mcbs_pricing_guide` | Mastercard MCBS pricing guide, machine-generated PDF with a text layer | Edition, country, service id, event id, name, description, rate basis, flat rate rows, tier tables, minimum or maximum charge, tier event id, page |
| `mcbs_billing_extract` | Raw delimited MCBS billing export | Event id, service code, UOM, quantity, amount, rate, charge, currency, cycle dates. Free-text explanatory columns are stored locally and omitted from templates. |
| `irf_manual` | Interchange reimbursement fee manual | Program or product, geography, presence, MCC or MCC group, rate, fixed amount, caps, effective dates, as the manual's tables state them |
| `processor_contract` | Processor pricing schedule or contract exhibit | Fee name, payer, payee, basis (count, amount, periodic), rate, currency, billing cadence |
| `processor_billing_sample` | Processor invoice or billing sample | The same fields as the contract, plus observed quantity, volume, and charge |

The MCBS pricing-guide adapter is specified against the public structure of that document family: text layer, service sections, event entries, flat rate tables, and tier tables. It does not depend on a real event id or a real rate. A narrative MCBS manual that is not the pricing guide is a separate family and is refused until its own adapter is specified.

The IRF adapter is specified against table structure: dimensions and rates. It does not assume one scheme's column names. The adapter records the column map it used.

A processor contract that is prose rather than a table is parsed into candidate lines with a confidence mark. Low-confidence lines stay unmapped until the user confirms them.

---

## Catalogue

A catalogue is local JSON, keyed by family, scheme or processor, country or program, edition, and source hash.

Each entry carries:

- stable local `entry_id`
- source family, edition, page
- external code when the document has one (event id, IRF program code, processor fee name)
- name and description
- rate basis: `quantity`, `amount`, `periodic`, `tiered`, `variable`, or `unknown`
- rate rows, each with the dimensions the source stated and either a currency amount, a percentage, or `variable`
- tier tables when present: kind label as printed, scope, ending value, rate
- minimum and maximum charge when stated
- parse status: `parsed`, `partial`, or `unparsed`

The catalogue is the object the assistant reads. `get_catalogue_entry` returns one entry. `search_catalogue` returns matching entries. Neither returns the source PDF.

---

## Billing link

When the user loads a billing extract and a catalogue for the same scheme and country:

- Each billing line is linked to a catalogue entry by external code, and by the dimension the billing description names when one code has several rate rows.
- A tier event id is resolved through the catalogue's tier index. A tier id shared by several base events is marked `ambiguous`.
- A code absent from the catalogue is marked `unresolved`.
- The billing profile records observed quantity or volume, charge, and share of billed cost. It does not replace the catalogue schedule. A billed blended rate is not treated as the contract rate.

The coverage report lists linked, ambiguous, and unresolved lines, and the share of billed cost each group represents.

---

## Fee template

A template is a local World Builder fragment. It is not a world file.

Each line carries:

- `line_id`
- source `entry_id` and external code
- target role slot: `scheme_product`, `processor_product`, `issuer_product`, or `acquirer_product`
- proposed `fee_id`
- proposed parties: beneficiary role, payer role, and product role when the target vendor has more than one product
- proposed triggers, as slots such as `purchase_clearing` rather than one world's intent ids
- proposed drivers the current runtime can execute: `count_cost`, `amount_percentage`, or both
- proposed date policies, using tokens chapter `40` already allows
- `status`: `runnable` or `parked`
- when parked, `park_reason`: `tiered`, `periodic_trigger`, `filter_required`, `missing_party`, `variable_rate`, `unparsed`, or `user_held`

### What can be runnable today

The current fee runtime executes `count_cost` times count and `amount_percentage` of amount, on a fee triggered by an intent id or an earlier fee. A catalogue line is `runnable` only when all of these hold:

- the rate is a single quantity rate or a single amount rate for the dimensions the user selected,
- the trigger slot can be bound to an intent the open world already has,
- the parties resolve to roles the target product binds,
- no tier, period minimum, or MCC filter is required to state the price.

A domestic purchase assessment billed as a percent of amount, triggered by the scheme's purchase clearing intent, is the kind of line that can be runnable. A tiered event, a weekly card-count fee, or an IRF rate that depends on MCC is parked until the runtime can execute that driver.

### Interchange

Interchange is a fee. The fee engine already computes `count_cost` and `amount_percentage` and can name any resolved creditor and debtor. Chapter `21` still has to finish the interchange taxonomy, caps, and pass-through rules. That unfinished chapter does not stop a single selected IRF rate from running as a fee.

A purchase IRF line is runnable when the user has selected one rate, and when the open world can name:

- creditor: the issuer instrument, which must already have a fee receipt,
- debtor: the acquirer product, which must already have a fee payment source,
- trigger: the clearing intent on the profile that authors the fee,
- profile: the scheme profile, or the issuer profile, as the author chooses. The scheme sets the rate. The scheme is the creditor of its own assessment fees. It is the creditor of interchange only when the world authors the scheme as a pass-through party.

The shipped default world does not yet bind those interchange parties or give the acquirer a fee payment source. Import of a runnable IRF line therefore previews the fee and any missing role binding. If the acquirer has no fee payment source, or the issuer has no fee receipt, the line is `parked` with reason `missing_party`, and the preview names the missing receipt or payment source. Import does not invent a container.

An IRF row whose rate depends on MCC, product, geography, or presence is `parked` with reason `filter_required`. The channel already writes `mcc` on the intent. The fee executor does not read `filter`, and it does not select a rate from `mcc`.

Refund interchange, and any line whose creditor and debtor reverse, is runnable only when the template states that direction explicitly. The runtime does not infer a reversal from the words "interchange".

### Scheme fees and processor fees

A scheme or processor line that is runnable is imported as `add_fee` on the bound product's profile, or `set_fee_price` when that `fee_id` already exists. The fee's payment source is the creditor receipt the product already declares: its fee claim or its fee payment policy. Import does not invent a container. If the creditor has no receipt, preview returns `E_CREDITOR_RECEIPT_MISSING` and the batch is not confirmable as a valid export.

Money facts for a runnable imported fee:

| Fact | Value |
|---|---|
| Profile and field | target product's `pipeline_profile_id`, `fee_sequences[].fees[]` |
| Holder | creditor product named by the bound beneficiary product role |
| Opening amount | none; the fee accrues at runtime |
| Payment source | debtor's payment policy or claim for category `fee` |
| Runtime resolution | existing fee accrual, invoice, and payment path |

---

## Import

1. User selects a template and the target product.
2. World Builder proposes slot bindings from the open world: trigger slots to intent ids, role slots to bound roles.
3. User confirms or changes the bindings.
4. Preview expands runnable lines to `add_fee` or `set_fee_price` and lists parked lines unchanged.
5. User confirms. Undo removes the imported fees.

A template never writes YAML around the editor.

---

## Assistant and MCP tools

The editor tools of `97` stay. Document tools are added:

| Tool | Role |
|---|---|
| `ingest_local_document` | Parse a vault path with the named family adapter. Returns catalogue id, entry count, and parse status. Does not return source text. |
| `list_catalogues` | Local catalogues: family, edition, country or program, entry count |
| `search_catalogue` | Entries matching a code, name, or dimension |
| `get_catalogue_entry` | One structured entry |
| `link_billing_extract` | Build or refresh a billing profile and coverage report |
| `propose_fee_template` | Build a template from selected catalogue entries, or from a billing profile's linked entries |
| `preview_fee_template_import` | Bind slots and preview editor operations |
| `apply_preview` | Same confirm rule as `97` |

The assistant workflow for the owner's use case:

1. User places the confidential file in the local vault, or picks it in the editor.
2. Assistant calls `ingest_local_document`.
3. Assistant searches the catalogue and proposes which entries belong on the named agent.
4. User selects entries, or accepts the proposal.
5. Assistant calls `propose_fee_template`, then `preview_fee_template_import`.
6. User confirms in World Builder.

The assistant may explain a parked line. It may not mark a parked line runnable.

Default model payload is the tool results: catalogue rows, coverage, template lines, and preview diagnostics. Raw manual text is sent only after the user opts in for that session, and only the pages or entries the user names.

---

## UI

- **Documents** panel: vault files, ingest, catalogue search, billing link, coverage.
- **Template** panel: runnable and parked lines, slot binding, preview import.
- The Assistant panel can start the same flow from a user request.
- A confidential-file banner stays visible while a vault document is open.

---

## Acceptance criteria

1. A synthetic MCBS-shaped pricing guide in the test fixture parses into a catalogue with service id, event id, rate basis, and rate rows. The fixture contains no real rate.
2. A synthetic billing extract links to that catalogue. An unknown code is `unresolved`. A shared tier id is `ambiguous`.
3. A synthetic processor schedule becomes a template whose flat lines are `runnable` and whose tiered line is `parked` with reason `tiered`.
4. A synthetic IRF table with one unfiltered rate, imported into a world whose issuer has a fee receipt and whose acquirer has a fee payment source, previews a runnable fee. The same table imported into the shipped default world parks that line with reason `missing_party`. A row that needs an MCC filter is parked with reason `filter_required`.
5. Import of a runnable processor line previews `add_fee` on the bound processor product. Confirm adds that fee. Undo removes it.
6. Import onto a creditor with no fee receipt fails preview with `E_CREDITOR_RECEIPT_MISSING`.
7. `ingest_local_document` on a file outside the vault is refused. A vault file is not copied into the repository.
8. Service logs from ingest and import contain no rate, event description, or invoice number.
9. MCP `search_catalogue` returns structured entries and does not return source PDF text.
10. With the session opt-in off, the in-app assistant request body contains no raw manual text.
11. Export of a world after a confirmed import loads in the simulation loader when every imported line was runnable and the rest of the world was already valid.
12. No real MCBS, IRF, or processor document is added to the repository.

---

## Delivery order

This slice starts after the editor can `add_fee` and `set_fee_price` (`97` delivery steps 1–3).

1. Vault, git ignore, synthetic fixtures.
2. MCBS pricing-guide adapter and catalogue.
3. Processor contract and billing-sample adapters.
4. Billing link and coverage.
5. Fee template, parking rules, and import preview.
6. IRF adapter and interchange templates, with runnable single-rate lines and parked filtered lines.
7. MCP tools and assistant workflow.
8. Documents and Template panels.

---

## Deferred

- Runtime for tiers, minima, periodic triggers, and fee filters.
- Runtime interchange and merchant discount (`21`).
- Visa and other scheme adapters, after the catalogue schema is in use.
- OCR.
- Narrative manuals that are not tables or the MCBS pricing-guide grammar.
