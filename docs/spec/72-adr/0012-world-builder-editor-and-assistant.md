# ADR 0012: World Builder editor and design assistant

- **Status:** Accepted
- **Date:** 2026-12-29
- **Builds on:** ADR-0008 (money storage), ADR-0009 (World Builder remains a separate app)
- **Acceptance:** Opened by the owner on 2026-12-29. The owner asked for a `world-builder` branch, for the next World Builder to edit configs rather than only visualize them, for the create and modify actions that proper world building needs, and for a recommendation on how World Builder talks to an LLM when the user brings their own credentials. The same day the owner named the assistant use case: give it a processor contract or billing sample and ask for that agent's fee schedule; give it a Mastercard MCBS manual and ask for scheme fees. Those documents are confidential, stay on local instances, and do not enter the public repository. On 2026-12-29 the owner ruled that interchange is outside this ADR. The owner then reviewed the draft ADR and left four comments. After the architect review, the owner agreed to the recommendations for comments 1–3 and accepted the recommendation for comment 4. Those rulings are decisions 20–23. The owner asked the same day for the final Claude kickoff prompt. Handoff `98` was delivered on 2026-12-30 (`a5c41a1`). The delivery review did not accept it. The owner agreed the same day to decisions 24–27 and asked for the review to be wrapped up; decisions 28–31 settle the remaining points with the recommendations of that review.

## Context

World Builder `v0_viewer` (chapters `74` and `75`) loads a YAML world, validates it with the simulation loader, draws topology and pipeline graphs, and exports normalized YAML. It does not change the document. Authors still edit YAML by hand. The current contract has more than a hundred hard validation codes, cross-entity checks, and money-storage rules that a large change cannot keep consistent by typing.

The details pane of the current viewer dumps analysis `attrs` as raw JSON. A long edit cannot survive a closed process unless the author exports, and export is refused while the draft is invalid.

The owner wants the next World Builder to create and modify agents, Pops, pipelines, pricing, and the rest of a world. The owner also wants a path where a user describes a world in ordinary language and an LLM guides the completion, using credentials the user supplies.

A free-form YAML editor would repeat the same failure: the author can write a document the loader rejects, and the graph would lag the text. An LLM that emits YAML has the same problem, plus the risk of inventing ids, skipping opening amounts, or writing a payment source the profile does not declare.

## Decision

### Owner decisions (2026-12-29)

1. **The next World Builder edits worlds.** Visualization stays. Creation and modification of the config are in scope.
2. **The work lives on branch `world-builder`.** Specs and later implementation for this workstream are committed there. They are not merged to `main` until the owner says so.
3. **The user may bring their own model credentials.** World Builder does not require a project-owned model account.
3a. **The assistant's fee use case is document-to-schedule.** The user supplies a processor contract or billing sample, or an MCBS pricing guide or manual, and asks World Builder to turn it into the fee schedule of the matching agent. Interchange is outside this ADR.
3b. **Confidential source documents stay local.** They are not committed, not shipped, and not uploaded to the public repository. The product ships parsers and mapping tools. The user who holds the documents runs them on a local instance.

### Architect-derived decisions

4. **Edits are named operations on a structured document.** Each operation names the entity, the field, and the new value. The service applies the operation, then runs the same loader validation the simulation uses. The UI and any assistant call operations. They do not splice YAML text.
5. **A draft may be invalid. An export that the loader would reject is refused.** The author can complete a multi-step change while diagnostics stay visible. Export and "ready to run" require a document the loader accepts.
6. **Every mutation is previewed, then confirmed.** Preview returns the proposed document, the validation report, and the graph difference. Confirm applies that preview. Undo restores the previous document.
7. **Composite kits sit on top of primitive operations.** Creating a prepaid issuer, a custodian bank, a channel, a funding rail, or a four-party card path is one kit. The kit expands to primitives that set every required field, including opening amounts and payment sources. A primitive that would leave a required companion unset is refused, and the diagnostic names the missing companion.
8. **Rename rewrites references.** Changing a `vendor_id`, `product_id`, `pop_id`, profile id, fee id, demand id, ledger ref, or container ref updates every reference the loader would otherwise report as missing.
9. **A bare delete is refused while references remain.** The refusal lists the references. Decision 22 adds the author's choices for those references.
10. **World Builder exposes an MCP server** whose tools are the read and edit operations of this ADR. Cursor, Claude Code, Claude Desktop, and any other MCP host can drive the open draft. The user's existing client subscription is the credential. The model never receives a write path that bypasses preview and validation. The host may attach other MCP servers in the same session. World Builder does not call those servers. The model may read another server and then propose World Builder operations.
11. **World Builder also offers an in-app assistant with bring-your-own key,** for use without an MCP client. The key is held by the local World Builder process for the session. It is not written into the world YAML, the export, logs, or the browser's persistent storage. The assistant may call only the same operations. It proposes a batch; the user confirms.
12. **The assistant is given a structured world summary, the operation catalog, and the current diagnostics.** It is not given a license to invent validation. When a request is incomplete, it asks for the missing money facts: profile, field, holder, opening amount, payment source, and how runtime resolves them.
13. **This ADR adds no simulation rule and no money movement.** Every amount the editor writes is a field chapter `40` already defines. Runtime resolution stays the contract of ADR-0005, ADR-0007, and ADR-0008.
14. **World Builder stays a separate app** from the play UI (ADR-0009 decision 7). It does not start a simulation and it does not write the simulation server's config path. Upload of a finished world to a running server stays `v1.0_integrated`.
15. **Parsing is a local tool, not a model guess.** Each supported document family has a parser that writes a structured local catalogue. The assistant calls those tools. It does not treat a PDF paste as the fee schedule.
16. **The local vault lives outside the repository.** Source files, catalogues, billing extracts, fee templates, and saved drafts derived from them stay in a user-local directory. Git ignores that directory. Shipped fixtures are synthetic and contain no real rates, event ids, or customer identifiers.
17. **The model sees structured rows the user selected, by default.** Raw document text is not sent to an MCP client or to the in-app provider unless the user opts in for that session. A hosted model reading a confidential manual is the user's licence choice, made explicitly.
18. **Mapping produces a fee template in World Builder terms.** Each extracted line becomes either a runnable fee operation (`count_cost` and/or `amount_percentage`, with parties, triggers, and payment dates) or a parked line the current runtime cannot execute. The preview names which lines are parked and why. The editor does not invent tier or filter runtime that chapters `21` and `40` have not made binding.
19. **Import binds slots, then uses the ordinary preview path.** A template names roles and trigger slots. Import binds those slots to the open world's intents and products, previews `add_fee` / `set_fee_price` operations, and waits for confirm.

### Owner review of the draft ADR (2026-12-29)

The owner agreed to these four rulings after the architect review.

20. **A draft can be saved and reopened.** Owner agreed. Save writes the current document, including an invalid draft, to a local draft file. Reopen restores that draft, its diagnostics, and the ability to keep editing. Export of a runnable world stays refused until the loader accepts the document. Closing the process does not discard an unsaved draft without asking.
21. **Inspect and Edit both show structured widgets.** Owner agreed. The details pane shows labeled fields for the selected party, product, Pop, link, profile, fee, or demand. The raw analysis payload stays available as a collapsed secondary view. It is not the main content of the pane. Kits appear in Inspect as named party shapes the author can recognise on the graph, and in Edit as the actions that create those shapes.
22. **Delete offers ways to settle references.** Owner agreed. When references remain, the author may cancel, rebind each reference to another valid target, remove the dependent links and openings, or cascade-delete dependents that cannot stand without the target. The chosen path is previewed as one batch. Nothing is deleted silently.
23. **Other AI tools learn Payments Mogul from the MCP server and a short repo brief.** Owner accepted. The host is not asked to ingest the whole GitHub repository. The MCP server exposes the brief, the operation catalog, and workflow prompts as resources and prompts. The brief lives in the repository at `102-world-builder-learning-path.md` and contains no confidential rates.

### Delivery review of handoff `98` (2026-12-30)

24. **Kits fit the routes a world already has.** Owner agreed. A kit that omits a purchase or refund intent id takes it from the routes and issuer profiles already in the document when they give one answer, and asks the author when they give several. `kit_prepaid_issuer` also binds the roles that existing routes read through `ctx.instrument.<role>`. A purchase or refund that still reaches an instrument under an id that instrument does not post on is reported prominently in the preview. The mismatch is not a refusal, and the loader gains no code.
25. **The four-party kit settles purchases and refunds.** Owner agreed. `kit_four_party_card_path` authors, on the scheme's profile, a purchase settlement demand from `ctx.instrument` to the scheme and the reverse refund demand, both for the full amount and netted. The scheme gets one settlement container, whose opening amount the author gives. `kit_prepaid_issuer` declares the `Onboard` intent, so an onboarding fee can be attached. `kit_channel` and `kit_path_sink` used alone author no settlement.
26. **Forms are structured at every depth.** Owner agreed. Nested objects, lists, and maps are edited with generated fields, repeatable rows, and pickers of the parties already in the draft. A raw JSON input remains only for a value whose shape chapter `40` leaves open. Money facts a kit requires are marked required before the author submits.
27. **Cascade may remove the vendor of a last product.** Owner agreed. `delete_product` with `cascade` on a vendor's last product also deletes that vendor and lists it. The other paths stay refused, and the dialog says so before the author chooses.
28. **The preview offers companion fixes.** When a batch leaves `E_INVOICE_PARTY_PRODUCT_MISSING` because a second product was added to a vendor, or leaves the debtor of `sd_load_pop_to_rail` out of step with whether any Pop is banked, the preview offers the operations that repair it. The author adds them to the same batch. The editor does not apply them unasked. `kit_bank_pop` keeps making its own switch.
29. **`delete_pop` does not offer `rebind`.** A Pop's opening claim row follows from that Pop's own funds. `remove_dependents` is the path that settles it.
30. **MCP can undo and export.** `undo_last` reverses the last applied batch after confirmation. `export_world` returns the normalized YAML under the same export gate as the page.
31. **The delivered readings stand.** A process that stops autosaves dirty drafts. The page and an MCP host share a draft when the MCP process serves the page (`--with-ui`). A profile container may carry the name of a built-in container, as the loader allows. The other readings recorded for `a5c41a1` are accepted. The test that compares simulation paths with `main` is removed. Documenting the loader codes missing from chapter `50` is separate work.

### Review after the merge to `main` (2027-01-02)

The owner ruled these after the review of the handoff `98` fixes and the layout of the page. `world-builder` was merged to `main` on 2026-12-31.

32. **Mismatch and kit ids follow the engine.** Owner agreed. A purchase or refund moves the holder's balance when the instrument's profile posts on an id the message arrives under, or on an id that profile forwards the message as, and that posting debits or credits the holder's `customer_funds` row. The other ledger of that posting may be any ledger. The mismatch report and the kit candidates use this rule. A warning that the balance will not move follows what the run actually posts.
33. **An omitted authorization id is chosen from the destination.** Owner agreed. When existing routes give no single authorization id, the kit offers the destination's incoming ids that no channel yet delivers for that authorization. One such id is used. Several, or none while the destination declares incoming ids, fail the preview with `missing_argument` and list those ids. The kit's own suggestion is used only when the destination declares no incoming id, and the kit then declares that id on the destination.
34. **Banking names the other load fees and offers the trigger.** Owner agreed. `kit_bank_pop` and the offered debtor fix still add `Load-Funding` to `sd_load_pop_to_rail` and to `fee_funding_rail_load`. Any other fee on that rail whose triggers include `Load` and omit `Load-Funding` is named in the preview. The preview offers an operation that adds `Load-Funding` to that fee. The fee is unchanged unless the author accepts. A fee meant only for unbanked loads stays as written.
35. **The issuer kit binds roles that contracts read from the instrument.** Owner agreed. `kit_prepaid_issuer` binds each role that a fee or a settlement demand on a route reads through `ctx.instrument.<role>`, with the same copy-or-ask rule as the routing roles.
36. **Two roles of one kit party may not share a name.** Owner agreed. The kit preview is refused and names both arguments. One binding is not dropped in silence.
37. **The issuer kit declares the ids it posts on.** Owner agreed, with the other merge rulings. `kit_prepaid_issuer` declares its purchase and refund intent ids on its own profile as incoming intents with no onward route. An issuer built before any channel loads. Decision 102 stays. A later route that delivers a different id is still a mismatch warning.
38. **Pickers offer entries that can work, and a withheld fix says why.** Owner agreed with the rest of that review. The issuer-profile picker offers profiles that post on `customer_funds`. The funding-rail picker offers products whose profile declares `Load`. The custodian-role picker offers `CustodianProduct`. The author may still type another id. When a companion fix is withheld because the new role would add another product to a settlement chain, the preview says that no fix is offered and why.
39. **The page is six views.** Owner approved the layout on 2027-01-02. World is the home: the party list and the selected party's fields. Graph, Kits, Checks, Assistant, and Draft are separate views. The graph is a visualization. Chapter `104` is the contract.
40. **The minimap shows the graph outside the view.** Owner agreed. The minimap draws a mark for every node of the graph on screen, including nodes outside the viewport, and a rectangle for the viewport. A map that draws only the rectangle does not meet the contract.

Normative wording lives in `74-world-builder-config-designer.md`, `97-world-builder-editor.md`, `99-world-builder-fee-documents.md`, `101-world-builder-mcp.md`, `102-world-builder-learning-path.md`, and `104-world-builder-views.md`. The editor handoff is `98-world-builder-editor-handoff.md`. The document-tool handoff is `100-world-builder-fee-documents-handoff.md`. The views and kit-review handoff is `105-world-builder-views-handoff.md`. `100` follows `105`.

## Alternatives considered

- **Keep YAML as the only editor, and add a text pane.** Rejected as the primary path. It leaves the validation burden on the author.
- **Let the UI write YAML and re-validate.** Rejected. Two writers of the document drift, and an assistant would become a third.
- **Let the LLM emit a full YAML document.** Rejected. The model can omit an opening row, invent a container name, or skip a claim. Operations force those facts to be named.
- **MCP only, with no in-app assistant.** Viable, and the better path when the user already works in Cursor. Rejected as the only path, because World Builder is also used as a standalone page.
- **In-app assistant only, with a project API key.** Rejected. The owner asked for user-supplied credentials, and a shared project key is a different product.
- **Store the user's API key in the browser.** Rejected. The local World Builder process is the only holder, and only for the session.
- **Ship real MCBS or processor schedules in the repository.** Rejected by the owner (decision 3b).
- **Specify interchange or IRF pass-through in this ADR.** Rejected by the owner on 2026-12-29. That work belongs to chapter `21` and the roadmap.
- **Ask the model to read the confidential PDF and write fees.** Rejected. Extraction is a local parser. The model maps structured rows onto World Builder operations.
- **Send the full manual to the model by default.** Rejected. The default payload is the selected catalogue rows.
- **Keep the details pane as a raw `attrs` dump.** Rejected by the owner (decision 21).
- **Refuse every referenced delete, with no rebind or cascade.** Rejected by the owner (decision 22).
- **Refuse every intent mismatch, or add a loader warning for it.** Rejected by the owner (decision 24). A refusal blocks building parties in separate batches, and a loader warning is outside this work.
- **A separate settlement kit, or settlement by hand.** Rejected by the owner (decision 25).
- **Hand-built forms for kits only.** Rejected by the owner (decision 26).
- **Teach other tools by handing them the whole repository.** Rejected by the owner (decision 23). The MCP server and the learning-path brief are the teaching surface.

## Consequences

- Authors change a world through forms, graph actions, kits, and an assistant, all of which call the same operations.
- A large change can be drafted while invalid, saved, reopened, and then closed until the loader accepts it.
- Inspect shows the same structured party widgets as Edit.
- Delete is a guided batch, not a silent cascade and not a dead end.
- An MCP host can design a world, and can learn the product from MCP resources and the learning-path brief, without a second copy of the schema.
- The in-app assistant needs a provider adapter. The first adapter is an OpenAI-compatible chat-completions endpoint, which covers several providers with one key and one base URL. Other adapters can follow without changing the operation catalog.
- After the merge of 2026-12-31, later World Builder work lands on `main` and follows the contracts already there, including ADR-0008 decision 102.

## Structural exception

The no-branching rule in `CLAUDE.md` was lifted for this workstream on branch `world-builder`, by the owner's instruction of 2026-12-29. The owner merged `world-builder` to `main` on 2026-12-31. Later specs and implementation for this workstream land on `main`.

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of decisions 4–23 | Owner | Closed 2026-12-29. Owner agreed to decisions 20–22 and accepted decision 23. |
| 2 | Numbered chapters `97`, `99`, `101`, `102` and handoffs `98`, `100` | Architect | Ready 2026-12-29. |
| 3 | Implementation of the editor, MCP, and in-app assistant | Claude | Delivered 2026-12-30 (`a5c41a1`), not accepted. Review fixes in `98` are ready. |
| 4 | Local fee-document tools | Claude | Handoff `100` ready. Starts after handoff `105`. |
| 8 | Page views, minimap, and kit rulings 32–38 | Claude | Handoff `105` ready 2027-01-02. |
| 5 | Fee-runtime gaps: tiers, periodic triggers, fee filters | Architect | Separate from this ADR. Parked lines stay parked until `21` and `40` make those drivers binding. |
| 6 | Interchange and scheme pass-through | Architect | Roadmap item under fee economics. Outside ADR-0012. |
| 7 | Document in chapter `50` the loader codes it lacks | Architect | Open. Separate from this ADR. |
