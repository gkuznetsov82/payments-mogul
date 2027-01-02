# Release Notes

Release notes are kept per delivered stage. Every entry carries the **Agency
Boundary Audit** required by `docs/spec/72-adr/0003-agent-owned-intent-generation-and-release-audit.md`;
a stage is not delivered while any audit check fails.

---

## World Builder views and kit rulings, ADR-0012 decisions 32–40 (handoff 105)

**Handoff:** `docs/spec/105-world-builder-views-handoff.md`; chapter `104-world-builder-views.md`
criteria 1–10; chapter `97-world-builder-editor.md` criteria 31–38 and the amended
sentences of criteria 3 and 24; ADR-0012 decisions 32–40; chapters `74`, `101`, `102`.
**Delivered:** 2027-01-02, on `main` (stage A `49317b3`, then the review pass in the commit
that carries this entry).
**Binding level:** `v0.5_editor`, unchanged.

The three-column World Builder page is replaced by six views under one bar. The minimap is
the page's own and draws a mark for every node of the shown graph. The kit and preview
rules the owner ruled after the handoff 98 review are in. No flag keeps the old page or the
old kit matching.

The spec commit `fd05f00` (handoff 105, chapter 104, the amended chapters, decisions 32–40)
was on `origin/cursor/world-builder-layout-a574` and not on `origin/main`. It reaches
`main` with this delivery, unchanged.

### What changed

**1. Views (decisions 39–40, chapter 104).**

- `world-builder-frontend/src/App.tsx` is the shell: the bar, the view tabs, the banners and
  the batch tray, and the six views of `src/views/` (`WorldView`, `GraphView`, `KitsView`,
  `ChecksView`, `AssistantView`, `DraftView`). World opens first. The old page's second
  toolbar and its three columns are gone.
- **Bar** (`components/Chrome.tsx`): draft name, saved state, validity badge, Undo, Save
  draft, Export, the mode, and one Menu (new world, templates, reopen draft, close, redo,
  Inspect / Edit). It is on every view and stays on one line at both sizes.
- **World**: the list of parties and config sections, and the labeled fields of the
  selection. Side by side from 1100 CSS px, stacked below it with **Back to list**. In Edit
  the operations menu is here.
- **Graph**: the canvas on the full width, its toolbar, and a selection strip that names the
  selected node or edge (id, kind, label) with **Open fields**. The fields are not shown
  beside the graph. The canvas exists only while Graph is open and returns to the viewport
  it was left at.
- **Opening camera** (`lib/camera.ts`): zoom 1 on the selected node, or the first vendor,
  and its direct neighbours when they fit. Opening never fits the world into the canvas.
  **Fit** is the author's action.
- **Find a node**: lists the matches and fades the other nodes. Once the typed text has
  rested for 300 ms the viewport goes to the first match, unless a listed match is already
  wholly in view. Enter, or a press on a match, also selects the node.
- **Minimap** (`components/Minimap.tsx`): one mark per node of the shown graph, in the kind
  color of the node, with the viewport as a rectangle. A press or a drag on the map moves
  the viewport. The cause of the old defect: React Flow's own minimap draws a mark only for
  a node object that carries its dimensions, and the page's nodes carried none.
- **Kits**: the kit list and, in Edit, the kit form in the same view. **Checks**: every
  diagnostic with **Open party** and, when it has a graph target, **Show on graph**.
  **Assistant**: the key, the connection, the request and the proposal. **Draft**: the YAML,
  Validate, Normalize, Analyze and the normalized preview.
- Nine tests of the old page that asserted a fit made by the page itself are retired:
  chapter 104 makes Fit the author's action.

**2. Mismatch and kit ids (decision 32).** `editor/routes.py` reads a purchase or refund
posting by what it does to the holder's `customer_funds` row (`posting_direction`: a debit
is a purchase, a credit a refund), whatever the other ledger is, and counts an id the
instrument's own profile forwards. A posting whose `amount_basis` is `fee_amount` on a
trigger that is no fee id is neither: the run posts nothing for it
(`PipelineExecutor._amount_for_trigger`).

**3. Authorization ids (decision 33).** `kit_channel` and `kit_four_party_card_path` read an
authorization's outgoing id from the destination's unused incoming ids. One is used and the
preview says so. Several, or none while the destination declares incoming ids, refuse with
`missing_argument`, naming the argument and listing the ids. The kit's own suggestion is
used only when the destination declares none, and is then declared on the destination.

**4. Banking and other load fees (decision 34).** A preview that banks a Pop names every
other rail fee that triggers on `Load` and not on `Load-Funding`, as an entry of
`companion_fixes[]` of kind `offer` (`code: null`, `fix_id`
`load_funding_trigger:<profile>/<fee>`, one `update_fee`). Nothing adds the trigger unless
the author accepts. `sd_load_pop_to_rail` and `fee_funding_rail_load` still get it.

**5. Contract roles (decision 35).** `kit_prepaid_issuer` binds each role a fee or a
settlement demand on a channel route reads through `ctx.instrument.<role>`: copied when the
existing instruments bind one selector, asked for (`missing_argument`) when they bind
several or none.

**6. Shared role names (decision 36).** Two roles of one kit party that resolve to one name
refuse the kit and name both arguments, in all six kits that take role names.

**7. Issuer ids declared (decision 37).** The issuer kit declares the purchase and refund
ids it posts on as terminal incoming intents of its profile, so an issuer built before any
route loads.

**8. Pickers and withheld fixes (decision 38).** Catalog reference entries carry
`posts_customer_funds` (profile), `declares_load` (product) and `resolves_to_class` (role);
an `x-ref` mark may carry `where`. The issuer-profile picker, the funding-rail picker (the
kit argument and the fixed `funding_rail_product` role of `create_product` and
`create_vendor`) and every `custodian_role` picker are narrowed by it. A successful preview
carries `withheld_fixes[]` of `{code, reason, text}`, reason
`would_add_product_to_settlement_chain`.

**9. Recorded shapes.** Every preview note carries `kind`, `message` and `operation` (and
`from_kit`). A refused MCP tool returns `ok: false`, `reason` and `message` and no document
(`mcp/tools.refusal_body`). The MCP working rules (21) and the assistant rules (18) describe
offers and withheld fixes; both read the kind of a companion entry through one function
(`companion_fixes.of_kind`).

**Beside the handoff text.** `engine/world_builder/validation.py` gives a loader diagnostic
that names no single location (no path, or a path that names a list and no row of it) the
topology node of the party its message quotes, when the quoted ids belong to exactly one
vendor, product or Pop, or to one product and its vendor. `POST /validate`, `POST /analyze`
and a session all carry the hint. Without it **Open party** on `W_NEED_UNSERVED` of the
default world had nothing to open. Code, message, severity and path are the loader's,
unchanged. The rule can be removed without touching a criterion other than 104 criterion 7
for such rows.

### Money

This delivery adds no kind of money movement, opens no money and changes no payment source.
An accepted offer adds `Load-Funding` to the triggers of a fee the world already authors.
Engine runs in the tests show it: a `Load`-only rail fee accrues ten times in five ticks
while the Pop is unbanked, not at all once the Pop is banked and the offer is left, and ten
times on `Load-Funding` once the offer is accepted.

### Simulation paths unchanged

`git diff --stat origin/main -- engine/config engine/simulation engine/agents
engine/pipeline engine/api configs client frontend tests/fixtures` is empty. No validation
code, shipped config, YAML key or simulation route changed. ADR-0008 decisions 102 and 107
are as they were. The changes are under `engine/world_builder/`, `world-builder-frontend/`,
`tests/`, `tools/` and the two documents this entry and `CLAUDE.md`.

### Agency Boundary Audit (ADR-0003)

| Check | Result |
|---|---|
| Engine code that creates or submits a transaction intent outside an agent method | None added. No file under `engine/agents`, `engine/pipeline` or `engine/simulation` changed. |
| External or API command that calls `OnboardProduct()` / `TransactProduct()` | None. The editor edits a YAML document; it starts no run. |
| New entropy source | None. |
| Hardcoded vendor, product, Pop, demand or fee id in editor logic | None. Operations and kits read ids from the document. The built-in contract tokens the loader itself requires (`Load`, `Load-Funding`, `sd_load_pop_to_rail`, `fee_funding_rail_load`, `customer_funds`) are named as the contract. |
| Forbidden container names under `engine/` or `client/` | No hit. |

### Results at delivery

Run on the delivered tree, Python 3.13, Node 22.

| Command | Result |
|---|---|
| `python -m pytest tests -q -p no:cacheprovider --ignore=tests/test_tui.py -rsxX` (with `WB_MCP_NODE_SDK_DIR` set) | 3794 passed, no skip, no xfail |
| `npx tsc --noEmit -p .` in `world-builder-frontend/` | clean |
| `npx vitest run` in `world-builder-frontend/` | 47 files, 1077 tests passed |
| `node world-builder-frontend/scripts/capture-fixtures.mjs --check <service>` | all five fixtures equal to what the service answers |
| `npm run build` in `world-builder-frontend/` | built; bundle committed (`index-xqcC_u-e.js`, `index-C0e7mUph.css`, `elk.bundled-OJN12ZFm.js`) |
| `node tools/wb_views_browser_check.cjs <service> 1280x800` | 54 PASS, 0 FAIL, 0 INFO |
| `node tools/wb_views_browser_check.cjs <service> 1024x768` | 55 PASS, 0 FAIL, 0 INFO |

`tests/test_tui.py` is left out as in earlier entries: it fails in this container on a clean
`main`.

### Criteria and the tests that show them

The acceptance tests were written from the spec text by authors that did not write the
implementation.

| Criterion | Tests |
|---|---|
| `97` 31 | `tests/test_world_builder_views_kits.py::test_c31_*` (7) |
| `97` 32 | `::test_c32_*` (8 cases) |
| `97` 33 | `::test_c33_*` (10; two run the engine) |
| `97` 34 | `::test_c34_*` (7 cases) |
| `97` 35 | `::test_c35_*` (14 cases over six kits) |
| `97` 36 | `::test_c36_*` (4 cases) |
| `97` 37 | `::test_c37_*` (4), `tests/test_wb_catalog_shapes.py::test_c37_the_funding_rail_picker_of_a_new_instrument_omits_a_product_that_does_not_declare_load` |
| `97` 38 | `::test_c38_*` (4) |
| `97` 3 and 24 as amended | `::test_c03_*` (2; one runs the engine), `::test_c24_*` (6; three run the engine) |
| `104` 1–10 | `world-builder-frontend/src/__tests__/App.criteria104.test.tsx` (`criterion 1` … `criterion 10`, 31 tests); `tools/wb_views_browser_check.cjs` (checks `c1.*`–`c10.*` in Chromium at a given size) |
| `104` 4 | also `Minimap.test.tsx`, `GraphCanvas.test.tsx` (`GraphCanvas minimap`) |
| `104` 10, "No simulation outcome changes" | the whole Python suite and the empty diff of the simulation paths |

The same acceptance file against the tree before the delivery (`fd05f00`): 55 of 66 fail;
the 11 that pass are controls.

Beside them: `tests/test_wb_preview_shapes.py` (offers, withheld fixes, note shape),
`tests/test_wb_kits.py`, `tests/test_wb_routes.py`, `tests/test_wb_companion_fixes.py`,
`tests/test_world_builder_mcp.py`, `tests/test_world_builder_assistant.py`, and the page
tests `App.views.test.tsx`, `App.views.graph.test.tsx`, `App.views.graphSelection.test.tsx`,
`viewsParts.test.tsx`, `camera.test.ts`, `PreviewDialog.offers.test.tsx`.

### Manual checks

**1. The default world at 1280 by 800 and at 1024 by 768.** Done in Chromium against the
served bundle of the delivered tree, at both sizes, and I looked at the screenshots.

- The template `prototype_v3_runtime_example` opens through the Menu. World opens first.
  World, Graph, Kits, Checks, Assistant and Draft each open; only Graph holds a canvas.
- At 1280 by 800 World and Kits are side by side; at 1024 by 768 they are stacked. The bar
  is one line (41 px) on every view. No view scrolls sideways. No page error and no console
  error.
- Graph opens at zoom 1 on Vendor Alpha and Alpha Prepaid Card, labels readable. 24 nodes,
  24 marks.
- Pan: Vendor Alpha was wholly in view with its mark inside the viewport rectangle. After
  dragging the canvas, the node no longer touched the viewport, and its mark was still
  drawn inside the minimap, outside the rectangle, in the vendor color. The same held for
  every node out of view. Confirmed at both sizes.

**2. MCP server attached to Claude Code.** Done once, headless: Claude Code 2.1.358 with
`python -m engine.world_builder.mcp` as its only MCP server. It connected, listed the
twelve tools, read `payments-mogul://brief`, opened the default template and made three
previews without applying anything.

- `add_fee` on the rail profile with trigger `Load` only: `valid: true`, one
  `companion_fixes` entry of kind `offer` (`code: null`, `fix_id`
  `load_funding_trigger:funding_rail_pipeline/<fee>`), `withheld_fixes: []`, and a `next`
  text that tells the host to ask the user and not to add the trigger on its own. The host
  did not add it.
- `kit_custodian_bank` with two role names equal: refused, `ok: false`, a message naming
  both arguments, no document.
- `create_product` for the acquirer vendor: valid, nothing offered or withheld (that
  vendor's profile authors no fee or demand).

What the host found unclear is listed under **Open points**.

The in-app assistant was not run against a real provider: no provider key exists in this
container. Its tests run against a stub.

### Review of this pass

Five reviewers read the delivery against the spec text and two acceptance authors wrote the
tests above; every finding went to a verifier that tried to refute it. 33 findings: 18
confirmed, 15 refuted (readings already fixed, spec gaps, or behavior the old page had).
The confirmed ones are fixed in this delivery:

- A `customer_funds` debit with `amount_basis: fee_amount` on an intent trigger was counted
  as the purchase posting (item 2 above).
- The funding-rail picker of `create_product` and `create_vendor` was not narrowed.
- The offer text said a fee left as written "accrues on unbanked loads only", untrue for a
  fee with other triggers.
- The party hint paired quotes by a regular expression and misread an id that holds an
  apostrophe.
- The MCP `next` text kept a fallback for companion entries with no `kind`.
- Open party on `E_LINK_TARGET_MISSING` (path `world.pops[].product_links`) opened the
  World section and not the Pop.
- Graph: an edge selection was held as an index into another list, so the strip and Open
  fields acted on another edge in Focus mode, after a filter toggle and after an edit; Focus
  mode on or off left the layout out of sight; a pressed supernode expanded out of sight
  and lost the selection; find text left behind faded the node Show on graph had just
  shown.
- The draft name on the bar was cut off; two statements shown to the author were untrue
  (World section "None authored", Graph "No graph yet" with a draft open); a cancelled Load
  YAML kept the chosen file; leftovers of the old toolbar and of the old preview shape.

One refuted finding is changed all the same. The reviewer reported that a name only typed
into Find a node faded the other nodes and left the match off screen until Enter. The
verifier refuted it as the coordinator's fixed reading. Chapter 104 says that state "does
not meet this rule", so the viewport now follows the typed text (item 1), and the browser
check `c5.2` and a page test fail without it.

### Readings where the specs leave room

**Views**

1. The opening neighborhood is the opening node and its direct neighbours. At 1280 by 800 a
   node two hops away lies under the minimap at the opening camera; panning clears it.
2. "Find a node moves the viewport to the match" is met after the typed text rests for 300
   ms, for the first match, and only when no listed match is already wholly in view. Text
   found on return to Graph moves nothing until the author types again.
3. The aggregate Pipeline graph of the default world opens with three of seven supernodes
   in the pane. Chapter 104 forbids a fit on open; `74` "interpretable without manual
   dragging" is read as about rearranging nodes, not panning.
4. A pressed supernode stays the selection while its profile is expanded. The viewport
   follows the author when a layout changes as a whole: Focus mode on or off, a supernode
   that expanded out of sight, a node an edit added outside the pane.
5. The minimap shows the union of the graph bounds and the viewport. A press centres the
   viewport there.
6. Open party on a diagnostic that names no party opens the config section of its path, or
   is disabled when it has neither.
7. The kit form opens inline only from Kits. A kit started elsewhere (graph actions) uses
   the dialog.
8. The selection, the find text per graph, the graph viewport per graph and per layout, and
   node positions moved by hand stay while the author switches views.

**Kits and previews**

9. An incoming id the profile forwards as a posting trigger is itself a candidate, so a
   profile that receives X, forwards it as Y and posts on Y gives two candidates and the
   kit asks.
10. The unused incoming ids of decision 33 leave out any id a channel already delivers to
    the destination under any message, ids this kit call uses for its other messages,
    roots, channel message ids, and ids the destination posts a purchase or refund on. A
    kit-built issuer therefore "declares no incoming id" for this rule, takes the
    suggestion, and gets it declared.
11. With several candidates `details.candidates` holds those ids; with none left it holds
    the destination's incoming ids. `details.destination_incoming_ids` always holds the
    latter.
12. Contract roles are read on channel routes, not on the issuer-root walks, and not from
    path-pattern placeholders. A role the author names as the kit's own role is not copied.
13. The offer is made when a Pop is banked after the batch and none was before, or the
    batch created or changed that fee or rail profile, or the debtor fix is offered; for
    every profile that authors `sd_load_pop_to_rail`.
14. `withheld_fixes` has one entry per code, naming every kept-off side in its text. A fix
    not offered for another reason (the vendor already owned several products) is not
    listed.
15. The `where` mark is on every `custodian_role` picker, the claim-removal operation
    included; an id can still be typed.
16. A refused batch over MCP has `reason: operation_refused` and the operation's own reason
    under `refusal.reason`, as the session returns it.

### Open points for the spec agent

1. **Funding-rail picker.** It offers the custodian product on the default world, because a
   custodian profile declares `Load` to forward it. Choosing it gives
   `E_POP_SETTLEMENT_INVALID`. Spec 97 says only "products whose profile declares `Load`".
   The correspondent picker is not narrowed.
2. **Later banking.** A second Pop banked later, or a world opened already banked, gets no
   offer until its rail profile is edited. Decision 34 has no "first"; criterion 33 has.
3. **Own role equal to a route role.** `kit_prepaid_issuer` with an own-role name equal to
   a role the routes read through `ctx.instrument.<role>` binds that role to the new card;
   the preview says nothing. Decision 36 speaks of two arguments.
4. **Copied role that names the other card.** When the one existing instrument binds a
   route role to itself, the kit copies that selector, so the new issuer's role names the
   other issuer's card.
5. **Refusal that lists a taken id.** With one free id and a dual-message channel, the
   refusal for the second authorization lists the id the first already took.
6. **Find in collapsed profiles.** Find searches the nodes drawn; a stage node inside a
   collapsed profile is "no node matches". Two matches with one label differ only by
   tooltip.
7. **Viewer after the text changes.** With no session, World, Graph, Checks and Download
   normalized keep the last run's world after the Draft text is changed; the badge says "no
   run". The old page did the same.
8. **Two rows for one fault.** Checks lists the loader's row and the analysis's row for one
   broken link while the banner counts one hard error.
9. **From the MCP host.** No tool closes a session. A refusal arrives as a tool error with
   the JSON inside. `code: null` on an offer gives a host nothing to cite. The brief does
   not explain banked loads or `Load-Funding`. The catalog for three operations is 69 KB,
   mostly `helpers.references`.
10. **Party hint.** The rule in `validation.py` is beyond the handoff text; confirm it or
    ask for its removal.

### Limits that remain

- Field edits typed in World and not previewed are lost when the author switches views.
- Node labels are 11 px at zoom 1.
- A missing or empty config section offers no create action in World.
- The Assistant view is capped at 920 px wide.
- Every re-render that hands React Flow new node objects hides the nodes for one to three
  frames, as on the old page.
- The draft name is cut at 1024 by 768 while the bar also shows unsaved changes; its title
  holds the whole name.
- The page tests use the captured `open_valid` world, not the default world; the browser
  check uses the default world.
- Handoff `100` (fee-document tools) is not started.

---

## Money storage, fourth delivery-review fix (handoff 92, ADR-0008 decision 105)

**Handoff:** `docs/spec/92-money-storage-handoff.md`, criterion 37; ADR-0008 decision 105;
spec 31 §Withdraw pass (Room for fees) and `VendorAgent` `QuoteWithdrawFees`; spec 32
(Withdraw requested); spec 33 §Available balance and the approval rule.
**Delivered:** 2027-01-02 on `main`. The delivery review did not accept `2d9ea58`; this
entry is the fix pass for it. The TUI-suite failures are left out by owner instruction.
Income, fee prices and load targets are unchanged. No config key, no shipped config and no
fixture changed.
Where this entry and the entries below disagree, this one is current.

### What changed

- **The Pop leaves room for the fees when it sizes a `Withdraw` (decision 105).** The
  usual request is unchanged: available balance × withdrawing share, floored to
  `amount_scale_dp`. Before it sends the request, the Pop asks the issuer's vendor which
  fees a `Withdraw` of that count and amount would take from the same `customer_funds`
  row. When amount plus fees exceed available balance (floored to `amount_scale_dp`, as
  in the acceptance check), the Pop requests the largest smaller amount, in whole units
  of `amount_scale_dp`, for which the amount plus the fees quoted for that amount fit.
  The count stays `active_count × withdrawing share`. When no positive amount fits, the
  Pop emits no `Withdraw`: no outcome, no root, no rejection.
  (`GenericPop._withdraw_pass`, `_withdraw_leaving_room_for_fees`.)
- **The search** is a bisection over whole units below the usual request. It takes
  amount plus fees as not falling when the amount rises, which spec 31 allows. A request
  that already fits costs one quote; a request that is cut costs about one quote per
  binary digit of the amount in units.
- **The quote** is `VendorAgent.quote_withdraw_fees(pop_id, product_id,
  requested_txn_count, requested_total_amount)` (spec 31 `QuoteWithdrawFees`). It returns
  one number: the total of the fees that accepting that `Withdraw` would take from the
  Pop's `customer_funds` row at the instrument. The pipeline prices it
  (`PipelineExecutor.quote_withdraw_fees`) with the function the acceptance check of
  decision 97 uses (`_withdraw_fees`): the same visits of the instrument on the
  synchronous route, the same triggers, the same fee stage, the same rounding.
- **Every gate is read as open.** The quote evaluates the synchronous route without
  asking any product for its own ratio (`_evaluate_path(gates_open=True)`), so a closed
  vendor, a closed product and a closed counterparty gate do not shorten the route it
  prices. A closed gate still rejects the `Withdraw` when it is sent; the Pop then sent
  the amount it would have sent with the gates open.
- **The quote is read-only.** It accrues, posts, queues and emits nothing, keeps nothing,
  and makes no draw: no product's own ratio is asked, so the random source is not
  touched.
- **One comparison for both sides.** The Pop and the instrument decide "fits" with the
  same function (`balance_covers` in `engine/agents/product.py`), so the Pop never sizes
  a request the instrument then rejects for want of balance.
- **The instrument is unchanged.** It still accepts or rejects a request whole (decision
  97, decision 106). A request put to the vendor directly that exceeds the cover is
  rejected with `INSUFFICIENT_BALANCE` and posts nothing.
- **Decisions 106, 107 and 108** change nothing in code. A clearing whose
  balance-container row cannot cover the cleared amount still fails that transfer whole
  and is not retried. A `Withdraw`-rooted intent that arrives at the instrument again is
  still judged by the `Withdraw` balance rule. No rebalance from own funds was added.

This closes item 4 of **Still open** in the entry of decisions 95–104 (a Pop that could
never withdraw). Decision 107 rules items 1 and 2 of that list (the short clearing
transfer, the cent case included), decision 108 item 3, and decision 106 items 5, 7, 8
and 9 and the `claim_ref` point of item 6. None of them changed behavior.

### Readings where the chapters leave room

1. **A route that cannot complete whatever the gates** (spec 31 `QuoteWithdrawFees`: "the
   fees that accepting that `Withdraw` would take"). When a synchronous destination of
   the route does not resolve to a product, or the route cycles, no gate stands in the
   way and the `Withdraw` still cannot be accepted. The quote is then `0`: the Pop sends
   its usual request, and the route rejects it with its own reason, as before this pass.
   No config that loads reaches this: the static route walk rejects such a route.
2. **A product that takes no `Withdraw`** (an unknown product id, or a class that does
   not accept the root from a Pop) quotes `0` for the same reason.
3. **"As if every gate were open"** is read as: no product on the route is asked for its
   own ratio. That leaves out the vendor gate, the product gates, the per-counterparty
   gate of ADR-0007 and the balance rule at the instrument. The quote is a price list
   for a size; whether the size is covered is the Pop's comparison, and the instrument's
   when the request arrives.
4. **Float noise in the ledger row.** Ledger rows are kept in float precision (CLAUDE.md,
   numeric typing contract). After a sized `Withdraw` that uses the whole balance the row
   can differ from zero by about `1e-12`; it is `0.00` at `amount_scale_dp` on every
   external channel, and available balance is never below zero.

### Still open

1. **Flooring an amount above about 167,772.16** (`floor_amount` in
   `engine/agents/product.py`, in place since ADR-0005 Stage 3; not changed here). The
   floor adds `1e-9` to the amount in units to absorb binary noise. Above `2**24` units
   that is less than the spacing of floats, so about 4% of exact two-decimal balances
   are floored one cent low (`1,146,659.66` gives `1,146,659.65`). The Pop and the
   instrument use the same floor, so the Pop's request is still accepted whole and one
   more unit is still rejected; the cent stays on the row. It also bounds `Load` and
   `Spend` at the instrument the same way. The default world is unaffected by this pass
   (it sends no `Withdraw`).
2. **The tolerance of the comparison** (`balance_covers`) is `1e-9` in currency, as it
   was in `covers_withdraw`. At an `amount_scale_dp` of 9 or more that is a whole unit.
   The loader rejects only a negative scale.
3. Two items of the entry of decisions 95–104 are ruled by no decision and stay open:
   the wording of the validation order (item 6, apart from its `claim_ref` point) and
   the web client Books column (item 10).

### Tests and checks

- `tests/test_withdraw_room_for_fees.py` (new, 35 tests), criterion 37:
  - **The sized request**, for a percentage fee, a per-withdrawal fee, a fee on a fee, a
    fee on the synchronous payout leg, and a route that returns to the instrument
    (addressed as `ctx.instrument` and as `ctx.origin`). A Pop with
    `withdraws_per_month` 30 and a row of 10,000 requests the amount worked by hand in
    the file; the instrument accepts it whole; the count is that of a fee-free
    `Withdraw`; the row and its snapshot entry are not below zero. In a twin world where
    the Pop is silent, the quote for that amount equals the fees the acceptance posted,
    the same amount put to the vendor is accepted, and one cent more is rejected with
    `INSUFFICIENT_BALANCE`.
  - **Units and floats**: a scale of 0 (7,936 of 10,000) and of 3; sub-dollar rows whose
    float sums are inexact (`0.90 + 0.23`, `0.29 × 100`, `0.2 + 0.1`); the cover judged
    on the balance floored to the scale, by the instrument and by the Pop; the balance
    less open holds.
  - **A withdrawing share below 1** whose request does not fit is sized with its own
    count (400 withdrawals at six each leave room for 7,600).
  - **Unchanged request**: an exact fit, room to spare, and a fee that does not come
    from the row. A fee of another product on the route takes no room.
  - **Nothing fits**: no outcome, no root, no posting, for two ticks; one cent more on
    the row and the Pop asks for that cent.
  - **The quote**: emits no event and leaves the snapshot, the event sequence, the
    random state, the ledger rows, the container rows and the executor's own stores
    unchanged; a world in which quotes are asked between ticks emits the same events as
    one left alone; sizing a request makes no draw. With the issuer or the rail closed
    (transact gate, vendor not operational, `DisableTx` for the Pop at the issuer and
    for the issuer at the rail) the Pop sizes its request as with open gates and the
    closed gate rejects it. A product that takes no `Withdraw`, and a route that cannot
    complete, quote `0`.
  - **The case behind the decision**: a Pop that loads and withdraws its whole balance
    with a fee from the row is accepted every tick. On the default world with such a
    fee and `withdraws_per_month` 30 on every link, no `Withdraw` is rejected in ten
    ticks.
- `tests/test_money_storage_delivery.py` (46 tests): the five tests that had the Pop send
  a `Withdraw` above its cover now put that request to the vendor
  (`HandleTransactFromPop`), between ticks and, for the full set of "nothing is left
  behind" assertions, at the place of the Pop's Withdraw pass inside a tick. Their
  covered halves still go through the Pop.
- **Review.** Four read-only reviews of the change (quote against acceptance, the Pop's
  search, test mutation, chapter conformance), each finding checked by a second reader.
  No defect was found in the change. The Pop's amount was compared with an exhaustive
  scan over every whole unit for scales 0 to 4, all six rounding modes, eight fee shapes
  and shares below 1, and with direct requests to the vendor in about 27,000 cases:
  the instrument never rejected the Pop's amount. More than 130 mutants of the changed
  code were run; every one that is not equivalent or unreachable is now killed by a
  test.
- **Regression:** `python -m pytest -q -p no:cacheprovider --ignore=tests/test_tui.py`:
  3578 passed, 2 skipped. `tests/test_tui.py` is outside this pass by owner instruction.
- **Default config through 2026-02-01:** funds-share sum `0.24113803024124408` (Alpha
  `0.1490`, Beta `0.0921`), inside the band `0.22`–`0.28` and the same as before this
  pass. No operator message and no failed transfer. The default world authors
  `withdraws_per_month` 0, so it asks for no quote, and its event stream is the same as
  at the previous commit.
- The forbidden-string check over the simulation and client sources finds none.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The executor gained a pricing function that returns a fee total. It creates no root, sizes no request and holds no rule about how much a Pop withdraws. The search for the amount is in `engine/agents/pop.py`. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | Spec 31 §Withdraw pass states the request and its cap. `GenericPop._withdraw_pass` computes both and alone decides whether a `Withdraw` is emitted. The vendor and the pipeline answer a question the Pop asks. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config key was added. The cap is derived from the existing Pop link field `withdraws_per_month` and the fees already authored on the profile. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_withdraw_room_for_fees.py`: the Pop's own `Withdraw` carries the sized amount; the quote emits no event and changes no state; a world in which quotes are asked between ticks emits the same events as one left alone; the instrument rejects whole a larger request put to the vendor. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No new event type and no new field. A Pop for which nothing fits emits nothing at all. |

---

## `world-builder` merged to `main` (handoff 98 and its review fixes)

**Merged:** 2026-12-31, by owner instruction, for live testing. `origin/world-builder` at
`cddaa92` was merged into `main` at `207c7ab`. `main` now carries the World Builder editor,
its MCP server and its in-app assistant (the two entries below), together with the
money-storage fixes for decisions 95–104 and the web client of handoffs 94, 95 and 96. The
delivery review of the handoff 98 review fixes has not happened yet. While the merge was
being checked, `main` moved to `e8d88d6`, a commit that changes only `docs/spec/` and
`CLAUDE.md`; it was merged in before the push, with one more conflict of the same kind in
`docs/spec/00-overview.md`. The test results below were recorded before that commit, which
changes no code.

### Conflicts

Five files conflicted, all text. Each result keeps the `main` text and adds what
`world-builder` added.

- `CLAUDE.md`: the list of test files.
- `docs/RELEASE-NOTES.md`: both sides added entries at the top. The two World Builder
  entries sit above the `main` entries; no entry is changed.
- `docs/spec/00-overview.md`, `docs/spec/70-test-strategy.md`, `docs/spec/README.md`: the
  status of handoff `96` is the `main` sentence; the lines on handoffs `98` and `100`, ADR-0012
  and chapters `97`–`102` are added.

No engine file conflicted. `engine/config`, `engine/simulation`, `engine/agents`,
`engine/pipeline`, `engine/api`, `configs`, `client`, `frontend` and `tests/fixtures` are
the `main` files. `engine/world_builder`, `world-builder-frontend` and `tools` are the
`world-builder` files, except for the changes below.

### Where the two sides disagreed without a text conflict

Nine tests failed on the first run of the merged tree. Three causes, all fixed in the
merge commit.

- **A name `main` forbids.** `tests/test_neighborhood_flows.py` (handoff 95) allows the
  string `bound_products` in `engine/agents/product.py` only. The editor's inspect module
  had an unrelated helper of that name. It is now `products_bound_to`
  (`engine/world_builder/editor/inspect.py`).
- **A posting on an id no profile declares is now a loader error.** ADR-0008 decision 102
  (on `main`) makes a posting or asset-transfer `trigger_id` that matches no transaction
  intent, outgoing intent, fee of the profile or settlement demand
  `E_FEE_TRIGGER_UNKNOWN`. On `world-builder` such a world was valid. So an issuer kit
  given purchase and refund ids that no profile of the world declares now previews with
  that error beside the editor's route mismatch: the preview is still not refused, the
  mismatch is still reported, and the draft is invalid and is not exported. A mismatch on
  a valid world still exists when the ids are declared somewhere and not delivered to the
  instrument. Six tests and one captured page fixture used undeclared ids to show a
  valid world with a mismatch. They now use ids the shipped path forwards between the
  acquirer and the scheme (`tests/test_world_builder_review_kits.py`,
  `tests/test_world_builder_mcp.py`, `tests/test_world_builder_assistant.py`,
  `world-builder-frontend/src/__tests__/fixtures/capture_preview_findings.py` and its
  re-captured `previewFindingsPayloads.json`). A new test,
  `test_c24_ids_no_profile_declares_are_the_loaders_error_beside_the_report`, holds the
  undeclared case.
- **`Onboard` is a known trigger whether declared or not.** With decision 102 the loader
  matches a trigger against the Pop root ids. A fee triggered by `Onboard` on a profile
  that does not declare the intent now loads, and in a run it accrues (5 accruals in 5
  ticks on a kit-built world, with and without the declared intent). Two tests asserted
  `E_FEE_TRIGGER_UNKNOWN` for the undeclared case; they now assert that it loads.
  `kit_prepaid_issuer` still declares the intent, as spec 97 says.

### Follow-up after the merge review

Three read-only agents checked the merge: that nothing of either side was lost, where the
editor and the `main` loader disagree, and a live run of both servers. The byte check found
every path changed on one side only equal to that side, apart from the files named above.
The live run found the play UI, the simulation server, the World Builder page and the MCP
server working on the default world; an issuer kit applied on the default world through the
page exported, loaded and ran. A second commit on `main` fixes what the review found in the
editor's own texts:

- **A retired code.** `main` reports a settlement-demand trigger that matches nothing as
  `E_FEE_TRIGGER_UNKNOWN`; `E_SETTLEMENT_DEMAND_TRIGGER_UNKNOWN` no longer exists. The
  catalog entries of `kit_funding_rail`, `add_settlement_demand` and
  `update_settlement_demand` and the help text of `explain_diagnostic` named the old code.
  They name the current one, and its help text now covers demand triggers and the ids that
  are always known.
- **The `Onboard` sentences.** The README, the MCP rules, the assistant rules and two kit
  texts said the issuer kit declares `Onboard` "so" a fee can use the trigger. They now say
  the kit declares it and a fee may use the trigger, without the causal link.
- **Amounts in scientific notation.** Money-fact and refusal texts printed amounts with
  `:g`, which turns to an exponent from a million up and keeps six digits ("it must cover
  2.1636e+07"). They print plain decimals now (`document.amount_text`).
- **The mismatch warning in the preview.** It said "The loader does not check this". With
  decision 102 the loader can report an error for the same posting. The sentence now says
  the mismatch is the editor's finding and that validity is the loader's answer, shown in
  the status and the Validation section.

The page fixtures were captured again and the bundle rebuilt for these.

### Open points seen in the merge

- **An issuer kit before any route.** `kit_prepaid_issuer` with its purchase and refund
  ids omitted, on a world where no route exists yet, posts on its own suggestions, which no
  profile declares. On `main` that draft is invalid with `E_FEE_TRIGGER_UNKNOWN` until a
  channel or path kit forwards those ids; on `world-builder` it was valid. An issuer-only
  world can no longer be exported. Built in one batch, or with the route added afterwards,
  the world is valid. Spec 97 criterion 3 says the issuer kit on a skeleton with its
  parties loads. Either the kit declares terminal intents for the ids it posts on, or the
  texts say the issuer needs a route that declares them. Not changed here: it is a ruling
  between spec 97 and decision 102.
- **Guided delete and the ids that are always known.** `delete_intent` of an `Onboard`
  entry with a fee on it is still refused with `references_remain`, and `cascade` deletes
  that fee, although the `main` loader accepts the fee without the intent. The rebind check
  has the same rule (`editor/references.py`, `intent_id_known`).
- **Spec 97 criterion 24 and decision 102.** The criterion's own example, an issuer kit
  given ids the routes do not deliver, is a valid world with a warning only when some
  profile declares those ids. Otherwise the loader's error decides. A sentence in spec 97
  would settle which of the two the criterion means.
- **Spec 97 criterion 26 and decision 25.** The `Onboard` intent the kit declares is no
  longer what makes a fee on `Onboard` load or accrue.
- **The limits of the entry below that name codes "not yet raised".**
  `E_INVOICE_PARTY_PRODUCT_INVALID`, `E_FEE_PAYER_MISSING` and
  `E_CUSTOMER_FUNDS_LEDGER_INVALID` are raised on `main`. Limit 20 and open point 27 of
  that entry describe `world-builder` before the merge.
- `docs/spec/` still says the World Builder work is on branch `world-builder` and that the
  review fixes of handoff `98` are ready. Those files belong to the spec agent.
- Branch `world-builder` is left at `cddaa92`. The changes of this merge are on `main`
  only.

### Limits seen in the merge

- **Two diagnostics lost their target.** `main` moved `E_CLAIM_SOURCE_INVALID` and the
  check of a negative `deposit_opening_balances[].opening_amount` from the config models to
  the loader, and their paths carry no index now. The editor attaches no graph node and no
  field to them, so selecting one in the page focuses nothing. `set_deposit_opening` with a
  negative amount reaches it.
- **The errors of an invalid proposal sit far below its status.** In the preview of an
  issuer kit, the expanded batch and the diff stand between the status line and the
  Validation section (about 1,350 px at 1600 by 1000). Older than the merge; more visible
  now that a mismatch and a loader error can come together.
- **Tests that build documents the `main` loader rejects.** Some World Builder tests still
  pass on documents with an undeclared posting id: five `test_c23_*` cases, two
  `test_c24_*` tests (a mismatch repaired in the batch, a changed issuer profile) and
  `test_criterion_21_the_issuer_reads_nothing_it_was_given`. They assert ids, refusals and
  mismatch lists, not validity.
- The table of the entry below counts 15 `test_c24_*` tests; there are 16 now.
- The World Builder page logs a red console line for each 409 or 422 answer that is part of
  a normal flow (a refused delete, an export of an invalid draft, opening over a dirty
  draft).

### Test commands and results

Run on 2026-12-31 on the merged tree, Python 3.13.18, Node 22.24, in the cloud container.

| Command | Where | Result |
|---|---|---|
| `python -m pytest tests -q -p no:cacheprovider --ignore=tests/test_tui.py` with `WB_MCP_NODE_SDK_DIR=<dir>` | repository root | first run of the merged tree: 9 failed, 3534 passed, 1 skipped; after the changes above: **3545 passed** |
| `npx tsc --noEmit -p .` | `world-builder-frontend/` | no error |
| `npx vitest run` | `world-builder-frontend/` | 38 files, 844 tests passed |
| `node scripts/capture-fixtures.mjs --check <service URL>` and the three Python capture scripts | `world-builder-frontend/` | the eight page fixtures equal what the merged service answers (`previewFindingsPayloads.json` after its new capture) |

- After the follow-up commit the same commands give the same counts: 3545 passed, and 38
  files with 844 tests passed.
- The count is 3545 against 3043 on `world-builder` and 1532 on `main` at its last merge
  entry: the merged tree runs both sets, and `frontend/dist` was built in this container
  for the live check, so the one test that skips without it ran.
- `tests/test_tui.py` was not run. `client/` and that file are the `main` files; the six
  known failures of this container are recorded in the entries below.
- In the merge commit the page source under `world-builder-frontend/src` is the
  `world-builder` source apart from one capture script and one fixture, and the bundle is
  the `world-builder` bundle. The follow-up commit changes one sentence of the preview
  dialog and carries the rebuilt bundle.
- The play UI tests under `frontend/` were not run: `frontend/` is the `main` directory,
  unchanged by the merge.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The merge adds no simulation code. `git diff --stat origin/main -- engine/config engine/simulation engine/agents engine/pipeline engine/api configs client frontend tests/fixtures` is empty. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `engine/agents/pop.py` is the `main` file. The editor writes YAML and runs no tick. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | Configs are the `main` files. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | The `main` suites pass unchanged on the merged tree, and the World Builder acceptance tests run kit-built and edited worlds in the `main` engine. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event added by the merge. |

---

## World Builder editor, review fixes, ADR-0012 decisions 24–31 (handoff 98)

**Handoff:** `docs/spec/98-world-builder-editor-handoff.md` §Review fixes (2026-12-30); spec
`97-world-builder-editor.md` (criteria 21–30); spec `101-world-builder-mcp.md` (criteria
9–10); ADR-0012 decisions 24–31. They answer the delivery review of `a5c41a1`.
**Delivered:** 2026-12-31 on branch `world-builder`. Not merged to `main`. No pull request.
Files: `engine/world_builder/` (editor, MCP server, assistant, README, rebuilt UI bundle),
`world-builder-frontend/`, `tests/test_wb_*.py`, `tests/test_world_builder*.py`,
`tools/wb_mcp_node_host_check.mjs`, `CLAUDE.md`, this file.

This pass adds no kind of money movement and changes no simulation rule, shipped config,
validation code, simulation API, play UI, TUI or YAML contract. The old behavior is
replaced in place: there is no flag for the old kit arguments or the old delete rule, and
the tests that relied on them are migrated.

### What changed

- **Fix 1, kits read ids from the document (decision 24).**
  - **Route follower** (`engine/world_builder/editor/routes.py`). `World(doc)` indexes the
    products and profiles of the raw draft and resolves a destination as the loader's static
    route walk does: bound roles, `ctx.instrument`, `ctx.instrument.<role>`, `ctx.upstream`,
    `ctx.origin`, a local sink, exact `intent_id`, `outgoing_intent_id` renames, an
    executable pipeline only. It imports no loader internals and never raises on a malformed
    draft; a visit budget of 20000 stops a draft that branches without end. On 600 random
    forwarding graphs (121 loader-valid, 433 with `E_PIPELINE_CONTEXT_REF_UNRESOLVED`, 46
    with `E_PIPELINE_ROUTE_CYCLE`) it agreed with the loader on every route.
  - **Omitted ids** (`editor/operations/kits.py`). `kit_prepaid_issuer` reads
    `spend_intent_id` and `refund_intent_id`; `kit_channel` reads its
    `outgoing_intent_ids.*` when it forwards to `ctx.instrument`, to an existing product, or
    through `ctx.instrument.<role>`; `kit_four_party_card_path` reads
    `instrument_intents.spend` / `.refund`, with or without `instrument_profile_id`. An id
    the author gives is always used. One distinct candidate is used, and the preview carries
    a note of kind `read_from_document` whose `message` and `source` say where it was read.
    No candidate leaves the kit's own suggestion, noted. An authorization id is read from
    existing routes when they give one answer, otherwise the suggestion is used; it is never
    refused.
  - **The candidate refusal.** Several distinct candidates refuse the preview with
    `missing_argument`. `details.missing` lists the argument paths (`spend_intent_id`,
    `outgoing_intent_ids.<message>`, `instrument_intents.spend`, `instrument_roles.<role>`),
    and `details.candidates` maps each path to its candidates. A candidate is the value the
    argument takes: an id, or a role selector object. The list may be empty: a named
    `instrument_profile_id` that posts nothing fails for both ids with empty lists, and so
    does a role no instrument binds. An `instrument_profile_id` that is not in the document
    is `missing_companion`.
  - **`instrument_roles`.** `kit_prepaid_issuer` takes an optional map from role name to
    selector. The kit follows the routes to the instrument it is about to create and binds
    each role those routes read through `ctx.instrument.<role>`: the author's selector, else
    the one distinct selector the instruments that channel accepts already bind (noted),
    else `missing_argument` naming `instrument_roles.<role>` with the candidates. It repeats
    until no new role is found, so roles further down the route are bound too. It holds no
    role name of its own. A role the kit binds itself is `invalid_argument`; a selector that
    names a missing product is `missing_companion`.
  - **`route_mismatches[]`.** Every successful preview body carries the list
    (`editor/session.py` calls `routes.route_mismatches(before, after)`); it may be empty.
    One entry per channel, instrument and money-moving message: `channel {vendor_id,
    product_id}`, `instrument {vendor_id, product_id}`, `message` (`Spend`, `Return`,
    `Spend-Clearing`, `Return-Clearing`), `direction` (`purchase` or `refund`),
    `arriving_ids[]`, `pipeline_profile_id` (the issuer profile), `posted_ids[]` (may be
    empty), `consequence` ("the purchase does not lower the balance" or "the refund does not
    raise the balance") and `text`, one sentence that names all of it. Entries are sorted by
    channel, instrument, message. The list is computed on the document the whole batch
    leaves. A mismatch that was already in the draft is said again only when the batch
    created or changed a product of its route or a profile one of them binds. It is an
    editor finding: no validation code, no change to `valid`, no block on confirm or export.
    The note `instrument_intent_unhandled` and its helpers are gone.
  - **The page.** `PreviewDialog.tsx` shows the mismatches as a warning table under the
    status line, above the operations and the diff: channel, instrument, message and
    direction, the ids that arrive, the ids the profile posts on with the profile id, and
    the consequence. The block has no action and Confirm stays enabled. The Notes section of
    the preview shows each `read_from_document` note.
  - **On the default world**, `kit_prepaid_issuer` with no intent ids and no
    `instrument_roles` posts on `Purchase-Clearing-Issuer` and `Refund-Clearing-Issuer` and
    binds `scheme_access_product` and `processor_services_product` as the shipped cards do.
    Linked to `pop_main` with an opening balance of 600000.00 and no loads, the Pop's
    `customer_funds` row at the new issuer stays 600000.00 after tick 1 (15877.74
    authorized, no posting) and is 584281.04 after tick 2 (15877.74 cleared, 158.78
    refunded).
- **Fix 2, settlement and `Onboard` (decision 25).**
  - **Scheme settlement** (`kit_profiles.scheme_settlement`, `kits._scheme_settlement`).
    `kit_four_party_card_path` always authors on the scheme's profile: one container that is
    not context-scoped (suggested `settlement_container`), a `settlement_demand` payment
    policy and a `fee` payment policy both sourced from it, and a demand sequence (suggested
    `card_settlement_demands`) with two demands. The purchase demand (suggested `sd_<scheme
    product_id>_purchase`) is triggered by the id under which the scheme receives the
    money-moving purchase; its creditor is the scheme's own product role and its debtor
    `ctx.instrument`. The refund demand (suggested `sd_<scheme product_id>_refund`) is the
    reverse. Both have `amount_percentage` `1.0`, `netting` `true`, one set of dates
    (suggested `same_day`; the optional top-level `settlement` object gives other policies
    and offsets) and no `non_payment_sequence`. `kit_channel` and `kit_path_sink` used alone
    author no settlement.
  - **The required money fact.** `scheme.settlement_opening_amount` must be given. `0` is
    allowed and so is an amount below zero (the container is a sink's). An omitted or null
    value is refused with `missing_money_fact` naming that path. Retired on the scheme, with
    no flag: `scheme.receipt_opening_amount` and `scheme.names.receipt_container_ref` are
    `unknown_argument`. The acquirer and the processor keep the path-sink arguments.
    `scheme.names` overrides `settlement_container_ref`, `demand_sequence_id`,
    `purchase_demand_id`, `refund_demand_id`, `fee_sequence_id`, `fee_id` and the two self
    roles.
  - **Money rows.** The preview names "Scheme settlement container", "Purchase settlement"
    and "Refund settlement" once each, with profile and field, holder, opening amount,
    payment source and runtime resolution, and with the ids the batch leaves after any
    rename later in it. The kit hands its row for the container opening to the primitive
    (`ctx.apply("set_container_opening", ..., money_fact=...)`), so the opening is not also
    named as a vault.
  - **`Onboard`.** `kit_profiles.issuer_profile` declares a terminal `Onboard` intent, so
    `add_fee` triggered by `Onboard` on a kit-built issuer profile gives a document the
    loader accepts. In a kit world with `daily_onboard` 0.1 and nobody onboarded, tick 1
    onboards 100 persons and the fee accrues once: count basis 100, fee amount 100.00,
    creditor the card, debtor the Pop.
  - **Runs on the unchanged engine.** Kit-only four-party world with 5000.00 of purchases
    and 500.00 of refunds a day: one invoice of 4500.00, creditor the scheme, debtor the
    card, paid in the tick from the issuer's settlement claim at the custodian into the
    scheme container (1000.00 to 5500.00); the claim ends where it began (50000.00). Net
    refund day (`dual_message`, `capture_rate` 0.25, `refund_to_purchase_ratio` 1.0):
    1250.00 of purchases and 5000.00 of refunds clear, one invoice of 3750.00 runs the other
    way and is paid from the scheme container (10000.00 to 6250.00) into the issuer's
    settlement claim; the Pop's `customer_funds` goes 100000.00 to 103750.00. A scheme fee
    of 0.1% accrues 5.00 on 5000.00 and is paid from the issuer's fee claim into the same
    container. Over 20 ticks, with a scheme fee and withdrawals, the change of total cash
    equals income on every tick.
  - **Amounts the kits write in this pass.** The table gives the rows this pass adds or
    changes, as spec 97 §Money facts names them.

| Amount | Profile and field | Holder | Opening amount | Payment source | Runtime resolution |
|---|---|---|---|---|---|
| Scheme settlement container (new) | scheme profile container (suggested `settlement_container`); `pipeline_role_bindings.value_container_balances[container_ref=...].opening_amount` on the scheme product | the scheme product | `scheme.settlement_opening_amount`, as the author gives it; required; `0` allowed; may be below zero | that container, through the `settlement_demand` payment policy of the scheme profile | receives purchase settlement and pays net refunds; the `fee` payment policy sourced from the same container receives a scheme fee and any penalty fee; `E_CREDITOR_RECEIPT_MISSING` is met by the policies |
| Purchase settlement (new) | scheme profile settlement demand (suggested `sd_<scheme product_id>_purchase`), `amount_percentage` `1.0`, `netting` `true` | creditor the scheme product, debtor `ctx.instrument` (the instrument of the purchase) | none at authoring; the amount is each cleared or single-message purchase | the issuer's settlement claim at its correspondent, filled by the issuer's transfer on the same purchase | accrued when the scheme receives the money-moving purchase id; netted with refunds of the same grouping; paid into the scheme container (ADR-0005 decision 45, ADR-0008) |
| Refund settlement (new) | scheme profile settlement demand (suggested `sd_<scheme product_id>_refund`), `amount_percentage` `1.0`, `netting` `true` | creditor `ctx.instrument` (the instrument of the refund), debtor the scheme product | none at authoring; the amount is each refund | the scheme settlement container | accrued when the scheme receives the money-moving refund id; netted against purchases; the issuer's refund transfer credits the balance from the issuer's settlement claim in the tick of the refund, and the scheme's net refund payment reaches that claim later, in the settlement pass of the tick |
| Issuer settlement claim (row text unchanged; its part in net refunds is new) | custodian `deposit_opening_balances[holder_id=<issuer product>, claim_ref=<settlement claim>].opening_amount`; product `settlement_claim_ref` | the issuer product | `settlement_claim_opening_amount` of `kit_prepaid_issuer`; required; `0` allowed | correspondent cash: the custodian cash behind that row | receives and pays settlement payments and backs spend transfers (ADR-0008). Behind a scheme that settles net it pays net purchase settlement, receives a net refund, and is the stock the refund transfer draws first, so it needs a float of the amount by which the refunds of a day exceed its purchases. The float is said in the description of the argument, in the companions of both kits and in the Refund settlement row |
| Fee, the optional scheme fee (receipt changed) | scheme profile `fee_sequences[<suggested sink_fees>].fees[<suggested fee_<product_id>>]`: its price, and `trigger_ids` (suggested the id the scheme receives the money-moving purchase under) | creditor the scheme product | none | the payer named by `scheme.fee.payer_role` pays from its own fee payment source (its fee claim or its fee payment policy); the creditor's receipt is the `fee` payment policy on the scheme settlement container | accrues on each trigger, is folded into a fee invoice, then paid by autopay or by the operator (ADR-0005, ADR-0008 decision 81) |

The rows "Custodian cash", "Issuer customer-funds cash", "Issuer fee claim", "Path-sink or
rail vault", "Load" and "Withdraw" keep their content. What changes for an opening row is
that a batch names it once (see **Beyond the seven fixes**).

- **Fix 3, structured forms (decision 26).**
  - **Catalog vocabulary** (`editor/registry.py`; published unchanged by `GET
    /session/{id}/operations`). JSON Schema plus these marks: `x-ref {kind, classes?,
    where?, context?, also?, keys_of?, of?, <scope>: <argument>}` (names an existing
    entity), `x-new-id` (creates an id; stays a text field), `x-choice` (alternatives among
    keys of one object), `x-shape` (`money`, `role_selector`, `text`), `x-when` (the field
    applies only then), `x-required` (required though `required` does not list it),
    `x-any-of` (at least one of a group of keys), `x-money-fact {amount, required: always |
    conditional, condition?}`, `x-from-document` (a kit reads the value from the draft when
    omitted) and `x-open-shape`. A map with authored keys is `additionalProperties:
    <schema>` with `propertyNames`; fixed keys sit in `properties`. A condition value is a
    list of values, the bare `true` (holds any non-empty value) or the bare `false`. The
    service never checks an `x-` key: an operation still refuses what it cannot apply, with
    its own reason.
  - **The entries pickers read** (`editor/catalog_refs.py`, `helpers.references`). One list
    per kind: `vendor`, `product`, `pop`, `profile`, `calendar`, `region`, `role`, `intent`,
    `outgoing_intent`, `trigger`, `fee`, `demand`, `fee_sequence`, `demand_sequence`,
    `container`, `ledger`, `posting_rule`, `asset_transfer`, `claim`, `holder`,
    `product_link`, `channel_link`, and `context_role`. Every kind is present for every
    draft, and the index never fails on a malformed one.
  - **Shapes.** All 116 catalog entries (107 primitives, 9 kits) have one control for every
    argument at every depth. The only raw JSON input is `x-open-shape`, which
    `add_fee.filter` and `update_fee.filter` alone carry. `tests/test_wb_catalog_shapes.py`
    walks the whole catalog with no module left out.
  - **Required marks.** On `create_product` and `create_vendor.product`: the class table of
    spec 97; `pipeline_profile_id` for `CustodianProduct`, `GenericProduct` and
    `SinkProduct`; with a `balance_container_ref` on an instrument class, `claims`,
    `settlement_claim_ref`, `fee_claim_ref` and the fixed `entity_roles` keys
    `funding_rail_product` and `correspondent_product`. `create_pop.own_funds.cash_share`
    while a custodian is given. Every `*_offset_days` beside a `plus_x` policy on an
    operation that creates the row. `x-any-of` on the amount drivers of `add_fee` and
    `add_settlement_demand`, on the penalty amount of a step and on
    `set_fx.frankfurter_sources[]`. `rebind_map` while `on_reference` is `rebind`, on the 12
    deletes that take it. On `kit_channel` and `kit_path_sink` the destination is a required
    choice between "bound role" (`destination_selector` with `destination_role`) and
    "context reference" (`destination_role` alone).
  - **Money-fact marks.** 51 marks on kit arguments; each `amount` is a first-column row of
    the spec table. Marked `always`: `cash_opening_amount` (Custodian cash); the rail's
    `settlement_opening_amount` (Path-sink or rail vault); `correspondent_product`,
    `settlement_claim_opening_amount` (Issuer settlement claim),
    `customer_funds_cash_opening_amount`, `fee_claim_opening_amount`;
    `scheme.settlement_opening_amount`; `kit_bank_pop` `custodian_product` and `cash_share`;
    `load_target_amount` and `opening_balance` of `kit_attach_instrument`; every
    `fee.payer_role` once its fee is given. Conditional marks carry their condition text,
    for example `receipt_opening_amount` "with a fee". Each `always` mark left out is
    refused with `missing_money_fact` naming it.
  - **Generated forms** (`world-builder-frontend/src/lib/catalogSchema.ts`,
    `lib/formState.ts`, `components/forms/SchemaFields.tsx`,
    `components/forms/RefCombobox.tsx`; `OperationForm.tsx` rewritten on them). An object is
    a labeled group, and an optional group is added and removed as a whole. A list is
    repeatable rows; a list of enum values is a multi-select. A map is key and value rows,
    with fixed keys always shown. An argument with `x-ref` is a picker: a text input with a
    listbox of the matching entries, filtered by class, `where` and scopes; a typed id that
    is not listed is kept. A role selector is a choice of selector kind followed by its
    picker. An argument with `x-new-id` is a text field with an unused-id button that is
    never applied unasked. `KitMenu.tsx` lists the money facts a kit always requires. A
    field marked `always` shows a "required money fact" tag before the author submits; a
    conditional one shows its condition.
  - **Hints do not block.** Missing hints are listed under the fields from the start and as
    a warning once the author submits. Only JSON Schema `required` and text that cannot be
    read stop a submit.
  - **Refusals that keep the form open.** A preview from the form that is refused with
    `missing_argument` or `missing_money_fact` naming arguments does not open the preview
    dialog. The form stays open with what was typed, shows the refusal, reveals the named
    fields (adding the group or the map row when it is absent), scrolls the first into view
    and focuses it. `details.candidates` are offered as buttons, and the choice is sent on
    the next preview. An empty candidate list marks the field required with the refusal's
    message. A missing money fact shows "Not given: <fact>" on its field.
  - **The details pane in Edit** (`EntityFields.tsx`, `EntityPanel.tsx`). A field whose
    value is an object or a list is rendered with the same generated controls, from the
    catalog schema of the operation and argument its edit hint names. A JSON textarea
    remains only where that schema is `x-open-shape`. With no shape from the catalog the
    field has no input: the value and a button "Edit in the operation form". On the 141
    nodes of the default world, 180 such fields are structured, 7 `filter` fields are JSON,
    and none falls back.
  - **Smaller form pieces.** A rule addressed by trigger offers `occurrence` as a select
    when two rules of the profile share the trigger. `clone_vendor.product_id_map` gets one
    row per product of the picked vendor. `mcc` is a text field: the form sends what
    is typed as a string, and the service takes a string or an integer. A number is typed
    into a text input with a numeric keypad hint, and text that is not a decimal number
    (`5e`, `3-`, `0,5`) is reported as "not a number" and stops the preview.
  - **In the browser**, on the default world (the run on the committed bundle is under
    **Results at delivery**),
    `create_vendor`, `create_pop`, `kit_prepaid_issuer`, `kit_channel` and
    `kit_four_party_card_path` were each filled through the controls with no textarea at any
    step and previewed valid; existing parties were chosen from pickers (the correspondent
    picker offers only the custodian). All 116 forms were opened in full: the only textareas
    are the two `filter` arguments, and no field lacks a control or a name.
- **Fix 4, last product (decision 27).**
  - **Cascade** (`editor/operations/delete_ops.py`). `delete_product` with `cascade` on a
    vendor's last product also deletes the vendor, with or without references to the
    product. The preview's `removed` list holds the product, then `{"kind": "vendor", "why":
    "the delete leaves it with no product"}`, then the rows removed. References to the
    vendor are settled by the same cascade pass. The result equals `delete_vendor` with
    `cascade` for every vendor of the three configs and the test fixture.
  - **The other paths.** `refuse`, `rebind` and `remove_dependents` on a last product are
    refused unless the batch leaves the vendor with a product or without the vendor. With
    references and the default path the reason is `references_remain`; otherwise it is
    `would_leave_vendor_without_product`. `rebind` asked on a last product gives the second
    reason whatever the map says.
  - **Refusal details.** Every such refusal carries `target`, `references`, `choices`
    (`cancel` and the paths that can be used), `unavailable` (path to reason sentence) and
    `also_deletes` (what `cascade` deletes beyond the target; for a last product `[{"kind":
    "vendor", "vendor_id": ...}]`). `would_leave_vendor_without_product` also keeps
    `vendor_id`, `product_id`, `companion` and `codes`. `details.blocked` is retired.
  - **Paths true for the batch** (`registry._judge_paths_in_batch`, `errors.PathTrial`,
    `OperationError.in_batch`). In a batch of more than one operation, each path except
    `rebind` is tried on a copy in place of the refused operation. A path whose trial stands
    is in `choices`. One refused elsewhere is in `unavailable` with "with this path the
    batch is refused at operation N (op): <message>". When no path is left, `choices` is
    `["cancel"]`.
  - **The delete that answers for the vendor** (`OpContext.kept`). When several deletes of
    one batch meet the same vendor at its last product, the last of them is the one refused,
    with `cascade` judged for it; an earlier one that a later operation followed with a
    product stands.
  - **A vendor renamed later in the batch.** The refusal raised at the end of the batch
    names the vendor by the id it has then (`details.target.vendor_id`, `details.vendor_id`,
    `details.also_deletes`), keeps the key the delete ran with in `details.target_when_run`,
    and gives both ids in its sentences.
  - **`rebind_map`** is one closed shape per operation: a map whose keys are `*` or the
    reference paths a refusal lists and whose value is a group of id fields with `x-ref`. A
    bare id as the target is `invalid_argument`; a key the group lacks is
    `unknown_argument`.
  - **The dialog** (`DeleteDialog.tsx`, `lib/deleteFlow.ts`). A path in
    `details.unavailable` is shown disabled with its reason. A path that is neither usable
    nor given a reason is not shown. The Cascade button reads "Cascade: also delete vendor
    'x'" when `also_deletes` is not empty. The dialog also opens on
    `would_leave_vendor_without_product`. Rebind is filled through one labeled picker per
    remaining reference ("rebind <reference path> to"), with the entries of
    `helpers.references`; when two or more references take the same field, one more picker
    sets them all. The key `*` is sent only when the kinds of reference write different
    fields; otherwise each reference gets its own entry by path, so a product chosen for the
    product references is never sent with the vendor chosen for the vendor references. The dialog has no raw input. When the chosen path
    stands and another delete of the batch then asks its own question, the dialog goes on to
    that question.
  - **On the unchanged default world**, each of the three Pop-linked last products (two
    instruments, one channel) offers `cascade` alone, with a reason for `rebind` and
    `remove_dependents` and the vendor in `also_deletes`. The cascade preview lists the
    product, the vendor, the link and the opening rows. Confirm removes both and the export
    loads; undo restores the YAML text exactly.
- **Fix 5, companion fixes and `delete_pop` (decisions 28–29).**
  - **`companion_fixes[]`** (`editor/companion_fixes.py`). Every successful preview body
    carries the list; it may be empty. An entry is `{fix_id, code, text, operations[{op,
    args}]}`. It is computed on the document the whole batch leaves, only for a code the
    preview's validation reports, and it is never applied unasked. The finder is called one
    way, `companion_fixes(before, after, validation, renames)`, with the batch's rename
    record (`OpContext.renames`, `registry.NO_RENAMES` when nothing was renamed), so a
    vendor or product renamed in the same batch is matched by its final id.
  - **Rule 1, `E_INVOICE_PARTY_PRODUCT_MISSING`** (`fix_id` `<code>:<vendor ids>`). It
    applies when a vendor owned exactly one product before the batch, owns more after it,
    and that product is still there. The sides covered are a fee payer (also the implied
    `payer_role`), a fee beneficiary, and a demand creditor or debtor, where the role is
    bound with `agent_id` alone, and a side written as `ctx.instrument.<role>` where the
    instruments bind that role with `agent_id` alone. The operations are `set_fee_parties`
    and `set_demand_parties`, pointing each side at a role that names the product the vendor
    owned before the batch: a role every product concerned already binds to that product,
    else a new role `<role>_product` bound with `set_role_binding`. A fee beneficiary keeps
    `beneficiary_role` and gets `beneficiary_product_role`. The original role binding is
    never changed. Several vendors grown in one batch give one entry.
  - **When no fix, or only part of one, is offered.** No fix when the vendor already owned
    several products. A side whose product cannot be told on every product that reads it
    gets no operation and is named in the text after "no fix is offered where". A new role
    is not bound on an instrument when it would name a product, other than that instrument,
    which the instrument does not already name by `product_id`; that side is named in the
    text too, with the reason. When no side can be repaired, the list has no entry for the
    code.
  - **Rule 2, `E_POP_SETTLEMENT_INVALID`.** A Pop binds a custodian and a rail's
    `sd_load_pop_to_rail.debtor_role` is `ctx.pop` (`fix_id` ending `:load_payer`):
    `set_demand_parties` to `load_payer`, plus `update_settlement_demand` and `update_fee`
    adding the `Load-Funding` trigger on `sd_load_pop_to_rail` and `fee_funding_rail_load`
    where it is missing. These are the primitives `kit_bank_pop` applies. No Pop binds a
    custodian and the debtor is `load_payer` (`fix_id` ending `:ctx.pop`):
    `set_demand_parties` to `ctx.pop`; the triggers stay.
  - **The accept button** (`PreviewDialog.tsx`, `useEditorSession.acceptCompanionFix`). Each
    fix shows the code, its sentence, its operations and one button, "Add N operations to
    this batch and preview again". The button sends one `POST /preview` with the open batch
    followed by the fix's operations, and the answer replaces the open preview. Confirm then
    applies batch and fix as one batch and one undo step. When the open preview is the
    tray's, the tray takes the fix's operations too. A preview made by the assistant or by
    an MCP host goes through the same dialog; the preview with the fix is the page's own.
  - **Runs on the unchanged engine.** A second product on a shipped issuer of the default
    world offers one fix of three operations that reuses `product_role`; batch and fix are
    valid. Over 40 ticks the invoice, settlement-resolution and paying transfer events that
    name the original product equal the world without the second product event for event
    (for `prod_prepaid_alpha`: 84 invoices, 82 paid, 248689.51 paid by it, 1822716.46 paid
    to it). Banking the first Pop of the test fixture with `bind_pop_custodian` offers the
    `load_payer` fix; in the fixed world the tick 1 load of 150000.00 is paid as a claim leg
    of 20000.00 and then a cash leg of 130000.00. Unbanking the last Pop of the default
    world offers the `ctx.pop` fix; 8 load invoices (85146.64) are paid from `pop_cash`
    alone in 4 ticks.
  - **`delete_pop`.** Its catalog entry has `on_reference` `refuse | remove_dependents |
    cascade` and no `rebind_map`. Its refusal has `choices` `["cancel", "remove_dependents",
    "cascade"]`, with `rebind` in neither `choices` nor `unavailable`. A call with
    `on_reference: "rebind"` is refused with the stable reason `rebind_not_offered` (a guard
    in the registry, `registry.argument_guard`, before the argument check); the message says
    `remove_dependents` removes the Pop's opening row. The dialog shows no Rebind for it.
- **Fix 6, MCP undo and export (decision 30).**
  - **Twelve tools** (`engine/world_builder/mcp/tools.py`), in the order of the spec table:
    `open_session`, `get_world_summary`, `get_entity`, `list_diagnostics`,
    `list_operations`, `explain_diagnostic`, `preview_operations`, `apply_preview`,
    `undo_last`, `save_draft`, `list_drafts`, `export_world`.
  - **`undo_last {session_id, revision, confirm}`** calls `EditorSession.undo_last()`, the
    code path of `POST /session/{id}/undo`. Refusals, in this order: an unknown session;
    `confirmation_required` unless `confirm` is exactly `true`; `stale_revision` unless
    `revision` is an integer equal to the session's current revision; `nothing_to_undo` on
    an empty stack. `confirmation_required` and `stale_revision` carry `undone: null`, the
    current `revision` and `last_applied {label, operations}`. Success returns the session
    brief, the new `revision`, `undone {label, operations}` and `validation`. A repeated
    call, and a call after the page applied, undid or redid something, is `stale_revision`.
    The session brief gains `undo_label`.
  - **`export_world {session_id}`** calls `EditorSession.export()`, the gate of `POST
    /session/{id}/export`. Success returns `yaml_text`, `warnings`, `revision`, `dirty` and
    `exported: true`. A refusal is an `isError` result with reason `export_refused`,
    `errors[]`, `error_count`, `valid`, `status: 409` and `exported: false`; it covers hard
    errors, a text that does not parse, and a valid draft that cannot be written. The tool
    takes no path and writes no file.
  - **`preview_operations`** returns `route_mismatches` and `companion_fixes` in full, and
    its `next` text names each list that is not empty. A kit refusal reaches the host whole,
    with `details.missing` and `details.candidates`.
  - **The in-app assistant is offered neither tool.** Its tools stay `get_entity`,
    `describe_operations` and `preview_operations` (`assistant.py`). A model that calls
    `undo_last` or `export_world` anyway gets a refusal as the tool result, and the
    document, the revision and the undo depth are unchanged.
  - **Hosts.** `tools/wb_mcp_node_host_check.mjs` expects the twelve tools and adds five
    checks (`undo_without_confirm_refused`, `undo_stale_revision_refused`,
    `undo_with_confirm`, `export_world`, `export_refused_on_hard_error`). The Python SDK
    host test also undoes and exports.
- **Fix 7, cleanup (decision 31).**
  - **Removed test.** `test_c14_nothing_the_simulation_runs_on_is_changed` is gone from
    `tests/test_world_builder_editor.py`, with its helpers `SIMULATION_PATHS` and
    `_base_of_this_branch`. `test_c14_the_export_of_an_edited_valid_world_loads` stays.
  - **No simulation path changed in this pass.** `git diff --stat a5c41a1 -- engine/config
    engine/simulation engine/agents engine/pipeline engine/api configs client frontend
    tests/fixtures` is empty. `docs/spec` is as the spec commit `6b31f59` left it.
  - **Kit descriptions.** The summaries, `authors`, argument descriptions, companions and
    codes of the issuer, channel, path-sink and four-party kits say what the kits now do:
    ids read from the document, `route_mismatches`, `instrument_roles`, scheme settlement
    with its required opening, the `Onboard` intent, and the float on the issuer's
    settlement claim.
  - **MCP prompts** (`mcp/content.py`). `WORKING_RULES`, which all three prompts include,
    has 16 rules. New or changed: tell the user every route mismatch and companion fix, and
    that a fix may leave a side unrepaired; `undo_last` after confirmation with the revision
    last reported; leave a kit's intent ids and roles out and take candidates to the user;
    the four-party path settles at the scheme and its container opening is a money fact the
    user names; a kit-built issuer declares `Onboard`; arguments that name an entity come
    from the world; the delete paths, the last-product cascade and `delete_pop` without
    rebind; `export_world` only without a hard error. The server instructions and the tool
    descriptions say the same.
  - **Assistant rules** (`assistant.py`, `ASSISTANT_RULES`, 14 rules). The same points, and
    that the assistant has no undo and no export tool: those belong to the MCP server.
  - **README** (`engine/world_builder/README.md`). The twelve tools with Undo and Export
    sections; what a preview reports; the two companion-fix rules and the case with no new
    role on an instrument; kits reading ids, `instrument_roles`, `Onboard` and the
    four-party settlement; the last-product cascade, the unavailable-path reasons and
    `delete_pop`; structured forms; the assistant's limits.
  - **No flag for the old behavior.** `instrument_intent_unhandled` and `details.blocked`
    appear nowhere in the editor or page source. The string form of a rebind target and the
    scheme's `receipt_opening_amount` are refused, and the old last-product rule is gone,
    with no alias. The tests that relied on them are migrated.
- **Beyond the seven fixes.** The review rounds of this pass added these.
  - **Batch tray.** Each queued operation has an "edit" action that opens its form with its
    arguments (`BatchTray.tsx`, `App.tsx`). A batch preview refused with `missing_argument`
    or `missing_money_fact` that names arguments opens the form of the operation at
    `refusal.index`, titled "Operation N of the batch (M)", with the refusal and its
    candidates; "Preview batch (M)" writes the form back to its slot and previews the whole
    tray. Before, a kit queued in the tray that asked for a choice could only be removed and
    filled again. The unused-id buttons also leave out ids the other queued operations
    create.
  - **Keyboard and layout in dialogs** (`Modal.tsx`, `OperationForm.tsx`, `styles.css`). A
    dialog takes focus when it opens, keeps Tab and Shift+Tab inside it, and gives focus
    back to its opener when it closes. The operation form is a refusal banner, one scrolling
    region, and the actions outside that region, so a focused field is no longer under the
    footer; after a refusal the asked field with its message and candidates is scrolled to
    the middle. Measured before the change: 8 of the first 60 focus stops of
    `kit_four_party_card_path` were covered by the footer, among them
    `scheme.settlement_opening_amount`, and 93 Tab presses were needed to reach a form from
    the button that opened it.
  - **Form details.** A map row whose key is being typed stays an authored row until the key
    input is left, so a key that begins with a fixed key's name can be typed. A product
    picker no longer narrows itself to the vendor its own pick filled in. Two choices of one
    object with the same alternatives are named by what their keys share ("source: container
    / claim"), and a multi-select option is named "<path>: <value>", so no two controls of a
    form share a name.
  - **One money fact per opening row per batch** (`OpContext.opening_fact`, `world_ops.py`).
    An opening row that several operations of one batch write is named once; each other
    writer is listed in the fact's `also_written_by` as `{operation, from_kit}`. The fact
    shows the amount and the currency the row holds at the end of the batch: when a later
    operation rewrites an opening a kit named, the fact shows what the batch leaves and no
    longer carries `given_as`. A whole kit
    world built in one batch named "Custodian cash" three times and "Issuer customer-funds
    cash" twice before; each is named once now.
  - **`clear_product_claim`** refuses with the details of a guided delete: `target`,
    `references`, `choices` (`cancel`, `remove_dependents`), `unavailable` with a reason for
    `rebind` and `cascade`, and `also_deletes: []`. The dialog shows the two paths disabled
    with their reasons.
  - **Malformed and tightened shapes.** A vendor whose `products` list holds entries that
    are not mappings is judged the same way by the refusal and by the cascade.
    `coding_table` entries, `entity_roles` values, `clone_vendor.product_id_map` and
    `set_fx.frankfurter_sources[].country_provider_map` are closed shapes checked by the
    argument check; a malformed `coding_table` or an `accepted_instrument_classes` value
    that is no product class is refused by the kit's own check.
  - **Reference index fields.** `posting_rule` and `asset_transfer` entries carry `index`,
    `occurrence` and `count`; `posting_rule` entries also `posts` (`purchase`, `refund` or
    null). `outgoing_intent` entries carry `delivers_purchase` and `delivers_refund`.
    `container` entries carry `has_opening` and `opening_products`, `claim` entries
    `has_opening`, `ledger` entries `mapped`. Pickers that address an existing rule, opening
    row or ledger map use them, and so do the id pickers of `kit_prepaid_issuer` and
    `kit_four_party_card_path`.
  - **Capture scripts for the page tests.** Each of the eight JSON fixtures under
    `world-builder-frontend/src/__tests__/fixtures/` is written by a script from the answers
    of a running service. `scripts/capture-fixtures.mjs` writes and checks (`--check`) five
    of them (`kitCatalog.json`, `inspectCaptured.json`, `kitRefusals.json`,
    `editorPayloads.json`, `assistantPayloads.json`), with `capture_editor_payloads.mjs`,
    `capture_assistant_payloads.mjs` and `captureSupport.mjs` beside the fixtures;
    `capture_delete_flow.py`, `capture_delete_last_product.py` and
    `capture_preview_findings.py` write the other three. `capturedPayloads.test.ts` holds,
    for the editor and assistant fixtures, that every preview body carries both finding
    lists, that no machine path is in them and that no key is in the assistant file.
  - **Acceptance tests written from the spec text.**
    `tests/test_world_builder_review_kits.py` (criteria 21–26),
    `tests/test_world_builder_review_editor.py` (criteria 27–30) and
    `tests/test_world_builder_review_mcp.py` (spec 101 criteria 9–10) go through the session
    API, the real loader and the real engine, and use a route walker of their own.
  - **Found by the last review round and fixed.**
    - `clone_vendor` refuses a vendor that has no product when the operation runs
      (`not_allowed`). Before, a batch could empty a vendor with a delete, copy it, and
      leave the copy with no product.
    - `kit_channel`, `kit_path_sink` and `kit_four_party_card_path` refuse a destination or
      path role whose name equals a role the kit binds to the new party itself
      (`invalid_argument`). Before, the destination silently replaced the kit's own binding.
    - A proposal from the assistant that arrives while the author has a preview, a form, the
      drafts list or the unsaved-changes question open is not shown over it. It stays
      pending, with a banner and the panel's Review. Before, it replaced the content of an
      open tray preview, and Confirm applied the assistant's batch and emptied the tray.
    - With two dialogs open, Escape closes the top one only, and focus returns into the
      dialog under it.
    - The tray's edit, remove and Clear are disabled while its preview is in flight.
    - In a world with no custodian product, the Pop's custodian field in the pane is the
      structured group and no longer a text box that sent a string.
    - A fee `count_cost` typed with no currency is sent as `{amount}`, as the catalog
      accepts it.
  - **`list_operations` index.** The index answer of the MCP tool leaves out
    `helpers.references` (46 KB on the default world); the answers with `group`, `names` or
    `detail: "full"` carry it, and the tool description and the prompts say where it is.

### Simulation paths unchanged in this pass

Fix 7 removes the test that held this and asks for it to be shown here.

- `git diff --stat a5c41a1 -- engine/config engine/simulation engine/agents engine/pipeline
  engine/api configs client frontend tests/fixtures` is empty: no file of the config schema
  and loader, the model, the agents, the pipeline, the simulation API, the shipped configs,
  the TUI, the play UI or the test fixtures differs from the delivery under review.
- `git diff --stat 6b31f59 -- docs/spec` is empty: the specs are as the spec agent left
  them.
- The simulation-side tests (everything outside `tests/test_wb_*` and
  `tests/test_world_builder*`) give the same counts as at `a5c41a1`: 920 passed, 1 skipped.
  `tests/test_money_storage.py`, which forbids the shipped container names in engine
  source, is among them.
- Every file this pass changes, counted from the spec commit `6b31f59`, is under
  `engine/world_builder/`, `world-builder-frontend/`, `tools/wb_mcp_node_host_check.mjs`,
  `tests/test_wb_*.py`, `tests/test_world_builder*.py`, `CLAUDE.md` or this file.
- Validity is still the loader's answer. The editor has no second validator.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The `git diff --stat a5c41a1 -- …` of the section above is empty. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | The editor writes YAML. It emits no intent and runs no tick. The route reader in `editor/routes.py` reads the draft to report mismatches and decides nothing at run time. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No shipped config changed. The scheme settlement a kit authors is two settlement demands and two payment policies, in the fields chapter `40` gives them. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Simulation-side suites as at `a5c41a1`. The acceptance tests run kit-built and edited worlds in the unchanged engine (criteria 21, 22, 24, 25, 26, 29). |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event, snapshot field or simulation API response added or changed. |

### Results at delivery

Recorded on 2026-12-31, Python 3.13.18, Node 22.24, in the cloud container, on the tree
of the work commit.

| Check | Command | Result |
|---|---|---|
| Python suite, `tests/test_tui.py` left out | `python -m pytest tests -q -p no:cacheprovider --ignore=tests/test_tui.py` with `WB_MCP_NODE_SDK_DIR=<dir>` | **3043 passed, 1 skipped (478 s)** |
| of which the simulation side | the same with `--ignore-glob='tests/test_wb_*' --ignore-glob='tests/test_world_builder*'` | 920 passed, 1 skipped |
| of which the World Builder | `tests/test_wb_*.py tests/test_world_builder*.py` | 2123 passed, 0 skipped |
| MCP and assistant tests with both SDK hosts | `tests/test_world_builder_mcp.py tests/test_world_builder_review_mcp.py tests/test_world_builder_assistant.py` with `WB_MCP_NODE_SDK_DIR=<dir>` | 169 passed, 0 skipped |
| Page type check | `npx tsc --noEmit -p .` in `world-builder-frontend/` | clean |
| Page tests | `npm test` in `world-builder-frontend/` | **38 files, 844 tests passed** |
| Page fixtures | `node scripts/capture-fixtures.mjs --check <service URL>` | the five fixtures equal what the service answers; the three written by the Python capture scripts were compared by the read-only check of stage 4 and are equal |
| Page build | `npm run build` in `world-builder-frontend/` | built; the bundle in `engine/world_builder/ui/` is the one committed (`index-Bni0Ju8X.js`, `index-CeyKE74_.css`, `elk.bundled-csHVWS3L.js`) |
| Simulation paths unchanged | `git diff --stat a5c41a1 -- engine/config engine/simulation engine/agents engine/pipeline engine/api configs client frontend tests/fixtures` | empty |
| Forbidden container names | the five names of `test_default_world_runs_with_the_bank_renamed_and_no_engine_code_names_it`, searched in every `.py` under `engine/` and `client/` | none |
| Shipped ids in the editor source | every vendor, product, Pop, profile and fee id and every non-reserved intent id of the three shipped configs, searched by word in `engine/world_builder/**/*.py` | none |

- **The one skip.** `tests/test_web_client_serving.py` skips one test because
  `frontend/dist` is not built here (the play UI is not part of this pass). The TypeScript
  SDK host test ran (`WB_MCP_NODE_SDK_DIR` named a scratch directory with SDK 1.32.3); it
  skips where that variable is not set. The Python SDK (`mcp` 2.3.0) is installed here.
  Neither SDK is a project dependency.
- **`tests/test_tui.py`** is left out of the regression run. Run alone on this tree:
  6 failed, 107 passed (the four `test_selectable_log_*` tests and the two parameters of `test_h84_older_and_live_are_keyboard_reachable_and_the_run_strip_is_unchanged`; the seventh failure recorded for the first delivery, `test_h90_world_summary_and_controls_sub_tabs`, passed this time). The same tests fail in this container on a clean `main` (no server is
  listening and the client's reconnect notice lands in the log). This pass changes nothing
  under `client/`.
- **No test is marked as expected to fail**, and none was skipped or weakened to pass.
- **Browser pass on the committed bundle** (Chromium, the page served by the service at
  `GET /`, default world). No page error. The only console lines are the two 422 answers
  that open the delete dialog.
  - **Criterion 27.** `create_vendor`, `create_pop`, `kit_prepaid_issuer`, `kit_channel` and
    `kit_four_party_card_path` were each filled through the controls and previewed valid,
    with no textarea at any step. Existing parties came from pickers; the correspondent
    picker offered only the custodian product. Before anything was typed, the issuer kit
    marked `correspondent_product` and its three opening amounts as required money facts,
    and the four-party kit marked `scheme.settlement_opening_amount`. The issuer kit's
    purchase and refund ids were left empty, with the hint that they are read from the
    document.
  - **All 116 forms** were opened in full. The only textareas are `add_fee.filter` and
    `update_fee.filter`. No field lacks a control or a name.
  - **Route mismatch.** A batch that leaves two mismatches previews valid, shows the two
    rows above the diff (the refund "does not raise the balance", the purchase "does not
    lower the balance") and leaves Confirm enabled.
  - **Companion fix.** A second product on an issuer previews invalid with
    `E_INVOICE_PARTY_PRODUCT_MISSING` and offers one fix. Accepting it previews batch and
    fix as valid; confirm applies them as one step, and undo restores the document.
  - **Last product.** Deleting a linked last product opens the dialog with three
    references. Cascade reads "Cascade: also delete vendor 'vendor_alpha'"; Rebind and
    Remove dependents are disabled with the reason. The cascade preview lists product,
    vendor, link and opening rows; confirm and undo work.
  - **The last round's page fixes** were each run on the committed bundle with the scripts
    that reproduced them: a number box holding `5e` says "Not a number." and Preview is
    disabled; a `count_cost` with no currency is sent as `{amount}`; the custodian field
    in a world with no custodian is the structured group; the delete dialog sends each kind
    of reference its own target; the tray cannot be changed while its preview runs; a
    proposal that arrives over an open tray preview or an open form waits as pending.

### Criteria and the tests that show them

`RK` = `tests/test_world_builder_review_kits.py`, `RE` = `tests/test_world_builder_review_editor.py`,
`RM` = `tests/test_world_builder_review_mcp.py`, `FE/` = `world-builder-frontend/src/__tests__/`.
The three `R*` files were written from the spec text by agents that had not implemented the
fixes. They go through the session API, the real loader and, where a criterion says "running",
the real engine. The implementers' own tests are in `tests/test_wb_kits.py`,
`test_wb_routes.py`, `test_wb_companion_fixes.py`, `test_wb_rename_delete.py`,
`test_wb_catalog_shapes.py` and `test_world_builder_mcp.py`.

Spec 97:

| # | Criterion | Tests | Run in the simulation |
|---|---|---|---|
| 21 | Issuer kit with no ids fits the shipped routes | `RK::test_c21_*` (5) | `test_c21_linked_to_the_existing_pop_a_cleared_purchase_lowers_customer_funds_at_the_new_issuer`: export loaded, engine run, the Pop's `customer_funds` row at the new issuer falls when the purchase clears |
| 22 | Channel kit to `ctx.instrument`, to the acquirer, and the four-party kit deliver under the posted ids | `RK::test_c22_*` (5) | `test_c22_with_a_share_of_the_pops_spend_at_the_new_channel_a_purchase_moves_customer_funds`: each of the three exports run; every purchase from the new channel has a posting out of the row for its amount |
| 23 | Two candidates fail the preview and list both; a given id is used | `RK::test_c23_*` (9) | not asked |
| 24 | `route_mismatches[]`: reported and not refused; a pair repaired in the batch reports none; unrelated edits and kit-only worlds report none | `RK::test_c24_*` (15); `FE/PreviewDialog.findings.test.tsx`, `FE/App.previewFindings.test.tsx` | `test_c24_the_consequence_the_report_names_is_what_the_simulation_does` |
| 25 | Kit-only four-party world loads; net purchase settlement and a net refund are paid; the opening is a required money fact; three money rows | `RK::test_c25_*` (11) | `test_c25_net_purchase_settlement_is_paid_from_the_issuers_settlement_claim_into_the_scheme_container`, `test_c25_a_net_refund_is_paid_back_from_the_scheme_container_into_the_issuers_settlement_claim`, `test_c25_an_optional_scheme_fee_is_received_in_the_same_container` |
| 26 | `add_fee` on `Onboard` on a kit-built issuer profile loads | `RK::test_c26_*` (4) | `test_c26_the_fee_accrues_when_the_pop_onboards_to_the_kit_built_card` |
| 27 | Five forms filled and previewed with no JSON typed; parties from pickers; money facts marked before submit | `RE::test_c27_*` (15); `FE/OperationForm.criterion27.test.tsx`, `FE/OperationForm.catalogWalk.test.tsx`, `FE/App.forms.test.tsx`; the browser run under **Results at delivery** | not asked |
| 28 | Deleting a linked last product on the unchanged default world | `RE::test_c28_*` (5); `tests/test_world_builder_editor.py::test_c28_*`; `FE/DeleteDialog.test.tsx`, `FE/App.delete.test.tsx`; the browser run | not asked (the export after confirm is loaded) |
| 29 | Companion fix for a second product; debtor fix when banking the first Pop and unbanking the last | `RE::test_c29_*` (7); `FE/PreviewDialog.findings.test.tsx` (accept button) | `test_c29_after_the_party_fix_the_original_product_pays_and_receives_as_before`, `test_c29_banking_the_first_pop_offers_the_debtor_fix_and_the_load_is_paid_from_claim_then_cash`, `test_c29_the_debtor_fix_adds_the_load_funding_triggers_a_rail_lacks`, `test_c29_unbanking_the_last_pop_offers_the_debtor_fix_and_the_load_is_paid_from_cash` |
| 30 | `delete_pop` on a banked Pop does not offer `rebind` | `RE::test_c30_*` (3); `tests/test_world_builder_editor.py::test_c30_*` | not asked |

Spec 101:

| # | Criterion | Tests |
|---|---|---|
| 9 | `undo_last` refused without confirm or with a stale revision; with both it restores the document before the last batch | `RM::test_mcp_c09_*` (6, one over a real stdio process with the Python SDK client, one with a change made through the page's store); `tests/test_world_builder_mcp.py::test_c09_*`; the TypeScript SDK host check |
| 10 | `export_world` refused on a hard error, loadable YAML for a valid draft | `RM::test_mcp_c10_*` (6); `tests/test_world_builder_mcp.py::test_c10_*`; the assistant is offered neither tool: `RM::test_mcp_c10_the_in_app_assistant_is_offered_neither_undo_last_nor_export_world`, `..._an_assistant_that_calls_either_tool_anyway_changes_and_exports_nothing` |

Criteria 1–20 of spec 97 and 1–8 of spec 101 keep their tests of the first delivery
(`test_c01_…`–`test_c20_…` in `tests/test_world_builder_editor.py`, the stdio test and its
companions in `tests/test_world_builder_mcp.py`); they pass in the runs above. Tests that
asserted the behavior this pass replaces were migrated, not kept: the kit tests that passed
explicit ids only to make routes fit, the delete tests of the old last-product rule and of
`delete_pop` with `rebind`, and the page tests of the JSON inputs.

### Manual checks

- **The MCP server attached to Claude Code: done.** Claude Code 2.1.358, started headless
  with an MCP config that names only `python -m engine.world_builder.mcp` and with only the
  server's tools allowed. The server connected and listed its 12 tools. The model read the
  brief resource, then:
  1. `open_session {template: "prototype_v3_runtime_example"}`: revision 0, valid, one
     warning (`W_NEED_UNSERVED`).
  2. `get_world_summary`: 8 vendors, 8 products, 1 Pop with `daily_active` 0.4.
  3. `list_operations` (index, then `names: ["update_pop"]`).
  4. `preview_operations` with `update_pop {pop_id: "pop_main", daily_active: 0.41}`: valid,
     diff `world.pops[pop_main].daily_active` 0.4 to 0.41, no route mismatch, no companion
     fix.
  5. `apply_preview` with `confirm: true`: revision 1.
  6. `undo_last {revision: 1, confirm: true}`: `update_pop` undone, revision 2, not dirty.
  7. `export_world`: `exported: true`, and the YAML holds `daily_active: 0.4`.

  The run took 14 turns with no error. It was done twice, the second time on the final
  tree. The first run led to one change: the index answer of `list_operations` was 104 KB,
  too large for the host to show inline, so the index no longer carries
  `helpers.references` (limit 21 has what remains).
- **The in-app assistant against a real OpenAI-compatible provider: not done, left to the
  owner.** No provider key is available in this container, and the handoff says not to read
  credentials from another tool. What was run instead: the assistant's tests against a
  local stand-in endpoint (criterion 11 and 12 of the first delivery, and the tests that it
  is offered neither `undo_last` nor `export_world`), and the page with a scripted endpoint
  in the browser. To do the check: start `python -m uvicorn engine.world_builder.service:app`,
  open the page, open the default world, connect the assistant with a base URL, model and
  key, and ask it to change the price of a fee. The proposal should arrive as a preview that
  names `set_fee_price`.

### Review of this pass

The work was done in four stages, each a set of parallel agents with separate areas,
followed by checks by agents that had not written the code.

- **Stage 1** built the seven fixes in five areas (kits, deletes, companion fixes, MCP,
  catalog). Each area was then re-checked by a second agent that tried to break it.
- **Stage 2** built the forms, the preview findings and the catalog shapes, with an
  integrator that ran the whole World Builder suite.
- **Stage 3.** Acceptance tests for criteria 21–30 and 9–10 were written from the spec text
  by agents that had not implemented the fixes. Five reviewers then read the delivery
  adversarially, and each finding was checked by a second agent that tried to refute it:
  19 findings, 18 confirmed, 1 refuted. The confirmed ones were fixed, except two left for
  a ruling (open points 15 and 16; the first is fixed in part) and one case of a third (the
  boolean case of open point 21). The writers of the acceptance tests also found one gap in
  the spec (open point 3).
- **Stage 4** reviewed the stage 3 repairs the same way with four reviewers: 19 findings,
  13 confirmed, 6 refuted. All 13 were fixed, and each fix has a test that fails without
  it. The two that mattered most: an assistant proposal could replace the content of an
  open tray preview so that Confirm applied the assistant's batch, and a money fact could
  state an opening the previewed document did not hold. The refuted findings reproduce as
  facts and were judged not to breach the spec. They are recorded as limits 22 to 24 and
  open point 27, and one led to a change of wording in the MCP and assistant rules.

After stage 4 a read-only agent ran the whole World Builder suite, the fixture checks, the
type check, the page tests and the browser script, and made no edit. The runs under
**Results at delivery** are mine, on the final tree.

### Readings where the specs leave room

Kits and routes:

1. **Which routes give the issuer kit its candidates.** Spec 97 says "the ids under which
   routes ... reach an instrument". This is read as routes followed to the instrument the
   kit is about to create, with the roles it will bind. Where instruments exist it gives the
   same ids, and it also fits an issuer added after a channel when no instrument exists yet.
2. **Role selectors as candidates.** Two selectors that name the same product are one
   candidate. Zero candidates also fail, with an empty list. An entry the author gives in
   `instrument_roles` is bound even when no route reads it.
3. **"Existing channels forward ... to that product"** is read as the ids under which that
   product is visited on walks from existing channels, at any depth. For
   `ctx.instrument.<role>` the products are what the role resolves to on the instruments the
   channel accepts.
4. **Authorization suggestions.** `kit_channel` keeps `Purchase-Authorization` and
   `Refund-Authorization`; the four-party kit keeps `<spend>-Authorization`. With two
   existing channels that deliver different authorization ids the suggestion is used and
   nothing is refused, as the spec words it.
5. **"The preview says where it was read"** names no field. It is a `notes[]` entry of kind
   `read_from_document` with `message` and `source`; the page shows it in the Notes section
   of the preview.
6. **When a mismatch of the draft is said again.** "A route whose channel, instrument, or
   path the batch created or changed" is read as: the product is new, its mapping differs,
   or the mapping of the profile it binds differs, for the channel, the instrument and every
   product the message's walk visits, branches included. A vendor-level field such as
   `vendor_label` is not a change of the product. A profile several products bind marks the
   routes of all of them.
7. **Broken routes.** A route with a leg that cannot be resolved, or a cycle, is left out of
   the mismatch report, as the spec says. The ids it does deliver still count as kit
   candidates. An instrument whose profile is missing is left to the loader.
8. **Posted ids** leave out reserved ids and every fee id, `penalty_fee_id` and settlement
   demand id of any profile. A profile with no refund posting is reported as posting a
   refund on no intent id.
9. **The consequence sentence.** The spec writes "the refund does not raise it"; the entry
   says "the refund does not raise the balance".
10. **A taken product id.** The issuer kit skips fitting when its `product_id` is already
    used, so the refusal stays `id_in_use`.
11. **"The same resolution the loader uses"** is built as a separate reader of the raw draft
    that shares no code with the loader and was compared with it on generated worlds. It
    works on drafts the loader rejects.
12. **What else a kit reads from the draft.** `x-from-document` is also on every kit
    `currency` and on `kit_bank_pop` `claim_ref`, `opening_amount` and `daily_income`, which
    a kit reads from the draft when they are omitted.

Scheme settlement:

13. **The `settlement` object** is a top-level argument of `kit_four_party_card_path`, as
    the spec sentence words it, not `scheme.settlement`.
14. **"Replaces `receipt_opening_amount`"** is read as: the scheme takes neither
    `receipt_opening_amount` nor `names.receipt_container_ref`, and both are refused there.
15. **A negative scheme opening** is accepted, like the rail's: the container belongs to a
    sink class.
16. **The float** is worded as the amount by which the refunds of a day exceed its
    purchases. That matches the runs, where the purchases of a tick reached the claim before
    the refund drew it. The engine code was not read for that order.
17. **One row for the correspondent.** `correspondent_product` is marked with the row
    "Issuer settlement claim", though its cash also backs the fee claim. A backing-cash
    top-up is marked with the row of the cash it raises, because "Backing cash top-up" is
    not a row of the spec table.

Forms and catalog:

18. **A hint never blocks.** "Required fields and required money facts are marked before the
    author submits" is read as mark and warn. Only JSON Schema `required` and unreadable
    text stop a submit; the operation makes the refusal.
19. **No required mark on `update_*` and `set_*` top-level arguments.** The handler refuses
    only what the result lacks, so a mark would be false. The description says it. A
    requirement that depends on the document (the first `set_money`, `set_fx`,
    `set_currency_catalog`) is also said in the description.
20. **`pipeline_profile_id` of a Generic or Sink product** is marked required in every
    world, though the operation refuses only while the document has a pipeline section.
21. **The destination of `kit_channel` and `kit_path_sink`** is published as a choice,
    because the condition vocabulary cannot say "does not begin with `ctx.`". In the form,
    `destination_role` appears after the alternative is chosen.
22. **`rebind_map` is marked required with `on_reference: rebind`**, as the spec table words
    it. That over-marks in the one state where no reference is left and the delete takes
    `rebind` without a map.
23. **Typed ids stay possible in every picker.** A batch may name an entity an earlier
    operation creates, so `x-ref` is a hint and is never enforced.
24. **More reference kinds than the spec lists.** `trigger`, `claim`, `holder`,
    `outgoing_intent`, the two sequence kinds, the two link kinds, `posting_rule` and
    `asset_transfer` were added so those arguments get pickers instead of text.
25. **"Matching entries"** is read as: by kind, by class for products, and by the `where`
    and scope fields the mark carries. The id pickers of the two card kits are narrowed to
    the ids of their direction; `instrument_profile_id` offers every profile and
    `funding_rail_product` every product, because the kit accepts any and the loader judges
    it. `claim_ref` inside `settlement_claim_ref` and `fee_claim_ref` of a product being
    created stays free text: a claim is not among the kinds the spec lists for a picker.
26. **What the kit id pickers offer.** `delivers_purchase` and `delivers_refund` are read
    from every route of the draft, any channel and any instrument class, where the issuer
    kit's own search reads prepaid channels only. With no channel in the draft the pickers
    offer nothing and the field is typed.
27. **Money-fact marks are on kits only**, as spec 97 §Kits words it. The editor's own fact
    labels with no row in the spec table (`Product container opening`, `Claim opening`,
    `Product claim`) stay.
28. **`mcc`** is published as string or integer and shown as text. Chapter `40` says "four
    digits"; the loader stays the judge of the value.
29. **Which refusals return to the form.** Only `missing_argument` and `missing_money_fact`
    that name arguments. Every other refusal stays in the preview dialog.
30. **An empty list.** No row means "not given". A checkbox "send as an empty list" appears
    while a list has no row, because `[]` and a missing key differ for the loader.
31. **Emptiness is deep.** A group that is added and has nothing typed does not satisfy a
    "holds any value" condition, so `receipt_opening_amount` appears once something is typed
    in `fee`.
32. **A schema with no control** would get a notice and no input; there is no JSON fallback.
    No catalog entry has one today.
33. **Field order** is the declared order at every depth, which keeps pairs and choices
    together.
34. **Where the findings sit in the preview.** The spec places mismatches above the diff.
    Companion fixes are placed directly under them, above the operations too. The accept
    action is offered in Inspect as well as Edit, because a proposal can be confirmed in
    either.
35. **An accepted fix joins the tray**, so Cancel keeps what the author accepted. A preview
    with the fix that is refused keeps the open preview and says the fix was not added.

Details pane:

36. **Decision 26 is applied to the pane.** The sentence that allows raw JSON only for
    `fees[].filter` sits under the bullet on operation and kit forms; the pane follows it as
    well.
37. **Groups in the pane.** An authored group has no Remove, because clearing is the
    operation's `clear`. An unset group has Add and Remove. An authored list with every row
    removed cannot be read unless "send as an empty list" is ticked.
38. **The pane sends the whole value** of the argument. A structured field counts as
    unchanged when it reads back the authored value. An integer `mcc` is sent as text once
    its table is edited.

Delete:

39. **`also_deletes`** lists every entity a cascade deletes beyond the target, not only the
    vendor of a last product: it may hold a region, a product and its vendor, or a fee. It
    stays what a cascade at the operation's place would delete even when the batch makes the
    cascade unusable; the message then leaves the line out.
40. **An unreferenced last product** on a path other than `cascade` keeps the reason
    `would_leave_vendor_without_product`, with the same details shape as
    `references_remain`.
41. **`rebind` on a last product** is `would_leave_vendor_without_product` rather than
    `rebind_target_invalid`, so a caller that branches on the reason is not sent to look for
    a better map.
42. **When `rebind` is unavailable.** It is reported unavailable when any remaining
    reference has no valid target in the document. On the default world with a second
    product on an issuer, deleting the first product offers `remove_dependents` and
    `cascade` and not `rebind`, because no other product declares the claims its opening
    rows open.
43. **"True for the batch" with open questions.** A path is usable when the batch can stand
    once the other operations' own path questions are answered; those operations are left
    out of the trial. `rebind` cannot be tried without a map and keeps its own judgment,
    except on a last product whose `remove_dependents` trial stands.
44. **"The same batch adds another product"** is met for a delete when any later operation
    adds a product, even if a later delete removes it again; that later delete then answers
    for the vendor.
45. **`delete_pop` argument errors.** A `rebind_map` with no `on_reference: rebind` is
    `unknown_argument`. `rebind_not_offered` is raised before the argument check, so it is
    the answer with or without a map.
46. **Malformed rebind targets.** A target that lacks its id field is `invalid_argument`
    where the group marks it required. `delete_vendor` and `delete_profile` take targets of
    several kinds, so there it stays `rebind_target_invalid`.
47. **The dialog's pickers.** A reference is rebound through the field of the target group
    whose `x-ref.kind` equals the reference's `target_kind`. A chosen entry also fills the
    fields the mark's scopes name (the vendor of a product). Left out of the offer: what the
    reference names now, and entries of the entity being deleted. A typed id is sent under
    its id field alone.
48. **Rebind is enabled once any target is given.** References without a target are marked,
    not blocked; the service refuses a map that leaves one out.
49. **`clear_product_claim`** is not a guided delete in spec 97. Its refusal takes the same
    details shape so the dialog can show it; its `on_reference` stays `refuse |
    remove_dependents`.

Companion fixes:

50. **A fix only for a reported code.** The loader stops at the first hard error, so a
    condition masked by an earlier error gets its fix once that error is gone.
51. **One entry per code, not one per side.** "The list of catalog operations that repair
    it" and criterion 29 are read this way. An entry with no operations is not a shape, so
    when no side can be repaired there is no entry.
52. **"The right product" on each product that reads the side:** the product the side
    already names there; a single-product vendor's product; for the grown vendor, the
    product it owned before the batch. Anything else (an unbound role, a vendor that already
    had several products, a Pop, a product id two vendors own) is unknown and the side gets
    no fix.
53. **A product the batch adds to the grown vendor names itself** when it binds the same
    profile (the `clone_product` case), not the product the vendor owned before. Pointing
    the copy at the original would be valid and would strand the copy's load settlement in
    the original's claim. See the open points.
54. **Outcome over mechanism.** The spec says to add a role with `set_role_binding` and also
    that the same product pays and receives as before. Where the two collide on an
    instrument, the outcome sentence wins and the side gets no fix. A narrower rule
    (withhold only when the named product's profile has an item triggered by a settlement
    demand) was not taken, because a later such item would then run for both instruments.
55. **Sides read through the instrument.** Only `ctx.instrument.<role>` is such a side;
    `ctx.instrument`, `ctx.origin`, `ctx.upstream` and `ctx.pop` never are. "Instrument"
    means a product of an instrument class or one a Pop's `product_links` names. A role
    bound `local` on the instrument is "not known".
56. **Debtor fixes follow `kit_bank_pop`'s scope.** The condition is judged on the rails the
    loader judges; the operations cover every profile that declares `sd_load_pop_to_rail`
    with the stale token. A debtor that is neither `ctx.pop` nor `load_payer` is left alone.
57. **How long a fix is offered.** The debtor fix is offered on every preview while its
    condition stands. The party fix is offered only in the batch that grows the vendor,
    which follows "no fix is offered when the vendor already owned several products".

MCP:

58. **Missing or mistyped `confirm` and `revision`.** Both are judged by the handler: a call
    without `confirm` gets `confirmation_required`, and a call without `revision`, or with
    `"1"`, `1.0` or `true`, gets `stale_revision`, never an argument error, although the
    schema marks both required.
59. **Refusals name the batch.** "The result names the operations undone" is met by
    `undone.operations`. The refusals also carry `last_applied` and the current `revision`,
    so the model can ask the user about the right batch. `undone` carries `label` beside
    `operations`.
60. **Reason tokens.** Spec 101 says "refused" and names none. The tokens are
    `confirmation_required`, `stale_revision`, `nothing_to_undo` and `export_refused`.
61. **The export refusal** is a tool result with `isError`, compact `errors` as
    `list_diagnostics` gives them, `error_count` and `valid`.
62. **The brief and the assistant.** The brief tells its reader to use `undo_last` and
    `export_world`, and the in-app assistant reads the brief. One assistant rule says those
    two tools are not its own.

Tests:

63. **Criterion 22, "moves `customer_funds` on a purchase".** On the unchanged funding of
    the default world the Pop's row rises over the ticks, because the shipped links load.
    The tests assert that each purchase from the new channel has a posting out of the row
    for its own amount and that each tick's change equals postings in minus postings out.
    Criterion 21 asserts a strict fall on a link that never loads.
64. **Criterion 23, "each of those kits"** is read as the four kit uses of criteria 21 and
    22. Criterion 24, "either shipped world", is tested on the three configs and the test
    fixture.
65. **"A world built only from kits".** The parties come from kits with default ids; the Pop
    comes from `create_pop`, because no kit creates a Pop.
66. **Criterion 25, the net refund day** is made with a `dual_message` channel at
    `capture_rate` 0.25 and `refund_to_purchase_ratio` 1.0, with the issuer's settlement
    claim opened at 50000 so the refund transfer is covered.
67. **Criterion 28, "a linked product"** is read as a product link or a channel link. In the
    page tests the confirm and undo run on a small captured world, because session states of
    the default world are about 300 KB each; the default world is covered through REST and
    in the browser.
68. **Criterion 29, "still pays and receives".** The comparison covers
    `invoice_transaction_event`, `settlement_resolution_event` and the transfers those name.
    `fee_accrual_event` and `settlement_demand_event` differ between the runs because they
    carry the role name the fix changes. The default Pop never withdraws, so the withdraw
    side is run in a second case with a withdraw cadence. One fee test starts the world on
    2026-01-20, because the shipped fee is first invoiced on tick 31.
69. **Criterion 27 outside the browser.** The Python tests read it as: every argument of the
    five forms has a closed control, existing parties carry a reference kind, and a form
    filled from the catalog previews. The page tests fill the forms against the captured
    catalog.
70. **Spec 101 criterion 9, "the document before the last batch"** is read through
    `export_world` on valid drafts and through `get_world_summary` on an invalid one,
    because no tool returns the open YAML.

Last review round:

71. **Number notation.** A number box reads decimal notation only (`12`, `-0.5`, `.5`,
    `5e-2`). Text such as `0x10` or `1e999` is "not a number".
72. **An amount with no currency.** Where the catalog takes the money argument as an object
    alone, the page sends `{amount}`. Where the schema lists `currency` as required
    (`update_non_payment_step.fixed_amount`), the pane asks for the currency.
73. **A proposal that arrives while a dialog is open** is not shown and stays pending. No
    sentence of spec 97 covers it.
74. **A tray that changed during its preview.** The answer is shown as the preview of the
    batch that was sent. It is not the tray's: an accepted companion fix does not rewrite
    the tray, and Confirm does not empty it.
75. **`clone_vendor` is refused where it runs**, even if a later operation of the batch
    would give the copy a product. A draft vendor that already has no product is not copied
    either.
76. **A role-name clash in a kit** is an argument check, like `instrument_roles` on the
    issuer kit. No spec sentence forbids the name.
77. **A rewritten opening.** When a later operation of the batch changes only the currency
    of an opening a kit named, `given_as` is dropped too.
78. **An omitted authorization id with several candidates** takes the kit's suggestion,
    shown as a `default_applied` note. Only a purchase or refund id that moves money is
    refused with candidates. The README now says so.

### Open points for the spec agent

1. **The mismatch definition against the engine, outgoing ids.** Spec 97 says a purchase
   lowers the balance only when the issuer profile posts on the exact id that reaches the
   instrument. The engine also fires a product's rules on the outgoing id of each of its own
   synchronous legs. Case: a kit issuer declares `Card-In`, forwards it as `Book-Purchase`
   and posts on `Book-Purchase`; the channel delivers `Card-In`. The preview reports "the
   purchase does not lower the balance". The run posts 2349.12 from `customer_funds` to
   `settlement_funds` over 6 ticks, and 46.99 of refunds. Rule: count the outgoing ids of
   the instrument's own legs with the arriving ids, or keep the wording and accept the false
   report.
2. **The mismatch definition against the engine, destination ledger.** Purchase ids are
   defined as triggers of postings from `customer_funds` to `settlement_funds`; the loader
   does not require that destination. Case: the purchase posting of a kit-built world is
   moved to a new ledger `merchant_payable`. The document stays valid with no warning, the
   preview reports "posts a purchase on no intent id", and the run posts 2349.12 to
   `merchant_payable` over 6 ticks. The same definition feeds the kit candidates, so such a
   profile gives a kit no purchase id. Rule whether the destination ledger is part of the
   definition.
3. **Authorization ids when no channel uses the product yet.** Money-moving ids have a
   second source (the incoming ids the destination's profile declares); authorization ids
   have none and take the kit's suggestion. Case: a `dual_message` `kit_channel` forwards to
   an existing acquirer that no channel uses. The clearing ids are read from the acquirer's
   profile and the two authorization ids are suggested as `Purchase-Authorization` and
   `Refund-Authorization`, which that profile does not declare. The preview is valid with no
   mismatch. Once a Pop is linked the loader warns `W_SPEND_ROUTE_MISSES_INSTRUMENT`, and
   every `Spend` there is rejected `INSTRUMENT_NOT_ON_ROUTE`. Rule: give authorization ids
   the same second source, have the kit say so or refuse, or keep this.
4. **Which roles `kit_prepaid_issuer` binds.** The kit table says "the roles existing routes
   read through `ctx.instrument.<role>`"; the paragraph "Roles read from the instrument"
   speaks of routes that forward through it. The kit binds destination roles only. A fee
   payer or a demand side written as `ctx.instrument.<role>` on a product of the route is
   left to the author's `instrument_roles` and to the loader. Say which reading is meant.
5. **Companion fix, mechanism against outcome.** The `E_INVOICE_PARTY_PRODUCT_MISSING` row
   prescribes "or adds one with `set_role_binding`" and promises that the same product pays
   and receives as before. The engine settles an instrument's paid demands at every product
   the instrument names by `product_id`. Measured with the first form of the fix, on the
   default world plus a fee whose payer is `ctx.instrument.sponsor` bound to `vendor_alpha`
   on both issuers: after the fix bound `sponsor_product` on both instruments, 20 ticks gave
   `sd_load_rail_to_issuer` at `prod_prepaid_alpha` 40 invoices and 921246.54 against 20 and
   804877.01 before, and the rail was invoiced 1310033.31 against 921246.54 received from
   the Pop. The role alone, with no second product, gave the same rows. Built now: no fix
   for such a side. Rule one of: this rule; the narrower rule (withhold only when the named
   product's profile has a demand-triggered item); or a change to which products belong to a
   demand's chain, which is an engine change.
6. **Consequences of that rule.** A vendor that issuers name only by `agent_id` on a
   card-profile contract gets no fix when it grows, and the preview shows only the loader
   error. Should the preview say why no fix is offered when no side can be repaired? An
   entry with no operations is not a shape the contract allows. Such a world also has no
   manual repair without the side effect: any role on the instrument that names the other
   issuer's product joins its chain. Is that intended for worlds where one issuer pays for
   another's card?
7. **A load fee under another id.** Spec 97 names `fee_funding_rail_load` for the
   `Load-Funding` trigger, and `E_LOAD_FUNDING_UNTRIGGERED` checks only that id. In a world
   whose rail load fee has another id and triggers on `Load`, banking the Pop plus the
   debtor fix (and `kit_bank_pop` alike) gives a valid world in which that fee stops
   accruing: 40 accruals and 1095.18 in 20 ticks before, none after. The fix text does not
   say so. Rule: add the trigger to every fee of the rail that triggers on `Load`, or have
   the preview say the fee is left behind.
8. **The party fix is offered only in the batch that grows the vendor.** If the author
   confirms that batch without the fix, every later preview reports
   `E_INVOICE_PARTY_PRODUCT_MISSING` with no fix; only undo brings the offer back. Confirm
   that this is intended.
9. **The clone case.** On a product the batch adds to the grown vendor and that binds the
   same profile, a side names that new product, not "the product the vendor owned before the
   batch". Read through the instrument the same holds: on a cloned instrument
   `ctx.instrument.<role>` stands for the clone. The spec sentence needs a ruling.
10. **A last-product refusal does not list references to the vendor.** For a last product
    whose vendor is also named by an `agent_id` role on another product, the refusal lists
    the references to the product and says cascade also deletes the vendor. The reference to
    the vendor appears only in the cascade preview's `removed`. Should the refusal list it,
    so the dialog shows it before the author chooses?
11. **Money facts and the float.** The "Refund settlement" row of spec 97 §Money facts reads
    "from which the issuer's refund transfer credits the balance" and does not say that the
    transfer draws the claim before the scheme's net refund arrives. The "Issuer settlement
    claim" row could say it too. The measured run is under **Limits that remain**.
12. **Does decision 26 bind the details pane?** The sentence on raw JSON sits under the
    bullet on operation and kit forms, while the pane is called a form two bullets above.
    The pane now follows the rule. The spec could say so, and say whether an authored object
    may be removed from the pane.
13. **`notes[]` as the place where a kit says where it read an id.** Spec 97 says twice that
    "the preview says where it was read" and names no field. If `notes[]` entries of kind
    `read_from_document` (`message`, `source`) are the contract, name them in §Session API
    or §Fitting kits, so tests and hosts can rely on them.
14. **Required marks that depend on the form of a value or on the draft.**
    `destination_selector` is required when `destination_role` is not a context reference,
    and `rebind_map` only while references remain. The first is published as a choice, the
    second as a mark that over-marks. Say whether such a requirement must be a mark, or
    whether the description is enough, as it is for the first `set_money`, `set_fx` and
    `set_currency_catalog`.
15. **What "matching entries" means for a picker.** By kind (today `instrument_profile_id`
    offers every profile, `funding_rail_product` every product, a `custodian_role` picker
    every bound role), or the entries the operation can take? On the default world 6 of the
    7 profiles offered for `instrument_profile_id` are refused, and 7 of the 8 products
    offered as the funding rail leave `E_POP_SETTLEMENT_INVALID`.
16. **Integer-valued floats.** The catalog publishes `"type": "integer"` (and string or
    integer for `mcc`). The argument check refuses `5.0`, which JSON Schema counts as an
    integer: `set_scenario` with `seed: 5.0` is answered 422 "expected integer, got float",
    and so is `mcc: 5411.0`. Rule: the service accepts it and hands the handler the integer,
    or the contract says an integer argument is a JSON integer literal.
17. **The same demand id in two profiles.** A demand id is checked as unused inside its
    profile only. `kit_four_party_card_path` with `scheme.names.purchase_demand_id` equal to
    a demand id of another profile of the default world previews valid, while a trigger
    names a demand by id alone in any profile. The loader accepts it. Whether two profiles
    may declare the same demand id is a question for chapters `40` and `50`.
18. **The static route walk is exponential in fan-out.** A valid document with 12 layers of
    two products (4096 paths per message) takes 2.7 s per validation and 5.7 s per preview
    (4.75 s before this pass); the walk runs twice per preview. The editor's route reading
    adds about a tenth. No bound is specified.
19. **Candidates of a kit queued in the batch tray.** Spec 97 says the form offers a kit's
    candidates. It does not say what the page does when the kit is one operation of a batch
    previewed from the tray, nor that a queued operation can be edited. Built: the refusal
    reopens that operation's form with the candidates, and each tray item has an edit
    action. A sentence would settle it.
20. **Keyboard operation.** Spec 97 has no criterion for keyboard use of the forms and
    dialogs. Built: focus on open, Tab kept inside the dialog, focus returned on close, a
    focused field never under the footer. Say so if it should be a criterion.
21. **The catalog vocabulary is in no chapter.** The `x-` marks, the reference kinds and the
    entry fields are published by the service and read by the page and by hosts, and they
    are specified only in source and tests. Points the page had to settle alone: whether a
    vendor that a product pick filled in narrows the next opening of the list (built: no);
    when a typed map row becomes a fixed row (built: when the key input is left); whether a
    bare `true` may stand as a whole `x-when` (built: yes); whether a boolean matches a
    number in a condition list (the Python reference reading says yes, the page says no; no
    catalog entry depends on it).
22. **Two new optional keys.** `also_written_by` on a money fact and
    `details.target_when_run` on a delete refusal are not described in spec 97. Name them if
    they are contract.
23. **Reason tokens of the two new tools.** Spec 101 names no reason for a refused
    `undo_last` or `export_world`. If `confirmation_required`, `stale_revision`,
    `nothing_to_undo` and `export_refused` are contract, name them.
24. **A proposal that arrives while the author is busy.** Spec 97 has no sentence on a
    proposal from the assistant or an MCP host that arrives while a preview or a form is
    open, on which dialog a key belongs to, or on changing the tray while its preview runs.
    Built: the proposal waits, the top dialog takes the keys, the tray is locked during its
    preview.
25. **Role names inside a kit.** Fixed: a destination or path role equal to the kit's own
    role. Not fixed, same family: `names.self_agent_role` equal to `names.self_product_role`
    is accepted and writes one role, so the vendor binding is lost; `kit_prepaid_issuer`
    given `names.self_product_role: funding_rail_product` or `names.self_agent_role:
    correspondent_product` is accepted, and the kit's fixed role replaces the own role. A
    sentence on which names a kit may share would settle all three.
26. **A kept-off side when the fix repairs nothing.** Spec 97 §Companion fixes could say
    that a side the chain rule keeps off is named only when the fix repairs another side.
    Today the README and the module say it.
27. **A fee beneficiary product owned by another vendor.** A fee whose beneficiary names the
    grown vendor by `agent_id` alone while `beneficiary_product_role` names another vendor's
    product gets no fix, and `E_CREDITOR_RECEIPT_MISSING` remains after the offered fix.
    That world is `E_INVOICE_PARTY_PRODUCT_INVALID` under ADR-0008 decision 101, which the
    loader on this branch does not raise yet.

### Limits that remain

1. **The refund float on the issuer's settlement claim.** The issuer's refund transfer draws
   the settlement claim in the tick; the scheme's net refund payment arrives in the
   settlement pass. Kit-only four-party world, `dual_message`, `capture_rate` 0.25,
   `refund_to_purchase_ratio` 1.0, scheme opening 100000, 10 ticks, claim opening 0: the
   refund transfers of tick 2 (1554.40) and tick 5 (2105.23) fail with `INSUFFICIENT_FUNDS`,
   are not retried and raise no operator message; the balance container ends at 45651.24
   against 49310.87 on the `customer_funds` ledger. With an opening of 2177.74, the largest
   daily net refund of the run, none fails. The kit says this in its texts and does not
   check it.
2. **A dead authorization route previews clean.** In the case of open point 3 the preview is
   valid with no mismatch and no warning until a Pop is linked; every `Spend` at that
   channel is then rejected.
3. **Two false mismatch reports.** In the cases of open points 1 and 2 the preview reports a
   mismatch although the run moves the balance. The report follows the spec's definition.
4. **`undo_last` retried by a host.** A refusal hands back the current revision and the last
   applied batch, so a model that reads them and calls again with `confirm: true`, without
   asking the user, is not stopped by the server. The tool description and the prompts say
   to ask again.
5. **Pickers not narrowed beyond kind.** `instrument_profile_id`, `funding_rail_product` and
   every `custodian_role` picker offer entries the kit refuses or the loader rejects. The
   `intent_id` picker of a `delete_profile` or `delete_intent` rebind offers declared
   intents only, though the description says "declares or forwards". A demand picker in the
   delete dialog can offer the demand that holds the reference; the service refuses it.
6. **Enter in a picker with no highlighted entry** submits the form with the text as typed.
   With an entry highlighted, Enter takes the entry and submits nothing. The picker takes
   free text on purpose, so this was left; the refusal dialog's "Edit arguments" reopens the
   form as typed.
7. **An integer-valued float is refused** (`5.0` for an integer argument, `5411.0` for
   `mcc`). A browser never sends one; a client that writes whole numbers as floats meets it.
8. **Arguments outside their condition are not refused.** A `rebind_map` sent with another
   `on_reference` is accepted and ignored. So is the `currency` of a path sink with no fee.
   Capture fields on a `single_message` `create_product` are left to the loader.
9. **A delete refusal raised at the end of a batch, after a rename.** `details.references`
   stay as the delete listed them when it ran, so their paths and descriptions name the ids
   of that moment. The reason of a path that fails at another operation keeps that
   operation's own words.
10. **Two deletes with one question each.** For `[delete the last product with no path,
    create a product, delete the new product with remove_dependents]` the first refusal
    offers `remove_dependents` on the first delete; the next preview is then refused at the
    third operation with `cascade` offered.
11. **`also_written_by` is not shown.** The preview dialog lists a money fact without the
    other writers of its row. The amount it shows is the one the batch leaves.
12. **Facts that are not opening rows still repeat.** "Pop cash" is named once per operation
    that wrote own funds (twice on a kit world: `create_pop` and `bind_pop_custodian`), and
    "Backing cash top-up" once per kit that raised cash.
13. **Companion fixes.** No entry and no explanation when no side can be repaired. The party
    fix is gone once the growing batch is confirmed without it. A rail load fee under an id
    other than `fee_funding_rail_load` stops accruing after the debtor fix, and the text
    does not say so (open point 7).
14. **Very deep and very wide routes.** On a 1200-hop chain the loader reports
    `E_CONFIG_INVALID` from its own recursion limit, the kits answer `409
    document_too_deep`, and the mismatch reader fails inside and the session reports an
    empty list (logged). A wide fan costs what open point 18 gives.
15. **`helpers.on_reference`** of the catalog still lists the four generic paths. The page
    no longer reads it for the dialog; a host that reads it must not conclude that
    `delete_pop` rebinds. Each operation's own enum is right.
16. **Small form points.** Enter pressed while a typed key reads exactly a fixed key's name
    sends the row as the fixed key's value. "Preview again" on a stale preview keeps the
    batch with the fix and loses the "added by a fix" marks. A cascade on a last product
    that routes read (the scheme) previews with loader errors such as
    `E_PIPELINE_CONTEXT_REF_UNRESOLVED`; a draft may be invalid.
17. **The page tests run on captured answers.** The five node fixtures must come from one
    capture, and the capture needs a running service with an empty, disposable drafts
    directory on the same machine. The three Python capture scripts are outside `--check`.
    The assistant path with a route warning or a companion fix was run against a scripted
    stand-in endpoint only.
18. **A test-order dependence that predates this pass.** `tests/test_wb_inspect.py` followed
    by `tests/test_wb_core_robustness.py` in one process fails
    `test_export_does_not_clear_the_dirty_flag` (4 autosaves instead of 1), because the
    first file leaves dirty sessions in the store. It fails the same way on `6b31f59` and
    does not occur in the alphabetical order of a whole run. It still fails that way on the
    final tree (1 failed, 153 passed for the two files run together).
19. **Lint notes left.** `ruff --select F,E9`: `delete_ops.py` has three F402 (a loop
    variable `ref` shadows the import; older than this pass). Two constants are unused:
    `routes.DIRECTIONS` and `mcp/content.URI_SCHEME`.
20. **Codes named and not yet raised.** Three validation codes that catalog entries name
    (`E_FEE_PAYER_MISSING`, `E_INVOICE_PARTY_PRODUCT_INVALID`,
    `E_CUSTOMER_FUNDS_LEDGER_INVALID`) are specified and not yet raised by `engine/config`.
    They were already named at `a5c41a1`.
21. **`list_operations` answers are large.** On the default world the index is about 55 KB
    and the answer for one named operation about 46 KB, most of it `helpers.references`. In
    the manual check Claude Code saved the index to a file and read it from there instead of
    showing it inline.
22. **An integer `mcc` becomes text.** Editing any part of a coding table in the pane sends
    every `mcc` of the table as text, so an unquoted `mcc: 5411` shows in the diff as
    `5411` to `"5411"`. The loader reads both the same, and no shipped config authors an
    unquoted `mcc`.
23. **Small page points left by the last round.** "Add to batch" and "Update in batch" in
    an operation form stay enabled while a preview runs. After the tray's preview dialog
    closes, focus lands on the page body, because the button that opened it was disabled.
    The Rebind button stays enabled while some references have no target; the service then
    refuses with a reason that is true for the draft. Under "bound role" the destination
    picker of `kit_channel` still lists context references; choosing one with a selector is
    refused by the kit in plain words.
24. **A refusal in a batch that fails anyway.** A `rebind` with an invalid map on a last
    product, in a batch whose later operation also fails, is answered with the last-product
    reason, not the map's. A refusal can list `rebind` as usable while the batch fails with
    it at a later operation, because `rebind` cannot be tried without a map.

---

## World Builder editor and assistant, ADR-0012 (handoff 98)

**Handoff:** `docs/spec/98-world-builder-editor-handoff.md`; spec `97-world-builder-editor.md`
(binding level `v0.5_editor`, criteria 1–20); spec `101-world-builder-mcp.md` (criteria 1–8);
spec `102-world-builder-learning-path.md` (the brief); ADR-0012 decisions 20–23.
**Delivered:** 2026-12-30 on branch `world-builder`. Not merged to `main`. No pull request.
Files: `engine/world_builder/` (editor, MCP server, assistant, rebuilt UI bundle),
`world-builder-frontend/`, `tests/`, `tools/wb_mcp_node_host_check.mjs`, `.gitignore`,
`CLAUDE.md`, this file. `engine/config`, `engine/simulation`, `engine/agents`,
`engine/pipeline`, `engine/api`, `configs/`, `client/`, `frontend/`, `tests/fixtures/` and
`docs/spec/` are unchanged against the branch base.

This delivery adds no money movement and changes no simulation rule, shipped config,
validation code, play UI, TUI or YAML contract. The editor writes config the current loader
already accepts. Validity is always the loader's answer (`validate_yaml_string`); the editor
has no second validator.

### What changed

- **Session** (`engine/world_builder/editor/session.py`, `api.py`). A session holds one
  draft document, its undo and redo stacks and its pending previews. It opens from YAML
  text, a template (`blank_v3`, the default world, the test fixture), a saved draft, or
  empty. `POST /session/{id}/preview` runs a batch of named operations on a copy and answers
  the YAML diff, the graph diff, the diagnostics of the result and the money facts.
  `apply` confirms one preview. A preview built on an older revision is refused
  (`409 stale_preview`). A batch is atomic: one refused operation refuses the batch and the
  draft is unchanged. Undo and redo restore text and graph.
- **Drafts and the export gate** (ADR-0012 decision 20). A draft may be invalid. Save
  writes `<draft_id>.draft.json` under `~/.payments-mogul/world-builder/drafts/`
  (`PAYMENTS_MOGUL_WB_DRAFTS_DIR` names another directory); reopen restores the text, the
  history and the same hard errors. Export is refused (`409 export_refused`, with the
  errors) while the loader does not accept the document. Closing a dirty session answers
  `409 unsaved_changes` with the choices save, discard, cancel.
- **Named operations** (`editor/registry.py`, `editor/operations/`). 116 catalog entries:
  107 primitives and 9 kits. Each has a JSON Schema for its arguments, its required
  companions and the validation codes it can leave. Groups: document 7, calendars and
  regions 8, vendors and products 20, Pops 16, pipeline 41, pricing 7, rename 8, kits 9.
  A refusal carries a stable reason (`not_found`, `id_in_use`, `nothing_to_change`,
  `invalid_argument`, `unknown_argument`, `missing_argument`, `missing_required_field`,
  `missing_companion`, `missing_money_fact`, `not_allowed`, `reserved_id`,
  `references_remain`, `rebind_target_invalid`, `would_leave_vendor_without_product`).
- **Rename rewrite** (`rename_ops.py`, `references.py`). Renaming a vendor, product, Pop,
  profile, fee, settlement demand, region or calendar rewrites every reference: Pop links,
  role bindings, claims, custodian opening `holder_id` rows, triggers.
- **Guided delete** (ADR-0012 decision 22; `delete_ops.py`). `on_reference` defaults to
  `refuse` and the refusal lists every remaining reference. `rebind` points them at another
  valid target, `remove_dependents` removes the rows that name the target, `cascade` also
  removes entities that cannot stand without it. Each path is one previewed batch that
  lists what it removes and rewrites. Nothing is deleted silently.
- **Kits** (`kits.py`, `kit_profiles.py`): `kit_custodian_bank`, `kit_funding_rail`,
  `kit_prepaid_issuer`, `kit_path_sink`, `kit_channel`, `kit_four_party_card_path`,
  `kit_bank_pop`, `kit_attach_instrument`, `kit_attach_channel`. A kit expands to
  primitives through the same batch context, so its preview shows the primitives, and it
  names no id of its own: every id is an argument or a suggested name the preview lists.
- **Money facts.** For every amount an operation or kit writes, the preview names the
  profile and field, the holder, the opening amount, the payment source and the runtime
  resolution, in the terms of spec 97 §Money facts (`ctx.money_fact`). A kit that needs
  backing cash another party must hold is refused with `missing_money_fact` unless the cash
  is there or the author asks the kit to raise it (`top_up_backing_cash`).
- **Structured inspect and edit** (ADR-0012 decision 21; `editor/inspect.py`, the page).
  Selecting a vendor, product, Pop, profile, fee, demand, ledger, container or an edge
  shows labeled fields in sections. Raw `attrs` JSON is collapsed under the fields. In Edit
  mode a field is an input bound to the operation that writes it. The kit catalogue is
  visible in both modes; applying a kit exists only in Edit. A diagnostic selects its node
  and focuses its field when the location is known (`editor/diagnostic_targets.py`).
- **The page** (`world-builder-frontend/`, bundle in `engine/world_builder/ui/`). Toolbar:
  new world, templates, open text as draft, save draft, reopen draft, export, close, undo,
  redo, Inspect / Edit. Preview dialog with diff, diagnostics and money facts. A batch tray
  collects several operations into one preview. Guided delete dialog. Assistant panel. The
  `v0_viewer` flow (paste, validate, visualize, export text) works as before with no
  session open.
- **MCP stdio server** (ADR-0012 decision 23; `engine/world_builder/mcp/`, no new
  dependency). `python -m engine.world_builder.mcp [--with-ui [--port N]]`. Tools:
  `open_session`, `get_world_summary`, `get_entity`, `list_diagnostics`, `list_operations`,
  `explain_diagnostic`, `preview_operations`, `apply_preview`, `save_draft`, `list_drafts`.
  Resources: `payments-mogul://brief` (the text of spec 102), `payments-mogul://operations`,
  `payments-mogul://session/{session_id}/summary`. Prompts: `design_world`, `add_party`,
  `fee_from_document`. `apply_preview` is refused unless `confirm` is exactly `true` or the
  call carries the confirmation token the page issued for that preview. Stdout carries only
  MCP messages; logs go to stderr. A host learns the product from the resources and prompts
  and does not need the repository.
- **In-app assistant** (`assistant.py`, `assistant_adapter.py`). An OpenAI-compatible
  chat-completions adapter over `httpx`, with a base URL, a model name and a key the user
  types. The key is held in process memory only. It is not written to the world file, an
  export, a draft, a log, the transcript, `localStorage` or the URL. Disconnect, closing
  the session and closing the process drop it. The model gets three tools (`get_entity`,
  `describe_operations`, `preview_operations`) and no apply tool: a proposal arrives as a
  pending preview that the author confirms in the page. The YAML text is never sent; the
  model sees the summary, the catalog and the diagnostics.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | `git diff --stat <branch base> -- engine/config engine/simulation engine/agents engine/pipeline engine/api configs client frontend tests/fixtures` is empty. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | The editor writes YAML. It emits no intent and runs no tick. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No shipped config changed. Operations write the fields of chapter `40` where that chapter puts them; a kit authors Pop behavior only under the Pop. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Engine suites as on the branch base (920 passed, 1 skipped outside the World Builder tests). `tests/test_wb_kits.py::test_the_kit_built_world_runs_for_40_ticks_and_money_moves` runs a kit-built world in the unchanged engine. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event, snapshot field or simulation API response added or changed. |

### Results at delivery

Recorded on 2026-12-30, Python 3.13.18, Node 22.24, in the cloud container.

| Check | Command | Result |
|---|---|---|
| Python suite, `tests/test_tui.py` left out | `python -m pytest tests -q -p no:cacheprovider --ignore=tests/test_tui.py` | **2572 passed, 2 skipped** (321 s) |
| of which the simulation side | the same with `--ignore-glob='tests/test_wb_*' --ignore-glob='tests/test_world_builder*'` | 920 passed, 1 skipped |
| of which the World Builder | `tests/test_wb_*.py tests/test_world_builder*.py` | 1652 passed, 1 skipped |
| MCP tests with both SDK hosts | `WB_MCP_NODE_SDK_DIR=<dir> python -m pytest tests/test_world_builder_mcp.py -q` | 60 passed, 0 skipped |
| Page type check | `npx tsc --noEmit -p .` in `world-builder-frontend/` | clean |
| Page tests | `npm test` in `world-builder-frontend/` | **26 files, 434 tests passed** |
| Page build | `npm run build` in `world-builder-frontend/` | built; the bundle in `engine/world_builder/ui/` is the one committed |
| Simulation paths unchanged | `git diff --stat d0af24d -- engine/config engine/simulation engine/agents engine/pipeline engine/api configs client frontend tests/fixtures docs/spec` | empty |

- **The two skips.** `tests/test_web_client_serving.py` skips one test because
  `frontend/dist` is not built here (the play UI is not part of this delivery).
  `test_official_typescript_sdk_client_drives_the_server` skips unless
  `WB_MCP_NODE_SDK_DIR` names a directory with `@modelcontextprotocol/sdk`; it passed in
  the run of the fourth row (SDK 1.32.3 in a scratch directory).
- **`tests/test_tui.py`** is left out of the regression run. Run alone on this tree it gave
  7 failed, 106 passed: the four `test_selectable_log_*` tests,
  `test_h90_world_summary_and_controls_sub_tabs` and the two parameters of
  `test_h84_older_and_live_are_keyboard_reachable_and_the_run_strip_is_unchanged`. These
  fail in this container on a clean `main` too (no server is listening and the client's
  reconnect notice lands in the log). This delivery changes nothing under `client/`.
- **Browser pass** (Chromium, the built page served by the service at `GET /`). Viewer
  with no session: the default world validates as VALID, Analyze draws 24 nodes with no
  node on another and none outside the pane, Normalize shows the text, the Pipeline view
  draws 7 profile nodes. Editor: the default template opens as a session, Export answers,
  Edit mode shows the operations, kits and assistant panels, Save draft writes a draft,
  Close returns to the viewer. No console error, no failed request.
- **One engine test caught this delivery.**
  `tests/test_money_storage.py::test_default_world_runs_with_the_bank_renamed_and_no_engine_code_names_it`
  forbids five container names of the shipped world as substrings of any source under
  `engine/`. A kit argument was named `deposit_container_ref`. It is now
  `deposits_container_ref`; the test is unchanged and passes.

### Criteria and the tests that show them

`E` = `tests/test_world_builder_editor.py`, `M` = `tests/test_world_builder_mcp.py`,
`AS` = `tests/test_world_builder_assistant.py`, `FE/` = `world-builder-frontend/src/__tests__/`.

Spec 97, criteria 1–20:

| # | Criterion | Tests | Note |
|---|---|---|---|
| 1 | Blank skeleton opens; `create_vendor` and `create_pop` preview | `E::test_c01_*` (5 functions); `tests/test_wb_pop_ops.py::test_create_pop_on_blank_skeleton` | A `GenericProduct` vendor on the blank template is the batch `create_profile` + `create_vendor` (reading 6). |
| 2 | Every catalog operation previews on the default world or is refused by name | `E::test_c02_*` (116 cases each for preview and for missing arguments); the per-family default-world tests in `tests/test_wb_*.py` | The table asserts the exact outcome of each entry and that the session is unchanged after the whole table. |
| 3 | The five named kits build a document the loader accepts | `E::test_c03_*`; `tests/test_wb_kits.py::test_criterion_3_*`, `::test_the_kit_built_world_runs_for_40_ticks_and_money_moves` | |
| 4 | A batch without the Pop claim opening row gives `E_POP_CLAIM_OPENING_INVALID` or the kit's refusal; session unchanged | `E::test_c04_*`; `tests/test_wb_kits.py::test_criterion_4_*`; `tests/test_wb_pop_ops.py::test_session_preview_that_omits_the_claim_row_leaves_the_session_unchanged` | All three answers occur: `missing_companion`, `missing_money_fact`, and a preview that carries the loader code. |
| 5 | Confirm updates the graph; undo restores graph and YAML | `E::test_c05_*`; `FE/App.editor.test.tsx` "preview, confirm, undo, redo (criterion 5)" | |
| 6 | `rename_product` on an instrument rewrites links, bindings and `holder_id` rows | `E::test_c06_*`; `tests/test_wb_rename_delete.py::test_rename_product_on_an_instrument_rewrites_links_bindings_and_holder_rows` | |
| 7 | `delete_product` refused with the link listed; `remove_dependents` lists it, confirm applies, undo restores | `E::test_c07_*`; `tests/test_wb_rename_delete.py::test_delete_product_is_refused_while_a_pop_link_names_it`, `::test_delete_product_with_remove_dependents_lists_the_link_it_removes`; `FE/App.delete.test.tsx`, `FE/DeleteDialog.test.tsx` | The test first gives the vendor a second product (open point 1). |
| 8 | Export refused while a hard error remains, succeeds after, and the export loads | `E::test_c08_*`, `E::test_c14_the_export_of_an_edited_valid_world_loads`; `FE/App.editor.test.tsx` "draft banner and export gate (criteria 8, 9)" | |
| 9 | The UI never reports a world valid when `POST /validate` does not | `E::test_c09_*` (every session answer compared with `POST /validate`); `FE/App.editor.test.tsx` "never shows VALID when the session's validation is not valid, whatever else says so"; `FE/App.reviewFixes.test.tsx` | The page tests use a mocked service. The built page was checked against a live service in the browser pass below. |
| 10 | MCP tools read, preview, and apply only after confirmation | `E::test_c10_*`; `M::test_stdio_host_reads_previews_and_applies_only_after_confirm`, `M::test_confirm_token_of_the_editor_ui_is_accepted_in_place_of_confirm` | |
| 11 | The assistant proposes `set_fee_price` as a preview; the key is not in the export or the log | `E::test_c11_*`; `AS::test_criterion_11_assistant_proposes_set_fee_price_as_a_preview`, `AS::test_key_is_in_no_response_export_draft_repr_or_log`, `AS::test_key_is_not_logged_on_the_real_http_path`; `FE/AssistantPanel.test.tsx` | The model endpoint is a local stand-in. No real provider was called. |
| 12 | Disconnect drops the key from the process | `E::test_c12_*`; `AS::test_criterion_12_disconnect_drops_the_key`, `AS::test_closing_the_session_drops_the_key`, `AS::test_key_survives_disconnect_in_httpx_objects_no_live_object_holds_the_key` | The tests show that no live object holds the key. Python cannot wipe freed memory. |
| 13 | `v0_viewer` load, validate, visualize, export still work | `E::test_c13_*`; `tests/test_world_builder.py` (unchanged, 111 tests); `FE/App.integration.test.tsx` | |
| 14 | No simulation outcome changes; the editor writes config the loader accepts | `E::test_c14_*`; the unchanged engine suites | `E::test_c14_nothing_the_simulation_runs_on_is_changed` is a `git diff` of the simulation paths. The engine suites were run and are recorded above. |
| 15 | An invalid draft is saved and reopened with the same errors; export still refused | `E::test_c15_*`; `M::test_save_and_reopen_an_invalid_draft_through_the_tools`; `FE/App.editor.test.tsx` "save and reopen a draft (criterion 15)" | |
| 16 | Closing a dirty session asks to save, discard or cancel | `E::test_c16_*`; `FE/App.editor.test.tsx` "closing a dirty session (criterion 16)" | A process that stops cannot ask. It writes an autosave draft (reading 2). |
| 17 | Inspect shows labeled fields; raw `attrs` is not the main content | `E::test_c17_*`; `tests/test_wb_inspect.py::test_criterion_17_selection_shows_labeled_fields_and_raw_only_under_raw`, `::test_every_analysis_node_answers_with_labeled_fields`; `FE/EntityPanel.test.tsx`, `FE/App.entity.test.tsx`, `FE/DetailsPane.test.tsx` | |
| 18 | Inspect shows the kit catalogue; applying a kit is an Edit action | `E::test_c18_*`; `FE/KitMenu.test.tsx`, `FE/App.entity.test.tsx` | |
| 19 | `rebind` to a missing target fails preview; session unchanged | `E::test_c19_*`; `tests/test_wb_rename_delete.py::test_delete_with_rebind_to_a_missing_target_fails_and_changes_nothing`; `FE/App.delete.test.tsx` | |
| 20 | `resources/list` includes `payments-mogul://brief`, the text of `102` | `E::test_c20_*`; `M::test_resources_serve_the_brief_the_catalog_and_the_summary` | |

Spec 101, criteria 1–8:

| # | Criterion | Tests | Note |
|---|---|---|---|
| 1 | `initialize`, `tools/list`, `tools/call` over stdio | `M::test_stdio_host_reads_previews_and_applies_only_after_confirm`, `M::test_initialize_negotiates_the_protocol_version`, `M::test_dispatcher_follows_json_rpc` | The first test starts the server as a subprocess and speaks raw JSON-RPC. |
| 2 | `tools/list` returns every included tool with a JSON Schema | same stdio test; `M::test_tool_schemas_carry_no_host_specific_field` | The ten editor tools. The fee-document tools belong to handoff `100`. |
| 3 | Preview leaves the session unchanged; apply without confirm is refused | same stdio test; `M::test_preview_is_compact_and_leaves_the_session_unchanged`; `E::test_c10_*` | |
| 4 | The same config works in two hosts, no host-specific tool names | `M::test_official_python_sdk_client_drives_the_server`, `M::test_official_typescript_sdk_client_drives_the_server` (`tools/wb_mcp_node_host_check.mjs`) | Both hosts are official SDK clients. The Python SDK (`mcp` 2.3.0) is installed in this container, so that test ran in the full suite. The TypeScript test ran once with SDK 1.32.3 (see **Results**). Neither SDK is a project dependency; each test skips where its SDK is absent. |
| 5 | Stdout holds only MCP messages | same stdio test (strict parse of every line); `M::test_stdout_stays_json_rpc_after_errors`, `M::test_a_stray_print_cannot_reach_the_protocol_stream`, `M::test_mcp_stdout_nan_infinity_not_json`, `M::test_mcp_lone_surrogate_silent_exit` | |
| 6 | Starts and serves tools with no other MCP server present | same stdio test; `M::test_stdio_server_binds_no_port` | Every stdio test starts the server alone. |
| 7 | `resources/list` returns the brief; reading it returns the brief | same stdio test; `M::test_resources_serve_the_brief_the_catalog_and_the_summary` | |
| 8 | `prompts/list` returns the three prompts | same stdio test; `M::test_prompts_follow_the_assistant_rules_and_carry_no_rate_or_world_id` | |

### Review of this delivery

The delivery was reviewed adversarially before this entry was written: seven reviewers,
each finding checked by a second agent that tried to refute it. Of 40 findings 24 were
confirmed, 11 confirmed in part and 5 refuted. The confirmed ones were fixed in three
rounds; after each round a read-only agent replayed every reproduction against the working
tree. The third re-check found one regression (a node returning from a collapsed profile
could land under a dragged node); it was fixed and replayed in the browser. What the
re-checks still showed and was not fixed is under **Limits that remain**.

### Readings where the specs leave room

1. **Routes beyond the Session API table.** Spec 97 lists ten routes. The service adds
   `GET /session/current`, `GET /session/{id}/preview/{preview_id}`,
   `POST /session/{id}/confirm-token`, `POST /session/{id}/close`, `GET /operations`,
   `GET /templates`, `GET /session/{id}/summary`, `GET /session/{id}/entity`,
   `GET /session/{id}/inspect`, `GET /session/{id}/diagnostic/{code}`, and four assistant
   routes under `/session/{id}/assistant`.
2. **Closing the process.** Spec 97 §Document model says closing the process with unsaved
   changes asks. A process that stops cannot ask, so it writes every dirty session as an
   autosave draft, which is the reading of ADR-0012 decision 20 ("does not discard an
   unsaved draft without asking"). The page also registers the browser's leave prompt while
   the session is dirty.
3. **Export does not mark the session clean.** Only a save clears `dirty`.
4. **Draft directory.** The default is the example path of spec 97; the environment
   variable `PAYMENTS_MOGUL_WB_DRAFTS_DIR` overrides it. `.gitignore` gained
   `.payments-mogul/`, `**/world-builder/drafts/` and `*.draft.json`.
5. **The blank template** is a skeleton with authored defaults (seed, start date, tick
   timing, `USD`, an empty pipeline, an empty world). An empty session is the document `{}`.
6. **`create_vendor` on the blank template.** "When the world has a pipeline" is read as
   "the document has a `pipeline` section". A `GenericProduct` there needs a profile, so the
   batch carries `create_profile` too, or it is refused with `missing_required_field`.
7. **One added operation, `clear_product_claim`.** Spec 97 lists `set_product_claim` and no
   way to remove a `claims[]` entry.
8. **Removing an optional field.** A null argument means "not given", also inside a
   nested argument object. Removal is explicit:
   `clear` on the `update_*` and several `set_*` operations, `remove` on `set_money`,
   `set_fx`, `set_currency_catalog` and `set_non_payment_sequence`, `unbind` on
   `bind_pipeline_profile`.
9. **Fields that must stay are not arguments**: `scenario.id`, `agent_method_order`,
   `agent_iteration_policy`, a demand's `invoice_category`, a product's `product_class`.
10. **The editor refuses a few things the loader accepts**, because the row would not be
    addressable or the id would have two readings: a duplicate destination, payment policy,
    ledger map or product link; a fee or demand id equal to an intent id (and the reverse);
    an empty id; an unknown key inside a nested argument object.
11. **Need shares and channel shares** that do not sum as chapter `40` requires at the end
    of a batch are refusals (`invalid_argument`, with the loader code in the details), not
    previews with a loader error.
12. **Money form.** "The form the document already uses" is decided per field: the value
    being replaced, then the same field elsewhere, then `money.enforce_money_object`, then
    what the caller gave.
13. **Rename and delete.** A fee id is rewritten in its own profile; a demand id also in
    other profiles while no other profile declares a demand of that id. `rebind_map` is
    `{"*": target}` or `{reference path: target}`. The last product of a vendor cannot be
    deleted on any path unless the batch adds another or deletes the vendor. Inside one
    batch, a deferred check and a money fact follow a rename made later in the batch.
14. **Kits.** Each kit takes an optional `names` object for its internal ledgers,
    containers, claims and intents; every default is listed in the preview. Kits author
    what the table of spec 97 lists and no more: a kit-built world has no `Onboard` intent,
    no cardholder fee and no settlement demand for purchases. It loads and runs.
15. **Diagnostics carry a target.** `node_id`, `graph_view` and `field_path` are added to a
    diagnostic when its row can be found without guessing. The loader's `path` is unchanged.
16. **Values JSON cannot carry** (`.nan`, `.inf`, binary, very large integers) are shown as
    text in answers; the YAML text stays true. An operation argument that holds one is
    refused.
17. **`/health`** gained `"editor": "v0.5_editor"`. `binding_level` stays `v0_viewer`.
18. **MCP, "same process".** A host starts the MCP server as its own process. With
    `--with-ui` that process also serves the page on `127.0.0.1`, and `open_session` with
    no source attaches to the draft the page has open. Without the flag the process has
    its own sessions.
19. **MCP details.** Protocol revisions `2024-11-05`, `2025-03-26`, `2025-06-18`,
    `2025-11-25`. `list_operations` returns an index by default and the schemas on request
    (`group`, `names`, `detail: "full"`), because the full catalog is large; the resource
    `payments-mogul://operations` is always the full catalog. A bad tool argument is a tool
    result with `isError`, so a model can correct itself. No undo and no export over MCP.
20. **No fee-document tools.** Handoff `100` owns them. The prompt `fee_from_document`
    exists, as spec 101 criterion 8 requires, and says its tools may be absent.
21. **Assistant.** No apply tool. `base_url` must be plain `http(s)://host[:port][/path]`.
    Limits: 6 model rounds per message, 8 tool calls per round, 60 s per request. A key
    shorter than 8 characters is treated as a placeholder for an endpoint that needs none
    and is not masked in replies (`key_scrubbed: false`); a longer key that an endpoint
    reflects is replaced by `[redacted]`.
22. **The page.** The YAML pane is read-only while a session is open. A batch tray
    collects operations into one preview; a refusal that names a companion offers to add
    it. The page adopts the current session on reload.

23. **Valid and not exportable.** A draft the loader accepts and the normalizer cannot
    write (an integer too long to be written as digits) is `valid: true` and
    `exportable: false`. `export_blockers` names the value with `EXPORT_VALUE_UNWRITABLE`.
    That is an editor reason, not a validation code; no validation code was added.
24. **The page is served at `GET /`**, with its assets under `/ui/`, as the viewer was.

### Open points for the spec agent

1. **Criterion 7 on the shipped worlds.** Every vendor there owns one product, so
   `delete_product` with `remove_dependents` is refused by the last-product rule. The tests
   first add a second product.
2. **A second product on a shipped issuer** makes the world invalid
   (`E_INVOICE_PARTY_PRODUCT_MISSING`), because a role names the vendor alone. The editor
   previews it with the loader code and does not refuse.
3. **`delete_pop` with `rebind`** is refused on every valid document, because no other
   holder can take the Pop's opening row. Rule whether that delete should offer `rebind`.
4. **Built-in container names.** `add_container` accepts `pop_cash` and
   `mal_sink_container` as profile container names, as the loader does.
5. **Banking the first Pop.** `bind_pop_custodian` leaves `E_POP_SETTLEMENT_INVALID` until
   the rail's load debtor is switched. Only `kit_bank_pop` switches it.
6. **Process close** (reading 2) and **"same process"** (reading 18): the spec sentences
   could say what was built, or rule otherwise.
7. **Spec 50 and the loader's codes.** The loader and the config models raise 123 codes;
   43 are not in chapter `50`, and eleven are in no table: `E_GRACE_TICKS_INVALID`,
   `E_INVOICE_CATEGORY_INVALID`, `E_OPENING_BALANCE_CURRENCY_INVALID`,
   `E_ROUTING_COMPLETION_MODE_INVALID`, `E_SETTLEMENT_DEMAND_DRIVER_MISSING`,
   `E_SETTLEMENT_DEMAND_TRIGGER_UNKNOWN`, `E_SYNC_LEG_VALUE_DATE_INVALID`, `E_YAML_PARSE`,
   `W_ALL_LINKS_UNKNOWN`, `W_INTAKE_WINDOW_LOW`, `W_NO_PACING`. `explain_diagnostic` words
   those from the loader's own message.
8. **Kit-built worlds have no purchase settlement and no `Onboard` intent** (reading 14).
   Rule whether a kit should author them.
9. **Two SDK hosts.** Criterion 4 of spec 101 is shown with the official Python and
   TypeScript SDK clients. Neither is a project dependency, so both tests skip where the
   SDK is absent. No test starts a desktop host application.
10. **Delivery order step 8** of spec 97 (local fee-document tools of chapter `99`) is not
    part of this delivery, by the owner's instruction that fee-document parsers are
    handoff `100`.

### Limits that remain

What the re-checks of the last fix round still showed, and what was never exercised.
None of these changes a simulation outcome.

Editor service:

1. **Very large integers.** The viewer routes `/validate`, `/normalize` and `/analyze`
   answer `500 internal_error` (a JSON body) on a YAML text with an integer of several
   thousand digits. A JSON request body with such an integer is answered `400` by the
   framework's parser. Inside a session such a value is shown as text and the draft is
   valid and not exportable (reading 23).
2. **Malformed drafts.** Analysis fails on some drafts whose ids are not text (a mapping
   as a `product_id`). The failure is caught and logged; the draft stays open without a
   graph. `/analyze` on `world: x` answers `500 internal_error`, as the viewer did before.
3. **Maps left open in argument schemas:** `entity_roles`, `product_id_map`,
   `coding_table`, a fee `filter`, the intent-id maps of kits. An unknown key there is
   written and the loader judges it.
4. **Whole-value writes replace a wrong-typed value** already in the draft
   (`update_intent` destinations, `set_fee_claim_ref`, `bind_pop_custodian`). Writes that
   add into a wrong-typed section are refused.
5. **`money: 5` with opening rows** cannot be repaired by `set_money`; the author edits
   the text and reopens it.
6. **Id rules that are one-directional.** A new `penalty_fee_id` is checked against the
   fee and demand ids of its profile, not against intent ids. `kit_prepaid_issuer` does
   not check its spend and refund intent ids against contract ids of other profiles.
7. **`rebind`** checks that the target exists and has the right kind. What the loader
   then says about the rebound rows is in the preview's diagnostics.
8. **`set_role_binding`** with a misnamed selector key is refused as `unknown_argument`;
   the details no longer carry `E_PIPELINE_ROLE_SELECTOR_INVALID`.
9. **A money fact of a Pop deleted later in the same batch** is listed under the Pop's
   id. Only the `Load` fact says the entity was removed later.
10. **Answers for display.** Two YAML keys that read the same (`1` and `"1"`) are shown as
    `1` and `1 (2)`. Two very large integers that differ only in the middle read the same.
11. **A refused export of an invalid draft** lists the loader's errors without `node_id`
    and `field_path`; the session's own diagnostics carry them.
12. **Cost.** Open, apply, undo and redo of a valid draft now run the normalizer once
    each (about 50 ms more on the default world), so that `exportable` says what export
    would do.
13. **`diagnostic_targets.py`** reads private names of `inspect.py` and of the analyzer.

MCP server:

14. **Signals and a blocked exit.** After shutdown a `SIGTERM` or `SIGINT` ends the
    process at once, and one that arrives while the autosave is written takes effect when
    it is done. A signal that itself starts the shutdown does not end a process whose exit
    waits for a thread (an assistant request in a slow name lookup, 25 s in the test
    replay); a second signal does. With no signal such a process waits for the thread.
15. **A signal held during the autosave ends the process with `os._exit(0)`**, also when
    `main()` was called by embedding code, whose own handlers and exit hooks then do not
    run.
16. **`--with-ui` shutdown.** A request still running in the page's thread gets one
    second. One that takes longer could be acknowledged and not be in the autosave draft.
    The page's app runs with its lifespan off in this mode; the MCP process does the
    autosave.
17. **No desktop host application was started.** Criterion 4 of spec 101 is shown with
    the two official SDK clients.

Assistant:

18. **No real model provider was called.** Every assistant test uses a local stand-in
    endpoint.
19. **A placeholder key of 8 or more characters that is also a word of the model's
    text** (`operations`) is masked wherever it occurs, which breaks tool calls. A real
    key does not collide.
20. **A browser's password manager** may offer to save the key field. The page does not
    store it.

Page:

21. **Selection after undo or redo of a rename** follows the new id only for a batch the
    page confirmed itself. For another batch (one applied over MCP) the selection is
    cleared.
22. **Closing a session while neighbourhood focus is on** and opening a template again
    leaves most nodes outside the pane until Fit view.
23. **The viewer re-fits the view on every Analyze, Validate or Normalize**, also after a
    hand zoom.
24. **Clicking a profile supernode** selects it and expands the profile.
25. **`export_blockers` is not shown before the Export click**; the refusal is.
26. **A node hidden by Collapse** that the author had overlapped by hand with a dragged
    node is moved to a free place when it comes back.
27. **The page tests run against a mocked service.** The built page was checked against
    a live service only in the browser pass above.

---

## `web-client` merged to `main` (handoffs 94, 95, 96)

**Merged:** 2026-12-30, by owner instruction. `origin/web-client` at `4387b28` was merged
into `main` at `1a2dfef`. `main` now carries the web filters, closed obligations and in-app
links (handoff 94), the Flows section (handoff 95) and the gate groups and container kinds
(handoff 96), together with the money-storage fixes for decisions 95–104.

One conflict, in `CLAUDE.md`: the module layout and the ADR list. The result keeps the
`main` text and adds the `web-client` lines. `docs/RELEASE-NOTES.md` and
`engine/agents/product.py` merged without conflict; the product snapshot keeps
`bound_products`.

### What the merge changes for an operator

- The web client now reads the `ledgers[]` rows of decision 99. Books / Ledgers shows
  `holder=<id>` on a ledger kept per holder, one row per holder. The handoff 96 entry
  below says the server did not send `holder_id` yet; that was true on `web-client` and
  is no longer true on `main`.
- Nothing else the client reads changed on `main`: event names and payloads,
  `GET /history/events`, commands, `obligations[]`, `containers[]`, products and Pops are
  as the client was written against.

### Open points seen in the merge review

None is caused by the merge. Each was already so on one side.

- A per-holder ledger row opens Books / Movements filtered by product and ledger only,
  so each holder's row opens the same list. Movements has no holder filter.
- Books / Ledgers still captions the figure `Net` under "Running totals since tick 0".
  With decision 99 the figure includes the row's opening amount.
- A sink row can read `-0.00 USD` on Balances and Flows. The engine sends `-0.0` there.
- `docs/spec/` still says handoffs 94, 95 and 96 are not merged (chapters `00`, `12`,
  `60`, `71`, the spec README, ADR-0009, ADR-0011 and the three handoffs). Those files
  belong to the spec agent.

### Test commands and results

Run on 2026-12-30 on the merged tree.

| Command | Where | Result |
|---|---|---|
| `npx vitest run` | `frontend/` | 30 files, 1741 tests passed |
| `npx tsc -b` | `frontend/` | no error |
| `npx eslint .` | `frontend/` | no finding |
| `npm run build` | `frontend/` | built |
| `python -m pytest -q --ignore=tests/test_tui.py -p no:cacheprovider` | repository root | 1532 passed |
| `python -m pytest tests/test_tui.py -q -p no:cacheprovider` | repository root | 107 passed, 6 failed |

The six `tests/test_tui.py` failures are the known ones of this container: four
`test_selectable_log_*` and two
`test_h84_older_and_live_are_keyboard_reachable_and_the_run_strip_is_unchanged`. `client/`
and that test file are the same on both parents and in the merge.

Three read-only reviewers checked the merge before the push. Every path changed on one
side only equals that side byte for byte: 22 from `main`, 57 from `web-client`.
`engine/agents/product.py` equals the clean automatic merge. In a browser on the default
world, `tests/fixtures/v3_pipeline_full.yaml` and `configs/prototype_v0.yaml`, every
section opened with no console error, and the figures compared with `GET /snapshot` and
`GET /history/events` matched.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The merge adds no engine code of its own. Against `main` the engine differs only by the `bound_products` snapshot field of handoff 95. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `engine/agents/pop.py` is the `main` file. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | Configs are the `main` files. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | The `main` suites plus `tests/test_neighborhood_flows.py`: 1532 passed. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event added by the merge. |

---

## Web gate actions and container kinds (handoff 96)

**Handoff:** `docs/spec/96-web-gates-and-container-kinds-handoff.md` (spec 60 §Gate actions
and container kinds, §World / Agents on the web client, §In-app links; spec 52 §Money
storage).
**Delivered:** 2026-12-30 on branch `web-client`, not merged to `main`. `origin/main` at
`9283a86` (the handoff 96 specs and the money-storage fixes for decisions 83–94) was merged
into `web-client` first (`778be50`); handoffs 94 and 95 are kept. Files: `frontend/` only.
`client/` (the TUI), `engine/`, `configs/` and `docs/spec/` carry what `main` carries. No
command name, request shape or snapshot field changed.

### What changed

- **Two gate groups** on the gate panel of World / Agents
  (`frontend/src/sections/world/Agents.tsx`).
  - **This product, every counterparty.** Onboarding and transacting each show `open` or
    `closed` from the snapshot flag, with `Open onboarding for everyone`, `Close
    onboarding for everyone`, `Open transacting for everyone` and `Close transacting for
    everyone`.
  - **This product, one counterparty.** The counterparty selector comes first and starts
    unselected; `MAL` is not offered. Once a counterparty is chosen the group names it,
    says `allowed` or `disabled` from `disabled_counterparties`, and the buttons read
    `Disable transactions with <id>` and `Enable transactions with <id>`.
  - The button that matches the current state is disabled and keeps its label, so the
    disabled action is the current state. The old labels are gone from the web client.
  - The commands are the same six: `OpenOnboarding`, `CloseOnboarding`,
    `OpenTransacting`, `CloseTransacting`, `DisableTx`, `EnableTx`.
- **Container kinds** (`frontend/src/containers.ts`). Each Accounts / Balances row states
  its kind in words, from the snapshot: `Cash in hand of <Pop>`; `Claim of <holder> ·
  <claim_ref>, held at <custodian product>`; `Customer-funds cash of <product>`;
  `Custodian cash of <product>`; `MAL sink`; `Sink of <product>`; `Cash of <product>`.
- **Links on a Balances row.** The holder opens that Pop's World view, or Agents with
  that product selected. The custodian product opens Agents with it selected, and its
  vendor opens Agents on that vendor. `Backing cash` on a claim row stays in Balances on
  the same product and marks the cash row behind the claim. A link inside a row does not
  open Movements; the rest of the row still does.
- **World / Pops.** `cash in hand` opens Balances on that Pop's cash-in-hand row. `bank
  claim` opens Balances on the custodian product with the Pop selector on that Pop. An
  instrument `balance` opens Balances on that instrument with the Pop selector on that
  Pop. The row the figure comes from is marked and takes keyboard focus.
- **Flows.** Stock labels use the same kind words. A Pop's `Cash in hand` stock opens
  the same Balances row as the World link, and its `Bank claim` stock the custodian
  Balances row for that Pop. Nothing else on the diagram changed.
- **Books.** A ledger row shows `holder=<id>` when `ledgers[]` carries `holder_id` (spec 52
  now keeps some ledgers per holder).

### Money

This handoff moves no money. It labels stocks the snapshot already carries.

| What the row shows | Where it comes from |
|---|---|
| Cash in hand | The container row whose `product_id` is a Pop, `current_balance` |
| Claim | The container row with a holder and a `claim_ref`, `current_balance` |
| Backing cash | The same product's row with no holder and `is_sink` not true |

### Decisions where the specs are silent

Recorded so the spec agent can confirm or change each. The first one matters most.

- **A row with a holder and no `claim_ref` is in no line of the kind table.** `Claim`
  needs both fields and `Cash` is "any other row with no holder". In the default world
  this is each card's `customer_funds_container` row of the Pop, the row behind an
  instrument balance. It is shown as an eighth kind: `Instrument balance of <holder>,
  held at <product>`. It offers `Backing cash` like a claim row, which marks the
  customer-funds cash row.
- **A disabled gate button uses `aria-disabled`,** not the native attribute, and does
  nothing when pressed. A keyboard operator then keeps focus on the button when a tick
  makes its action the current state. With no live stream all six are disabled that way.
- **Before a counterparty is selected** the two buttons read `Disable transactions with
  one counterparty` and `Enable transactions with one counterparty`.
- **A flag the snapshot does not carry** states neither `open` nor `closed` and disables
  neither button of its pair.
- **Wording spec 60 does not give:** `Sink of <product>`, `Cash of <product>`, `MAL sink`;
  the owning vendor follows a statement as `(vendor <id>)`; the counterparty statement
  reads `transactions with <id>` then `allowed` or `disabled`, the id being a party link.
- **The row a link shows** is marked and focused. The mark stays until the operator
  changes a Balances selector, and a world reset clears it. When several rows answer a
  link, Balances opens on the product and marks none.
- **A Pop figure with no row to open** stays plain text: `cash in hand` when the snapshot
  has no container row of that Pop, `bank claim` when the Pop names no custodian, an
  instrument `balance` when the Pop has no balance row on that instrument.
- **Backing cash keeps the Pop selector** the operator had.
- **On Flows only the two Pop stocks changed their click.** A Pop's per-instrument
  `balance` stock still opens World / Pops, as handoff 95 states, although the same
  figure on World / Pops now opens Balances. Two stocks of one node that would read the
  same get their container ref appended.
- **Id collisions.** A holder id resolves as a Pop first, then as a vendor's product.
  When two vendors list one product id, the first in id order gives the vendor and the
  product class.
- **`ledgers[].holder_id`.** Spec 52 says each ledger row carries it. The server on this
  branch does not send it yet, so Books shows no holder tag against it today.
- **Criterion 11 and the kind `Cash`.** The default world has no row of that kind: every
  row without a holder there is customer-funds cash, custodian cash, a sink or the `MAL`
  sink. `Cash` is tested on an invented row.

Further points the review raised that the specs do not decide:

- **Between a press and the tick boundary** the state word and the disabled button do not
  change. The pressed button stays available, and only the acknowledgement line says a
  command is queued.
- **A counterparty the engine never treats as that product's counterparty** is still
  offered. For example a scheme vendor can be disabled at an issuer product: the
  snapshot lists it and the panel says `disabled`, while spend at the product goes on.
- **Selecting another product of the same vendor clears the counterparty.** Spec 60 names
  the vendor change only.
- **A Pop's per-instrument stock on Flows** keeps its handoff 95 label `<product>
  balance`, while the same amount on the instrument's node reads `Instrument balance of
  <Pop>`.
- **An instrument `balance` with no row to open** is plain text, like cash in hand and bank
  claim. The shipped `configs/prototype_v0.yaml` is such a world: its card has no balance
  container.
- **A holder that is a Pop opens that Pop** also when a vendor carries the same id. Other
  party links keep the vendor-first order of handoff 94.
- **Contract tokens.** The kind table needs `customer_funds_cash_container` and the product
  class `CustodianProduct`. The client names both in `frontend/src/containers.ts` only.
  `pop_cash` and `custodian_cash_container` are not needed and not used.
- **Long claim labels on Flows** can be cut by the node width before the claim ref. The
  tooltip and the accessible name carry the label in full.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | Only `frontend/` changed. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | No engine file changed. The client still emits no root intent. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config changed. Kind words and link targets are derived from the snapshot. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Engine suites as on `main`. Frontend tests assert that the six gate buttons send the same six command bodies as before, that a disabled button sends nothing, and that every new link sends no request. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event, snapshot field, route or command added or changed. |

### Review of the delivery

Three read-only reviewers drove the built page in a browser against the real engine, each
followed by a verifier. They found no blocker and no major defect. Three minor points were
fixed and pinned by tests, then checked again in a browser:

- A long id ran past the gate panel border. Ids now wrap in the panel title, the
  counterparty line, the `tx disabled for` list and the Pop link headings.
- The holder link of a Balances row opened the vendor when a Pop and a vendor carried the
  same id. It now opens the Pop.
- An instrument `balance` with no balance row opened an empty Balances list. It is now
  plain text.

One point is left open: when a vendor and a Pop carry the same id, the counterparty
selector offers two options with the same value and cannot tell them apart. The loader
accepts such a world. No shipped config has one.

### Test commands and results

Run on 2026-12-30 on the delivered tree.

| Command | Where | Result |
|---|---|---|
| `npx vitest run` | `frontend/` | 30 files, 1741 tests passed |
| `npx tsc -b` | `frontend/` | no error |
| `npx eslint .` | `frontend/` | no finding |
| `npm run build` | `frontend/` | built |
| `python -m pytest -q --ignore=tests/test_tui.py -p no:cacheprovider` | repository root | 1045 passed |
| `python -m pytest tests/test_tui.py -q -p no:cacheprovider` | repository root | 107 passed, 6 failed |

The six `tests/test_tui.py` failures are the ones this container had before the web
client existed: four `test_selectable_log_*` and two
`test_h84_older_and_live_are_keyboard_reachable_and_the_run_strip_is_unchanged`. The TUI
is unchanged by this handoff.

Frontend tests by acceptance criterion:

| Criterion | Tests |
|---|---|
| 1–4, the two gate groups and the disabled current action | `src/sections/World.test.tsx` |
| 5, 6, 8, container kinds and Balances links | `src/containers.test.ts`, `src/sections/Accounts.test.tsx`, `src/components/IdLink.test.tsx` |
| 7, Pop links | `src/sections/World.test.tsx`, `src/session/session.balances.test.ts` |
| 9, Flows stock labels and the two Pop stocks | `src/flows.test.ts`, `src/sections/Flows.test.tsx` |
| 10, no world id in the client | `src/session/session.noids.test.ts` |

In the browser, on the default world: the six button labels match spec 60 and none of the
old labels is on the page. Each of the six commands was sent and its effect read back from
`GET /snapshot` after the next tick. A press on a disabled button sent no request. All 15
Balances rows state a kind that matches a reading of the spec table made apart from the
client code: 5 claims, 3 sinks, 2 customer-funds cash, 2 instrument balances, 1 custodian
cash, 1 cash in hand, 1 `MAL` sink. Every link landed where spec 60 says and none opened
Movements. The same checks ran on `tests/fixtures/v3_pipeline_full.yaml`,
`configs/prototype_v0.yaml` and `configs/prototype_v2_foundations_example.yaml`.

---

## Neighborhood flows: the web section Flows (handoff 95, ADR-0011)

**Handoff:** `docs/spec/95-neighborhood-flows-handoff.md` (ADR-0011; spec 60 §Neighborhood
flows; spec 52 §Neighborhood flows; spec 12 §Web client; spec 61 §Neighborhood diagram;
spec 62 §Web client tokens; spec 70 §Web client).
**Delivered:** 2026-12-30 on branch `web-client`, not merged to `main`. `origin/main` at
`823b29c` (the handoff 95 specs and the money-storage delivery fixes) was merged into
`web-client` first (`dc0a90c`); the handoff 94 behaviour on the branch is kept. Files:
`engine/agents/product.py` (one snapshot field), `tests/test_neighborhood_flows.py`,
`frontend/`. `client/` (the TUI), `configs/` and `docs/spec/` are unchanged.

### What changed

- **`bound_products`** (spec 52 §Neighborhood flows). Every product entry of the snapshot
  carries the role and product id of each `pipeline_role_bindings` entry that names a
  product, ordered by role. A role that names only an agent, a local sink or a context
  reference is left out. A product that binds no product carries an empty array. Nothing
  in the engine reads the field. It is the only API change.
- **Flows**, key `8` (`frontend/src/sections/Flows.tsx`, `frontend/src/flows.ts`). The
  operator focuses one vendor, product, Pop or `MAL` and sees the nodes within the hop
  count. The first focus is the first vendor in snapshot order. A vendor's hop `0` holds
  the vendor and its products.
- **Hops.** The control shows the count and has a decrease and an increase button. The
  range is `0` through `8`, the default `1`. A change redraws at once, keeps the focus
  and sends nothing. It works paused, running and with no live stream. When a higher
  count would add no node, the view says the neighborhood is complete.
- **Structure** comes from the snapshot alone: vendor and product, Pop and instrument, Pop
  and channel, Pop and custodian, product and bound product, a container's holder and its
  product, `MAL` and every Pop.
- **Stocks** are the latest snapshot fields, shown as carried: a Pop's `cash_in_hand`,
  `bank_claim` and each link's `instrument_balance` and `held_amount`; each `containers[]`
  row of a product and the product's `held_amount`; `mal.container_balance`.
- **Flows** are sums of the held events whose `tick_id` is the snapshot's tick. Money: every
  `value_transfer_event` that is not `failed`, between the two ends spec 60 names.
  Settlement: every `settlement_resolution_event` with `final_status` `paid`. Population
  (off at first): a link's `onboarded_count` and `active_count`, and a Pop's absorbed
  amount of the tick. Messages (off at first): intents between two shown products.
  Nothing is summed across ticks and nothing is drawn between ticks. Pause leaves the
  frame; Next Day replaces it.
- **Not held.** When the client does not hold the events of the snapshot's tick, stocks
  and structure still show, the flows of that layer are not drawn, and the view says so.
- **Clicks.** A node header focuses that node. A product or container stock opens Accounts
  / Balances for that product; a Pop stock World / Pops; the `MAL` stock World / Agents. A
  money flow opens Accounts / Movements with the tick range set to that tick; a
  settlement flow Books / Movements; a message flow Pipeline with the text set to its
  `intent_id`.
- **Session** (`frontend/src/session/session.ts`): `state.flows` (focus, hop count,
  layers) with `setFlowFocus`, `setFlowHops`, `setFlowLayer` and `openFlow`. They are
  client state, never a command. A world reload keeps the focus when the new snapshot
  carries it, and keeps the hop count.

### Money

This handoff moves no money. Every figure is read, none is computed anew:

| Figure | Source |
|---|---|
| Stock | The snapshot field, formatted with `amount_scale_dp` and its currency |
| Money flow | Sum of `value_transfer_event` `amount` of the tick, status not `failed`, per ordered pair of ends and currency |
| Settlement flow | Sum of `settled_amount` of the tick's `paid` resolutions, per ordered pair of ends and currency |
| Absorbed | Sum of `successful_total_amount` of the tick's `action_outcome` with `intent_kind` `Absorb`, per Pop |

Sums are exact decimal sums of the amounts as the events carry them.

### Decisions where the specs are silent

Recorded so the spec agent can confirm or change each.

- **Messages: "status accepted".** Spec 60 says an intent with `status` accepted draws an
  edge. The engine emits `executed`, `pending` and `rejected`, never `accepted`. Every
  intent that is not `rejected` is drawn.
- **Messages are summed per `intent_id`.** One tick emits many intents with the same
  `intent_id` between the same two products. They are one line with their summed amount
  and their count. The click target (Pipeline, that tick, that `intent_id`) is the same
  for all of them.
- **Backing-cash movements count in a money flow,** as the handoff's Money table reads
  ("every held `value_transfer_event` whose status is not `failed`"). A transfer end the
  event does not name resolves to no node, so that transfer is not drawn.
- **A flow whose two ends are the same node is not drawn.** It joins nothing. This
  happens when a claim moves between two rows of one holder.
- **Direction.** Money and settlement flows are directed and are summed per ordered pair:
  A to B and B to A are two figures.
- **One line per pair of nodes.** Every flow between two nodes is listed in one label box
  on one line. The box marks its line and its two ends on hover and on keyboard focus.
- **A product id that equals a Pop id is that Pop,** and one that equals `mal_id` is
  `MAL`, wherever a product id is resolved: flow ends, structure and stocks. Spec 60
  states it for transfer ends only.
- **Node identity is kind plus id.** A vendor and a product may carry the same id. Two
  vendors that list one product id share one product node.
- **"Held".** The client keeps the lowest tick whose events it holds in full. It is set
  when a fill or a join has read the window, and cleared after a fill and a join that
  both failed and after a world reset, until one tick opens on the stream. It is withheld
  while a snapshot read with `GET /snapshot` is ahead of the events of its tick. On top
  of that, each layer's list must still hold the whole tick: the line cap drops the
  oldest lines first.
- **Before the first commit** the view says that no tick has committed and shows no
  not-held statement.
- **Layers on a world reload** return to their defaults. Spec 60 names only the focus and
  the hop count as kept.
- **The hop buttons use `aria-disabled` at `0` and at `8`,** not the native attribute, so
  a keyboard operator keeps focus on the button. A press at the bound does nothing.
- **Colours not named by spec 62:** a message line uses the accent colour, a structural
  line the border colour, Population figures the muted colour.
- **Key `8`** follows the rule of keys `1`–`7`: it is ignored while a selector or a filter
  box has focus. `Shift+Left` / `Shift+Right` do nothing in Flows.
- **A paid resolution or a transfer of amount zero** is drawn with the figure zero.
- **Snapshot order.** JavaScript lists object keys that are digit-only strings first, so
  a world whose ids are digit-only is not in snapshot order. No shipped config has such
  ids.
- **Self-bindings and unknown ids in `bound_products`** are carried as authored. The
  client draws no edge for a product bound to itself or to an id the snapshot lacks.

Further points the review raised that the specs do not decide:

- **A money flow whose focus end is a holder.** Spec 60 §Clicks sets Product to the focus
  "when the focus is a product end of that edge". An end may be a product through a
  holder id, for example an issuer's claim at its custodian, and the Accounts / Movements
  product filter matches product ids only. Product is therefore set only when the focus
  is the transfer's own product id on every transfer the figure sums. Otherwise it stays
  `All`, and the tick range lists every summed transfer.
- **A stock that is one Pop's row** opens Accounts / Balances for its product, as spec 60
  states. Balances then shows its default Pop, so in a world with several Pops the
  clicked row may be hidden until the Pop selector is changed.
- **Population while flows are not held.** The link counts are snapshot figures and still
  show. The absorbed amount is a tick figure and does not. The not-held statement names
  Population.
- **Scrolling.** The diagram brings a control into view when keyboard focus reaches it,
  and brings the focus node into view after a refocus. A new tick, a hop change and a
  layer toggle do not move it.
- **Negative zero.** The engine emits `-0.0` for a sink container that nets to zero.
  Flows shows `-0.00`, as Accounts / Balances already does.
- **A world with no `money` block** carries bare numbers for Pop and `MAL` amounts, so
  those stocks show no currency while the transfers between the same nodes carry one.
- **`bound_products` ordering** is plain string order, so an upper-case role sorts before
  a lower-case one. A `local` selector is omitted.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | No pipeline module changed. `engine/agents/product.py` gains a read-only method that lists authored role bindings. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `engine/agents/pop.py` is unchanged. The client still emits no root intent. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config or config model changed. `bound_products` repeats what `pipeline_role_bindings` already authors. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Engine suites unchanged and green. `tests/test_neighborhood_flows.py` asserts nothing in the engine reads the field. Frontend tests assert that focus, hop count, layers and every diagram click send no request. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event added or changed. Five ticks on four worlds give the same event stream as the parent commit once the new field is set aside. |

### Known limits

- With several layers on at two or more hops, many pairs share one gap between columns.
  Their label boxes stack and can sit away from their line. Hovering or focusing a label
  box marks its line and its two end nodes. A wider layout needs a spec word on density.
- A long container label or `intent_id` is cut with an ellipsis in its box. Its tooltip
  and its accessible name carry it in full.

### Test commands and results

Run on 2026-12-30 with Node 22.24 and Python 3.13.

| Command | Where | Result |
|---|---|---|
| `python -m pytest tests/test_neighborhood_flows.py -q -p no:cacheprovider` | repository root | 13 passed |
| `python -m pytest -q --ignore=tests/test_tui.py -p no:cacheprovider` | repository root | 959 passed |
| `python -m pytest tests/test_tui.py -q -p no:cacheprovider` | repository root | 107 passed, 6 failed: the same six that fail before this handoff (four `test_selectable_log_*`, two `test_h84_older_and_live_*`). `client/` is unchanged |
| `npm test` | `frontend/` | 1508 passed in 27 files |
| `npx tsc -b` | `frontend/` | clean |
| `npx eslint .` | `frontend/` | clean |
| `npm run build` | `frontend/` | succeeds |

Tests the handoff names (criterion 14):

- `tests/test_neighborhood_flows.py`: `bound_products` on every product entry of the
  default world, equal to what its role bindings author and ordered by role; an empty
  array on a product with no bindings (`configs/prototype_v0.yaml`) and on one whose
  bindings name only agents; the field in `GET /snapshot` and in `state_snapshot`.
- `frontend/src/flows.test.ts` (119 tests): the seven structural rules, the hop-`0` and
  hop-`1` sets, rings, reach and "complete", stocks, the sums of one tick.
- `frontend/src/sections/Flows.test.tsx` (72 tests): the hop control and its bounds,
  refocus, the default layers, a money-flow sum, the not-held statement, the clicks.
- `frontend/src/session/session.flows.test.ts` (79 tests): the Flows state, the world
  reload rule, the held-tick mark, `openFlow`.
- `frontend/src/App.test.tsx`: key `8`, eight sections, keys `1`–`7` unchanged.

Checks beyond the suites:

- **Against the engine.** An oracle written from the spec text alone computed, from
  `GET /snapshot` and `GET /history/events`, the node set, every stock and every flow
  figure for each node as focus at each hop count. The built page was compared with it
  in headless Chromium over more than 2,000 frames on four worlds, paused and running at
  3×, across reloads and with failed transfers present: no mismatch.
- **No simulation change.** Five ticks on four worlds give the same event stream on this
  commit and on the commit before the work, once `bound_products` and wall-clock fields
  are set aside. `GET /snapshot` differs only by that field.
- **Review.** Each piece was reviewed against its criteria, then the whole delivery by a
  three-part audit whose findings were each verified. Four defects were confirmed and
  fixed with tests: a Population figure cut off from 10,000 onboarded; a control reached
  by Tab staying out of view; the focus node out of view after a refocus; a money-flow
  click that set a product filter hiding the transfers it summed. A browser pass on the
  fixed build confirmed all four.

---

## Web client filters, closed obligations, World layout and in-app links (handoff 94)

**Handoff:** `docs/spec/94-web-client-filters-handoff.md` (spec 60 §Web client filters and
World layout, §In-app links, §Web client, §Selected-row detail, §TUI history window; spec 51
§Event history query; spec 52 §Event history, §Snapshot additions; spec 12 §Web client;
spec 70 §Web client).
**Delivered:** 2026-12-29 on branch `web-client`, not merged to `main`. Files: `frontend/`
only. `client/` (the TUI), `engine/`, `configs/`, `tests/` and `docs/spec/` are unchanged. No
API route or response field was added.

### What changed

- **Filters** (`frontend/src/filters.ts`, `components/FilterBar.tsx`). Books / Movements,
  Accounts / Movements, Pipeline, Obligations, Messages and Logs each have a filter bar
  above the list: the selectors spec 60 lists for that view, tick from / tick to, a text
  box and Clear filters. A filter hides rows of what the view already holds, Older blocks
  included. It sends no request, changes no held row and no snapshot total. Options are
  `All`, then the values the held rows and the snapshot carry. Filter values live in the
  session: they survive a section switch and are cleared by a world reset.
- **Closed obligations.** Obligations has an Open / Closed / All switch. Open rows are
  `obligations[]`, as before. Closed rows are rebuilt from retained history: one paged
  `GET /history/events` for `invoice_transaction_event` and `settlement_resolution_event`,
  applied in `seq` order, keeping the latest invoice payload and the latest resolution per
  `invoice_id`. An invoice is closed when it is not in `obligations[]`, its invoice event
  is retained, and either that event is not payable or a later resolution is `paid`. A
  closed row is never held and has no payment action. The list has a status column. The
  view states the tick retention starts from, and says so when the read failed; open rows
  stay visible then.
- **Web World** has Summary, Agents and Pops. On Agents a product row is selectable; the
  selected product opens a gate panel that names it: the two flags, Open / Close
  Onboarding, Open / Close Transacting, the disabled counterparties, a counterparty
  selector and Disable Tx / Enable Tx. No product is selected at first, so no gate
  command can be sent without choosing one. `MAL` has no product rows and no panel. The
  panel sits beside the product list from 1024 px of width and under the selected product
  below that. `frontend/src/sections/world/Controls.tsx` and the scope keys
  `controlTarget` / `controlCounterparty` are retired.
- **In-app links** (`components/IdLink.tsx`, the `open*` methods of the session). A
  Ledgers product heading or ledger row opens Books / Movements filtered by that line; a
  Balances product heading or container row opens Accounts / Movements filtered by
  product, container, holder and claim. World party and product ids open the matching
  World view. A selected product jumps to Pipeline, Books / Ledgers and Accounts /
  Balances. Party, product and invoice ids in the detail panes of Pipeline, Books /
  Movements, Accounts / Movements, Obligations and Messages are links. A link resets the
  other filters of its destination and moves keyboard focus to the destination list or
  pane. An id the snapshot does not carry leaves the operator where they are and says so.
- **Drill-through** from a message, and an invoice link, also match a closed retained
  obligation: Obligations moves to Closed (or stays on All) and selects the row.

### Decisions where the specs are silent

Recorded so the spec agent can confirm or change each.

- **Two more triggers for the closed-obligation read.** Spec 60 names connect, reconnect
  and selecting Closed or All. The read also runs after each stream `state_snapshot`
  while Closed or All is shown, so an invoice that has just left `obligations[]` shows as
  closed and does not vanish from All. It also runs when an invoice link or a
  drill-through does not find its invoice among the held rows. It is never sent without a
  live stream; a read in flight when the stream ends is dropped.
- **Clear filters and the switches.** Clear filters resets the filters of spec 60 §Filter
  rules. In Obligations it leaves Status, Agent, Role and Queue as they are. In Messages
  it also resets severity, agent and unread.
- **"No product is selected when the sub-tab opens."** The selection starts empty, is kept
  when the operator leaves World and returns, like every other scope, and is cleared by a
  vendor change and a world reset. The product heading does not toggle off.
- **The clock stamp** at the start of a list line is not searched by the text box. It is
  the client's clock, and searching it would match lines by time of day.
- **Tick range on Logs.** The rule reads the payload `tick_id`, so `command_ack`,
  `speed_changed` and client notices are hidden once a bound is set.
- **Which detail-pane fields are links** is decided by field name on top-level text
  values: party for `agent_id`, `vendor_id`, `pop_id`, `mal_id` and their `*_` forms and
  `counterparty_id`; product for `*product_id`; invoice for `*invoice_id`. A holder id
  resolves as a party or a product.
- **Whole-row links.** A ledger or container row is one button, so the Ledgers and
  Balances lists are no longer tables and their text cannot be selected for copying
  there. Paths and refs stay copyable from the Movements detail pane.
- **A row that names no holder, with Balances scoped to one Pop,** links with holder set
  to that Pop, as spec 60 states. The holder filter then hides every transfer that carries
  no holder field, so the list can be empty.
- **A message that names only a settlement demand** matches an open invoice of that demand
  first, then the closed retained invoice of that demand issued last.
- **A product id carried by two vendors.** `openProduct` opens the first vendor in sort
  order. No validation rule makes product ids unique across vendors.
- **A closed non-payable row** keeps the three action buttons, disabled, with the reason.
  An open non-payable row still shows no payment action.
- **Overdue** applies to closed rows as written: a paid invoice whose due date has passed
  matches `overdue`.
- **A payable invoice that left `obligations[]` with no retained paid resolution** is
  neither open nor closed and is listed nowhere.
- **Options beyond the listed values.** The Logs event filter also offers lifecycle event
  names a held line carries. The Messages agent filter lists snapshot parties first, then
  any agent only a held message names.

Further points the review raised that the specs do not decide:

- **Between a snapshot and the read that follows it,** an invoice paid in that tick is in
  neither list under Closed or All for the length of one request.
- **No invoice link on Accounts / Movements.** A payment transfer names its invoice only
  in `trigger_id`, which the field-name rule does not treat as an invoice id.
- **Keys `1`–`7` and `Shift+Left` / `Shift+Right`** are ignored while a filter text or
  tick box has focus, as they are for a selector, because they are text editing there.
- **A filter change that brings most of a full 2000-line list back** takes about a
  quarter of a second on the test machine. Narrowing takes under 30 ms. The cost is
  bounded by the line cap.
- **Dismiss on the link notice** removes the focused button, so keyboard focus returns to
  the page.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | Only `frontend/` changed. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | No engine file changed. The client still emits no `Onboard`, `Load`, `Spend`, `Return` or `Withdraw`. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config changed. Filters and links are client-local view state. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Engine suites unchanged. Frontend tests assert that a filter change, a link and Clear filters send no request, and that the only new request is a read: `GET /history/events` for the two closed-obligation event names. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event, snapshot field, route or response field added or changed. |

Results at delivery (2026-12-29, Node 22.24, Python 3.13):

- Frontend: `npm test` 1221 passed in 24 files; `tsc -b` and `eslint .` clean;
  `npm run build` succeeds.
- Python without `tests/test_tui.py`: 750 passed. No Python file changed.
- The built page was driven in headless Chromium against the default world. An
  independent script computed, from `GET /history/events` and `GET /snapshot`, what
  each filter value and the Open / Closed / All switch should show, and compared it
  with the page: no mismatch. No request was made while a filter changed. Links were
  followed by mouse and by keyboard. No console error.
- Review: each piece was reviewed against its criteria by an independent pass, and the
  whole delivery by a four-part audit whose findings were each verified. Seven defects
  were confirmed and fixed with tests:
  - A link or drill-through under Open could match a closed row the server had since
    pruned, then lose it without a word.
  - A late answer of the closed read could pull the operator back to Obligations after
    they had moved on.
  - A multi-page read kept asking for its remaining pages after Exit or a lost stream.
  - The retention note described the rule wrongly.
  - Below about 800×600 the list ran under the detail pane once the filter bar wrapped.
  - A focused disabled-counterparty link lost keyboard focus when the list changed.
  - One clause of the Messages text filter had no test.

---

## Web client review follow-ups and handoff 92 absorbed (handoff 93)

**Handoff:** `docs/spec/93-web-client-handoff.md` §Review follow-ups (2026-12-28); spec 12
§Web client; spec 60 §Web client (Shell, Sections), §Scope selectors; spec 52 §Money
storage.
**Delivered:** 2026-12-29 on branch `web-client`. **Merged to `main` on 2026-12-29 by
owner instruction.** Before that, `origin/main`
(`fab28f5`: handoff 92 money storage and the architect's review of handoff 93) is merged
into `web-client` (`ffb9b70`). Files: `frontend/` only. `client/`, `engine/`, `configs/`
and `docs/spec/` carry what `main` carries.

### What changed

- **No live stream, no commands** (follow-up 1). While the stream is not live (before
  the first join, during an attempt, between retries, offline, after Exit) Pause,
  Resume, Next Day, the speed buttons, Reload and Shutdown are disabled. So are the six
  gate buttons of World / Controls, the three obligation actions, and Older in all four
  lists, each with its reason shown. Exit and Reconnect stay available. The session
  refuses the same calls and sends nothing. Selecting, filtering, sub-tabs, Mark read,
  Open in Obligations and Live stay available: they send nothing.
- **No stale run mode.** While the stream is not live the strip shows the connection
  state where the run mode was (`CONNECTING`, `NO STREAM`, `OFFLINE`, `DISCONNECTED`)
  and the last mode the server reported as "last known". Intake shows `-`.
- **Drill-through focus** (follow-up 2). A successful Open in Obligations moves
  keyboard focus to the Obligations list, so the arrow keys act on the selected row at
  once. A miss stays in Messages and moves nothing.
- **Accounts holder scope** (follow-up 3). A container row names a Pop through `pop_id`,
  or through `holder_id` when that id is a Pop of the snapshot. With one Pop selected
  the view shows that Pop's rows and the rows that name no Pop, so the custodian's cash
  row and every issuer claim row stay visible. Another Pop's row is hidden. The Pop
  selector lists the Pops named either way.
- **Handoff 92 fields.** Accounts shows one deposit row per `(holder_id, claim_ref)` with
  its holder and claim. World / Pops shows cash in hand, bank claim, own funds, and the
  custodian and cash share when the snapshot carries them. A transfer line shows `-`
  for an end the event does not name (a backing-cash movement), as the TUI does.
- **Confirmed by the review and unchanged:** the agent selectors list vendors, `MAL` and
  Pops; obligation actions address the invoice; a drill-through miss stays in Messages;
  a selection hidden by a filter returns; Controls start unselected; `null` counts as
  absent; `last_event_seq` of `GET /snapshot` is the live counter.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | This delivery changes `frontend/` only. Engine files differ from the previous web-client delivery only by the merge of `main`. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | The client still emits no `Onboard`, `Load`, `Spend`, `Return` or `Withdraw`. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config changed in this delivery. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Engine suites as on `main`. The frontend tests now also assert that every command is refused, with no request, while no stream is live. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event, snapshot field or API response added or changed. The client sends fewer requests than before, never more. |

Results at delivery (2026-12-29, Node 22.24, Python 3.13):

- Frontend: `npm test` 557 passed in 17 files; `tsc -b` and `eslint .` clean;
  `npm run build` succeeds.
- Python without `tests/test_tui.py`: 750 passed after the merge of `main`.
- The built page was driven in headless Chromium against the default world after
  handoff 92. After Exit, during retries after a killed server, and offline after
  Shutdown, every command was disabled and the page sent no request until Reconnect.
  A keyboard drill-through landed focus on the Obligations list. Accounts rows for
  every product and Pop option matched `GET /snapshot`. No console error.
- Review: two test-and-review passes and one browser audit. Found and fixed: the
  last-control readout repeated a run mode without a stream and across a reconnect;
  World / Summary showed the last run mode unmarked; an obligation action in flight at
  Exit still read the snapshot afterwards; an untaken focus request could outlive a
  section change or a world reset.

Open points for the spec agent, none blocking:

- Spec 60 §Web client > Shell names the strip in "does not present a stale `running`
  mode as live". World / Summary shows the same mode, so it is now labelled "last
  known, no live stream" there too. Speed, tick and date keep their last values
  unmarked.
- Between `server_shutdown` and the stream closing the stream is still live, so
  commands stay enabled for that grace period.
- Reconnect is shown but disabled while an attempt is in progress (spec 52 §Manual
  reconnect: a no-op then). Shell says "Exit and Reconnect stay available".
- World / Pops shows the Pop's custodian, as the TUI does. `cash_share` is in the
  snapshot and is not shown: the TUI does not show it.
- The Accounts Pop selector keeps the chosen Pop across products when that Pop has a
  row on the new product, as the TUI does.

---

## Web client, ADR-0009 (handoff 93)

**Handoff:** `docs/spec/93-web-client-handoff.md` (ADR-0009 decisions 1–16; spec 12
§Web client, §Simulation controls, §Realtime robustness; spec 51 §Web client serving,
§Event history query; spec 52 §Event history, §Shutdown and reconnect, §Manual reconnect,
§Message and action acknowledgement contract; spec 60 §Web client, Views A–F, §TUI history
window, §Section layout, §Selected-row detail; spec 62 §Web client tokens; spec 70
§Web client).
**Delivered:** 2026-12-28 on branch `web-client`, not merged to `main` (ADR-0009
decision 8). Files: `frontend/` (the React app and its tests), `engine/api/server.py`
(the web UI routes only), `tests/test_web_client_serving.py`. `client/`, `configs/`, the
simulation code, World Builder and `docs/spec/` are unchanged.

### What changed

- **Serving** (spec 51 §Web client serving). `npm run build` in `frontend/` writes
  `frontend/dist` with Vite base `/ui/`. The simulation server returns the built
  `index.html` at `GET /`, `GET /ui` and `GET /ui/`, and the built files under
  `/ui/<path>`. `frontend/dist` is read at request time, so a build made while the
  server runs is served without a restart. When the build is absent `GET /` returns a
  page that names `npm install` and `npm run build` in `frontend/`. A path that
  resolves outside the build directory is answered `404`. The routes are not in the
  OpenAPI schema. No CORS middleware was added. No existing route or response changed.
- **Session** (`frontend/src/session/session.ts`). Connect order is `GET /snapshot`,
  `GET /history/events` from `tick - N + 1`, then `EventSource` on `/events`. When the
  stream opens the session reads the records above the last applied `seq` once more and
  only then applies the envelopes that waited, so no event of the gap is skipped. One
  check in `applyEnvelope` skips a `seq` that was already applied. A history response
  for another `world_generation` is discarded and the snapshot read again.
- **State from the snapshot.** World blocks, `obligations[]`, `ledgers[]` and container
  `current_balance` / `movement_*` are the latest snapshot. The client sums nothing from
  events. A field is shown when the snapshot carries it and omitted when it does not.
- **Lifecycle.** Pause pending, `pause_cancelled`, `world_restarting`,
  `world_restarted` and `server_shutdown` follow spec 12 and 52. A close after
  `server_shutdown` is a notice with the server's `reconnect_after_ms`; after five
  failed attempts with `will_restart = false` the page shows "Server offline". A close
  with no `server_shutdown` is reported as unexpected and retried with backoff from
  1 s to 30 s. Reconnect is in the lifecycle banner whenever no stream is live, sends
  no control command and rebuilds from a new snapshot. Exit closes the stream, sends
  nothing and leaves Reconnect available.
- **World reset.** `world_restarted`, a changed `world_generation`, a tick that moved
  backwards, a reconnect after `server_shutdown`, or a reconnect that finds the
  server's `last_event_seq` below a `seq` the client applied clears the lists,
  messages and their read state, fetched blocks, selections, scope selectors and
  sub-tabs. The primary section stays.
- **Run strip.** `tick_id`, `simulation_date`, `default_currency`, run mode, speed and
  the single-budget countdown (intake, then the processing slice of the same tick,
  "overrun" when the slice is spent before the commit). Pause, Resume, Next Day,
  speed `1×` / `2×` / `3×`, Reload and Shutdown call the existing control endpoints
  and show the returned `effect` and `run_mode`. Next Day is enabled only while paused.
- **Sections**, keys `1`–`7`: World (Summary, Agents, Pops, Controls), Pipeline, Books
  (Ledgers, Movements), Accounts (Balances, Movements), Obligations, Messages, Logs.
  `Shift+Left` / `Shift+Right` step the sub-tabs. Every selector is built from the
  snapshot. Every selectable list has a detail pane with literal `key: value` lines.
- **World / Controls** sends `OpenOnboarding`, `CloseOnboarding`, `OpenTransacting`,
  `CloseTransacting`, `DisableTx` and `EnableTx` through `POST /command`. The target
  and the counterparty start unselected; the gate buttons need a target, and
  `DisableTx` / `EnableTx` need both. `MAL` is not a counterparty option.
- **Obligations** lists `obligations[]` with the party rules of spec 60 §Web client.
  Pay now, Hold and Release hold post to `/actions/*` with `entity_type: "invoice"`
  and the `invoice_id`, as the TUI does. A held row is marked. After an action the
  snapshot is read again.
- **Messages** lists `operator_message_event` items from the fill and the stream, with
  severity, agent and unread filters. Mark read stays in the browser. Open in
  Obligations selects the correlated obligation and moves the Obligations scope to its
  creditor. The section has no payment action.
- **History window.** Each of Pipeline, Books / Movements, Accounts / Movements and
  Logs holds the last `debug_history_default_ticks` ticks (clamped to
  `debug_history_max_ticks`) and at most 2000 lines. Older fetches the `N` ticks
  before the oldest held tick with that list's event names and places them above.
  Live drops them. Older states its reason when it is disabled.
- **Tokens** (spec 62): the nine web colours, JetBrains Mono (bundled, served under
  `/ui/`), radius 0, a solid focus ring. Counts are integers; amounts carry currency
  and `amount_scale_dp`. Payload text is rendered as text only.

### Decisions where the specs are silent

Each is recorded here so the spec agent can confirm or change it.

- **Obligation actions address the invoice.** `entity_type` is always `invoice` and
  `entity_id` the `invoice_id`. A `settlement_demand_id` is shared by many open
  invoices, so it cannot name one row.
- **Agent selectors of Obligations and Messages** list vendors, then `MAL`, then Pops.
  The TUI lists vendors only, which leaves the Stage 5 funding and `MAL` demands
  (creditor or debtor a Pop or `MAL`) reachable from one side only.
- **A field whose value is `null` counts as absent** and its label is not shown.
- **Drill-through** uses the message's `invoice_id`. The `settlement_demand_id` is
  used only when the message names no invoice. When no open obligation matches, the
  page stays in Messages and says so.
- **A hidden selection is kept.** A row hidden by a scope or filter change shows as
  no selection and comes back selected when the filter returns. The TUI does the same.
- **Sequence going backwards on reconnect is another world** (spec 52 does not say how
  a client detects a server process replaced without `server_shutdown`).
- **`GET /snapshot` `last_event_seq`.** Spec 52 §Sequence numbers says it equals that
  of the latest `state_snapshot` event. The server returns the `seq` of the last event
  emitted, which is higher in the middle of a tick. The client relies on the server's
  behaviour. One of the two has to change in the spec or the engine.
- **While no stream is live** (after Exit, between retries, offline) the run controls,
  gate commands and obligation actions stay enabled and still post.
- **Unknown paths under `/ui/`** return `404`; there is no fallback to `index.html`.
  `index.html` is sent with `Cache-Control: no-cache`. Built files are read whole and
  sent without `ETag` or `Last-Modified`, so a browser fetches them again on each
  load. A cache policy for `/ui/` is not specified.
- **An Older that finds no event** keeps its look-back only while the tick it started
  from is still in the window. Spec 60 does not define "the oldest tick held" after
  an empty block or after the line cap dropped the fetched block.
- **Next Day keeps the strip on "paused"** for the tick this client asked for, so the
  button stays enabled and keeps keyboard focus. An intake window opened with no
  Next Day pending still shows "running" at once.
- **Line timestamps** are the client clock when the line was written, so filled and
  Older lines carry the time of the fetch.
- **Not built, by the handoff's "no new observability" rule:** default-currency
  roll-ups and mismatch highlighting of View D, a Reconnect shortcut (the TUI's
  `Ctrl+O` opens a file in a browser), focus moving to the Obligations list after a
  drill-through.

### Known limits

- Browsers allow six HTTP/1.1 connections per origin and each open page holds one SSE
  stream. A seventh page on the same server waits.
- Unread messages older than the window are not recovered by a page reload; the fill
  reads the last `N` ticks. The TUI has the same limit.
- Below about 1024×700 the list and the detail pane of a section can overlap. No
  viewport rule exists for the web client yet.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | No file under `engine/pipeline/`, `engine/agents/`, `engine/config/` or `engine/simulation/` changed. `engine/api/server.py` gains file-serving routes that read no engine state. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `engine/agents/pop.py` is unchanged. The client has no code that emits `Onboard`, `Load`, `Spend`, `Return` or `Withdraw`. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config or config model changed. The client authors no amount, count or rate. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Existing engine suites unchanged and green. Frontend tests assert the full set of requests the client sends: `GET /snapshot`, `GET /history/events`, SSE `/events`, `POST /control/{pause,resume,next_day,speed,reload_config,shutdown}`, `POST /command` with the six gate types, `POST /actions/{pay_now,hold,release_hold}`. Exit sends nothing; Reconnect sends reads only. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No event type, snapshot field or API response was added or changed. |

Results at delivery (2026-12-28, Node 22.24, Python 3.13):

- Frontend: `npm test` 416 passed in 16 files; `tsc -b` and `eslint .` clean;
  `npm run build` succeeds.
- Python without `tests/test_tui.py`: 599 passed, of which 81 are the new
  `tests/test_web_client_serving.py`.
- The served page was driven in headless Chromium against the running simulation
  server: connect order, run controls, pause pending and its cancel, Next Day by
  keyboard, Older / Live, obligation actions, gate commands, Exit / Reconnect and
  Reload, with no console error.
- `tests/test_tui.py`: 104 passed, 6 failed. The same six fail on a clean checkout of
  `main` (`44f9ccd`) in the same environment, also with no server running: the four
  `test_selectable_log_*` tests fail every time, and
  `test_h84_older_and_live_are_keyboard_reachable_and_the_run_strip_is_unchanged`
  (both sizes) fails in a full run of the file. `client/` and `tests/test_tui.py` are
  unchanged by this handoff, which forbids editing the TUI, so they are left as they
  are. Criterion 19 ("the existing Python test suite still passes") holds for
  everything this handoff could affect; the TUI failures need their own look.
- Review: each piece was reviewed against its criteria by an independent pass, and
  the whole delivery by a five-part audit whose findings were each verified before
  being fixed. Eleven defects were confirmed and fixed with tests. The audit also
  found that `client/tui.py` has the stale Older look-back mark that was fixed here
  (`_fetched_oldest_tick` is kept after the line cap drops the fetched block); the
  TUI was not changed.

---

## Money storage, third delivery-review fixes (handoff 92, ADR-0008 decisions 95–104)

**Handoff:** `docs/spec/92-money-storage-handoff.md`, criteria 16–36; ADR-0008 decisions
95–104; spec 31 `RetailPayment-Card-Prepaid`; spec 33 §Issuer-directed roots, §Available
balance and the approval rule, §Non-payment consequences; spec 40 §Money storage; spec 50
§Money storage (Validation order); spec 52 §Snapshot additions.
**Delivered:** 2026-12-30 on `main`. The delivery review did not accept `e13af62`; this
entry is the fix pass for it. The TUI-suite failures are left out by owner instruction.
Income, fee prices and load targets are unchanged; in the shipped world and the fixture
only one comment changed.
Where this entry and the entries below disagree, this one is current.

### What changed

- **No payment fails for good (decision 95).** An accepted `Withdraw` is never reversed.
  While `sd_withdraw_issuer_to_rail` is unpaid the payment is attempted on every tick,
  `settlement_funds` keeps the amount and the acceptance postings stay. The engine has no
  entry point that ends a payment.
- **A `Withdraw` covers its amount and its fees, or is rejected (decision 97).** A
  `Withdraw` is rejected with `INSUFFICIENT_BALANCE` when the holder's available balance
  is below the amount plus every fee the acceptance takes from the same `customer_funds`
  row. Nothing posts, accrues or moves, and the instrument forwards nothing. The amount is
  never cut: a `Withdraw` for more than the available balance is rejected whole, with or
  without a fee. The instrument compares the balance with the amount
  (`GenericProduct.covers_withdraw`); the executor completes the rule once the route is
  evaluated (`PipelineExecutor._refuse_uncovered_withdraw`). It prices the fees of the
  `Withdraw` exactly as the fee stage will (`_stage_fees`, which the stage itself now
  runs), emits nothing, and adds up the fees a posting rule takes from the holder's
  `customer_funds` ledger, over every visit of the instrument on the synchronous route.
- **A clearing may drive the ledger row below zero (decision 98).** The clearing posts
  the cleared amount whatever the row holds. Available balance is
  `max(0, row − open authorization holds)`, so a later `Spend`, `Withdraw` or `Load` is
  sized on zero, and a load credit refills the negative row first.
- **Snapshot `ledgers[]` is one entry per ledger row (decision 99).** Each entry carries
  `product_id`, `ledger_ref`, `holder_id` (null on a product-wide row), `path`,
  `currency`, `net_amount` and `posting_count`. `net_amount` is the row's opening amount
  plus postings in minus postings out, and is negative when the row is. The rows are read
  from the executor's ledger store (`LedgerBalanceStore.rows()`); the event accumulator no
  longer keeps ledger totals.
- **A recurring fixed penalty (decision 104)** already charged the same fixed amount on
  each recurrence date, and a penalty without `continue_while_unpaid` once per unpaid
  episode. Both are now pinned by a test. No code changed.

### Validation and config

- **`E_CUSTOMER_FUNDS_LEDGER_INVALID` (decision 96).** An instrument with a balance
  container whose profile has no `customer_funds` ledger, whose `customer_funds` path
  has no `{ctx.holder}`, or that has no posting triggered by `sd_load_rail_to_issuer`
  from `settlement_funds` to `customer_funds`. Every declaration of `customer_funds` in
  the profile is judged, so a second one without the holder does not slip through.
- **`E_INVOICE_PARTY_PRODUCT_INVALID` (decision 101).** A side of a fee or a settlement
  demand that names a product its vendor does not own, for a vendor with one product as
  with several. A creditor side of that kind was `E_CREDITOR_RECEIPT_MISSING` before.
- **`E_FEE_PAYER_MISSING` (decision 101).** A payable fee with no `payer_role` on a
  product that binds no role of that name. A non-payable statement may omit the payer.
- **`E_FEE_TRIGGER_UNKNOWN` (decision 102)** now also answers a posting or
  asset-transfer `trigger_id` that matches no intent, outgoing intent, fee or settlement
  demand, and a settlement-demand trigger that matches nothing (spec 50 §Money storage,
  Validation order). The older code `E_SETTLEMENT_DEMAND_TRIGGER_UNKNOWN`, which no
  chapter names, is retired. The three trigger checks (fee, demand, rule) share one set
  of known intents: authored intent ids, outgoing intent ids, and the Pop root ids and
  channel message ids the engine itself emits.
- **One code, in the order of spec 50 (decision 103).** The money-storage checks are one
  ordered list (`_MoneyStorageChecks.ORDER` in `engine/config/loader.py`); each check runs
  over the whole world before the next starts, so the first code of the order is
  reported whichever product, Pop or profile shows it. Four conditions moved to the
  loader so they sit at their place in the order: a claim side with both ends or
  neither (`E_CLAIM_SOURCE_INVALID`) and a negative opening claim row
  (`E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK`) left the Pydantic models; a context
  reference in a profile-level `custodian_role` and a custodian payment policy sourced
  from its deposit container left the profile loop. Party errors found on the static
  route walk are reported with those found from bindings.
- The World Builder answers with the loader's code for every new case; no file under
  `engine/world_builder/` changed.

### Retired (no flag, no fallback)

- `PipelineExecutor.payment_failed_for_good`, `_withdraw_postings`,
  `_reverse_withdraw_postings`, `_OpenPayable.failed_for_good` and the reversal postings.
- Partial acceptance of a `Withdraw` at the instrument.
- Ledger totals in `SnapshotAccumulator` (`LedgerTotal`, `ledger_totals`).
- `E_SETTLEMENT_DEMAND_TRIGGER_UNKNOWN`; the reporting order of decision 89.

### Readings where the chapters leave room

1. **The `Withdraw` rule is the table of spec 33 §Issuer-directed roots, read
   literally.** The ratio is `0` when available balance is below the requested amount
   plus the fees, also when there is no fee. The fees are priced on the quantity that
   would be accepted (the request, since the ratio is then `1`), with the rounding the
   fee stage uses.
2. **Which fees "the acceptance takes from the same row"** (decision 97): a fee accrued
   at the instrument in the acceptance tick (triggered by the `Withdraw`, by a
   synchronous leg the instrument forwards, or by another such fee) for which a posting
   rule of the instrument's profile has the holder's `customer_funds` ledger as its
   source. A fee posted from another ledger, a fee with no posting, a fee invoiced to
   the Pop, a fee of another product, and a fee keyed on a leg that is not forwarded are
   not counted.
3. **One decision per `Withdraw`.** When the synchronous route comes back to the
   instrument, the fees of every visit are added before the balance is compared.
4. **Which rows `ledgers[]` lists** (spec 52 §Snapshot additions): a row exists once a
   link's `opening_balance` opened it (also at `0`) or a posting moved it. A declared
   ledger nothing has touched is not listed, so `withdrawn_funds` is absent in a world
   that never withdraws.
5. **The `path` of a product-wide row whose pattern has a context placeholder** (the
   shipped fee-receivable ledgers, `[...][From-{ctx.instrument}]`): spec 52 keys the row
   `(product_id, ledger_ref)`, so it is one row; it carries the first path posted, and
   its totals are those of every expanded path.
6. **`posting_count` counts posting sides.** A posting from a row to the same row counts
   twice, as it did before this pass.
7. **Rule triggers** (decision 102). "Fee" is a fee of the same profile, because a stage
   prices only its own profile's fees; a fee id of another profile, a `penalty_fee_id`
   and the built-in `sd_mal_absorb` never fire a rule and are rejected. "Transaction
   intent" is an authored `transaction_intents[].intent_id` or `outgoing_intent_id` of
   any profile, or a Pop root id or channel message id: the run time hands those to the
   first product of a route whether or not a profile authors an entry for them. The
   fee-trigger and demand-trigger checks now accept the same ids; before this pass a fee
   on a root id that no profile authored was `E_FEE_TRIGGER_UNKNOWN`.
8. **A product nobody owns** on a side is `E_INVOICE_PARTY_PRODUCT_INVALID`. A side whose
   agent id is no vendor, Pop or `MAL` is judged by neither product rule: as creditor it
   stays `E_CREDITOR_RECEIPT_MISSING`, as payer or debtor it loads, as before.
9. **Where the order joins two codes** (spec 50, Validation order): of
   "`E_CLAIM_REF_INVALID` for a product's own claim refs, and `E_DEPOSIT_OPENING_INVALID`
   when a non-custodian authors the key", the claim-ref code is reported first; one
   custodian authoring the same opening row twice is reported right after. Within one
   code the first case in authored order is reported. `E_FEE_PAYER_MISSING` is judged per
   product that binds the profile.

### Still open

Each of these needs a line in a chapter; none is resolved in code.

1. **The customer-funds asset transfer of a clearing that drove the row below zero**
   (spec 33 §Available balance and the approval rule against §Invoice and settlement
   lifecycle: container balances are not negative and a transfer is all-or-nothing).
   When the holder's balance-container row cannot cover the cleared amount, the whole
   transfer fails `INSUFFICIENT_FUNDS` and is not retried: the ledger row is negative, the
   container row and its cash stay, and the settlement claim never receives the amount.
   This needs a fee that also moves the balance container, or the cent case below. No
   shipped world reaches it.
2. **Cent rounding across several clearings of one Pop**, as in the previous entry
   (Still open 4): the last transfer can fail for want of a cent.
3. **A `Withdraw`-rooted intent that arrives at the instrument later** (spec 33
   §Issuer-directed roots gives the ratio for the root; "products downstream of the
   instrument apply gates only"). An asynchronous leg of an accepted `Withdraw` that
   comes back to the instrument is judged by the `Withdraw` rule again and is rejected,
   because the amount has already left the ledger. No shipped route does this.
4. **A Pop that can never withdraw** (spec 31 Withdraw pass: the request is available
   balance × share; decision 97: the instrument does not reduce it). With
   `withdraws_per_month` 30 and any fee taken from the row, every `Withdraw` is rejected.
   No warning code covers such a world. No shipped profile takes a fee from the row.
5. **A world-authored opening amount for a product-wide ledger** (spec 52: "opens at `0`
   unless the world authors another opening amount"). No config field authors one.
6. **The validation order** (spec 50 §Money storage, Validation order; ADR-0008
   decision 103):
   - Decision 103 calls the order "the order the loader already uses, with three
     placements", and the paragraph says profile checks that already ran earlier keep
     their place. The paragraph's list gives each code one place. The list is followed:
     every condition of a listed code is checked at that code's place. That moved four
     conditions beyond the three placements: a claim side with both ends or neither
     (was a model error, reported first), a context reference in a profile-level
     `custodian_role`, a custodian payment policy sourced from its deposit container
     (both were profile-loop checks), and party errors found on a route walk (were
     reported after the channel-link checks).
   - The item "`E_CLAIM_REF_INVALID` when two holders declare the same `claim_ref` at
     one custodian" contradicts the paragraph's last sentence (uniqueness is per
     custodian and holder) and would reject the shipped world, where two cards each
     declare `settlement` and `fees` at one bank. The last sentence is followed.
   - The paragraph does not place `E_CLAIM_REF_INVALID` for one custodian authoring the
     same opening row twice (kept right after the non-custodian key check), does not
     order the two cases it puts before the list against each other, and does not say
     where a party code is reported when only a route walk resolves its side.
   - The paragraph names `E_FEE_TRIGGER_UNKNOWN` for a settlement-demand trigger;
     decision 102 and criterion 35 name posting and asset-transfer triggers only. The
     paragraph is followed.
7. **A side with no vendor that names a product** (decision 101 speaks of a product
   "its vendor" does not own). A side whose agent is an unknown id or a Pop, together
   with a real product, is judged by neither product rule: an unknown agent as creditor
   is `E_CREDITOR_RECEIPT_MISSING`, as payer or debtor it loads; a Pop with a product
   loads on every side.
8. **A payable fee with no payer in a profile no product binds** loads: the rule is
   judged per product that binds the profile, and the profile never runs.
9. **A settlement demand triggered by a fee of its own profile** is still
   `E_FEE_TRIGGER_UNKNOWN`, although the run time would accrue it. Spec 40 lists intent
   ids and earlier demand ids for a demand's `trigger_ids`.
10. **Web client Books** (spec 60: Books shows `holder_id`). The web table shows one row
   per `ledgers[]` entry and the holder only inside the path. It belongs to the
   `web-client` workstream; nothing under `frontend/` changed here.

Items 1, 2, 3, 5, 6 and 8 of the previous entry's list are ruled by decisions 95, 96,
97, 99, 101 and 102, and item 7 by decision 103.

### Tests and checks

- `tests/test_money_storage_delivery.py` (46 tests):
  - 23, decision 95: an unpaid payment to the rail is attempted on each of six ticks
    with the correspondent closed, nothing is posted back, and it is paid once on
    reopening; the engine has no `payment_failed_for_good`.
  - 23, decision 97: a `Withdraw` with a fee from the row is accepted at exact cover and
    rejected one step short, with no posting, accrual, demand, invoice or transfer; the
    same for a fee priced per withdrawal, a fee on the forwarded leg, a fee on a fee,
    and a route that returns to the instrument; the cover is judged on the row less
    open holds. Fees that do not come from the row need no cover (another ledger, no
    posting, invoiced to the Pop, credited to the row, an asynchronous leg, a leg that
    is not forwarded). A `Withdraw` for more than the available balance is rejected
    whole, also where the ledger row, the holds and the container row differ.
  - 32, 34, decision 98: a clearing drives the row below zero and still posts in full;
    available balance stays `0` for the instrument and the Pop; the snapshot shows the
    negative row with its holder; a later `Load` is sized on zero and refills the row.
  - 34, decision 99: `ledgers[]` on a card two Pops hold, before any tick and after
    three, per holder and product-wide, equal to the `state_snapshot` event.
  - 29, decision 104: a fixed penalty once per episode; a recurring fixed penalty the
    same amount on each recurrence date while the aggregate grows; a recurring step
    with both drivers.
  - Criteria 16–19, 21, 26, 28, 29 as before. Two tests of the retired reversal are
    deleted.
- `tests/test_money_storage_validation.py` (534 tests): criteria 33, 35 and 36 beside
  24, 25, 27 and 30. The order test reads the paragraph from spec 50, gives each of the
  25 places its code alone, and runs all 300 ordered pairs in both authoring orders on
  the default world. `tests/test_world_builder.py`: the builder answers with the
  loader's code for each new case. `tests/test_pipeline.py`: the demand-trigger test
  migrated to `E_FEE_TRIGGER_UNKNOWN`.
- `tests/test_event_history.py`: the ledger-totals test now checks one entry per row
  with the opening amount, every tick.
- **Reviews.** A read-only review of the run-time side (four lenses, each finding
  verified by a second reader) and a review of the load-time side (probes and 110
  mutants of the loader). Confirmed defects fixed in this pass: the fee cover counted a
  fee on a leg that is not forwarded, and was judged per visit when a route returned to
  the instrument; a second `customer_funds` declaration without the holder loaded; a
  rule on a root or message id no profile authors was rejected. Every surviving mutant
  the reviews reported is now killed by a test.
- **Regression:** `python -m pytest -q -p no:cacheprovider --ignore=tests/test_tui.py`:
  1518 passed, 1 skipped. `tests/test_tui.py`, outside this pass by owner instruction:
  109 passed, 4 failed (the four `test_selectable_log_*` cases that fail on a clean
  `main` in this container).
- **Default config through 2026-02-01:** funds-share sum `0.24113803024124408` (Alpha
  `0.1490`, Beta `0.0921`), inside the band `0.22`–`0.28` and the same as before this
  pass. No operator message and no failed transfer. Against the previous commit the
  default world's event stream is equal for 40 ticks apart from `ledgers[]` in the
  snapshots.
- All four shipped worlds load with the warnings they had.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The executor lost the reversal and gained a rejection rule for a `Withdraw` the Pop sent. It creates no root and sizes no request. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | The Pop still sizes `Withdraw` as available balance × share. The instrument accepts it whole or rejects it; it never changes the amount. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config key was added. The new load-time rules reject worlds; they add no behavior. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | The delivery tests drive the cases through Pop roots, or put a `Withdraw` to the vendor's Pop-facing entry point where a request larger than the Pop would send is needed. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No new event type. Reversal postings no longer exist. Snapshot `ledgers[]` gained `holder_id`. |

---

## Money storage, second delivery-review fixes (handoff 92, ADR-0008 decisions 83–94)

**Handoff:** `docs/spec/92-money-storage-handoff.md` (status "Fix pass implemented and
not accepted"), criteria 16–32; ADR-0008 decisions 83–94; ADR-0007 decision 19;
spec 31 `RetailPayment-Card-Prepaid` (the Holds bullets), §Non-payment consequences; spec 33 §Available balance and the approval
rule, §Non-payment consequences, §Money storage; spec 40 §Money storage; spec 50
§Money storage; spec 52 §Money storage.
**Delivered:** 2026-12-30 on `main`. The delivery review of 2026-12-29 did not accept
`1c46a11`; this entry is the fix pass for it. The TUI-suite failures are left out by owner
instruction. Income, fee prices and load targets are unchanged. Where this entry and the
entry below disagree, this one is current.

### What changed

- **The ledger decides the balance a holder can use (decisions 93, 94).** The engine
  now keeps a balance for every ledger row, `(product_id, ledger_ref, holder_id)`
  (`LedgerBalanceStore`, `PipelineExecutor.ledger_store`). Every posting moves its two
  rows by the posted amount in the tick its trigger fires, whatever the asset transfer
  of that trigger does. A ledger whose path has `{ctx.holder}` keeps one row per
  holder; the issuer's `customer_funds` is such a ledger. The link's `opening_balance`
  opens the holder's row. **Available balance is that row minus open authorization
  holds.** The container row is still what the transfer draws and what
  `instrument_balance` shows; it no longer decides what can be spent.
- **`Spend`.** An accepted clearing, and an accepted single-message `Spend`, post the
  amount from that Pop's `customer_funds` to `settlement_funds` in the acceptance tick,
  also while the correspondent cannot act and the asset transfer waits. A later `Spend`
  or `Withdraw` cannot use that amount. A dual-message authorization hold ends when the
  clearing is accepted.
- **`Withdraw`.** Acceptance posts that Pop's `customer_funds` to `settlement_funds` in
  its tick. When `sd_withdraw_issuer_to_rail` is `paid` the issuer posts the amount
  from `settlement_funds` to `withdrawn_funds`, a product-wide ledger that opens at
  `0`. A fee the `Withdraw` takes from the holder's customer funds leaves the row when
  the fee is taken. A payment that fails and is retried reverses nothing.
- **No pending-debit hold.** The holds of decision 71 are removed: no clearing,
  single-message `Spend` or `Withdraw` places one. `held_amount` is open authorization
  holds only, so it is `0` on a base-class instrument.
- **A payment to the rail that fails for good.** `PipelineExecutor.payment_failed_for_good(invoice_id)`
  marks the payable so that autopay does not attempt it again and posts every posting
  the `Withdraw` took out of the holder's `customer_funds` row (the accepted amount and
  its fees) back to it, as `posting_entry_event`s with id `<posting id>_reversal` and
  the two ends swapped. **No rule of this delivery calls it** (see **Still open** 1).
- **Posting rules on a settlement demand.** A posting rule whose `trigger_id` is a
  settlement demand id runs when that demand is `paid`, in the context of the chain
  that accrued it, like the asset-transfer rules and follow-up demands of Stage 5.
- **Same-vendor demands are not netted (decision 87).** A settlement demand whose
  creditor and debtor are the same vendor is invoiced and paid for its own amount, one
  invoice per accrued demand, as with `netting` false, even when `netting` is true.
- **Non-payment per debtor product (decision 88, ADR-0007 decision 19).** When the
  debtor is a vendor, the unpaid aggregate, the episode, the penalty invoice and
  sequence `disable_tx` are per debtor product. The gate on the creditor product is
  closed for `(debtor vendor, debtor product)`: that product's intents are refused with
  `COUNTERPARTY_TX_DISABLED`, another product of the vendor goes on. Paying that
  product's aggregate lifts it. A fixed penalty is one invoice per unpaid episode of
  that product. Operator `DisableTx` / `EnableTx` still name a vendor or a Pop;
  `EnableTx` lifts every closure for that vendor. A Pop debtor is unchanged.
- **Invoice parties (decision 86 at run time).** A vendor side settles through the
  product its role names, or through the vendor's one product. The fallbacks of the
  previous pass (the accruing product, the chain's instrument, products in id order)
  are removed. A role bound `{ product_id }` names the party through the product's
  owner, for fees as for demands; a role bound `{ local: true }` is the product that
  accrues the item and its vendor. The products are resolved when the fee accrues, so
  `fee_accrual_event` and the invoice name the same product on each side. A Pop or
  `MAL` side of a fee carries no product (it carried the accruing product before, and
  two Pops owed the same fee then shared one invoice id and one of them went unpaid).
- **A payable whose payer has no payer-side mapping** (spec 40 §Payment action
  binding) is now reported by the settlement pass: `missing_container_mapping`, once
  per invoice, and the item stays unpaid. Before, it was skipped in silence unless the
  operator sent `pay_now`.
- **Unchanged and verified:** the serial on every asset-transfer id, a lone transfer
  included (criterion 26, spec 52); the missing receipt reported
  before a closed payer custodian (criterion 31, decision 92); the counterparty of an
  issuer's claim at the custodian (72); the wire names of decision 73; the cycle rule
  keyed by demand id and chain (79); `cash_share` `1` (80); no receipt by name (81).

### Validation and config

- **`E_HOLDER_CONTAINER_INVALID` (decision 84).** An instrument with no
  `balance_container_ref` whose profile declares a `{ctx.holder}` container is
  rejected. `W_INSTRUMENT_NO_BALANCE_CONTAINER` remains for an instrument whose profile
  declares none.
- **`E_CREDITOR_RECEIPT_MISSING` (decision 85).** A product that can issue a fee or a
  settlement demand needs a receipt for that category on the creditor product: a
  claim (`fee_claim_ref` / `settlement_claim_ref`) or a payment policy for the
  category. A Pop and `MAL` are not judged. Sides that are context references are
  judged on the static route walk.
- **`E_INVOICE_PARTY_PRODUCT_MISSING` (decision 86).** A side of a fee or a demand that
  names only a vendor owning more than one product is rejected.
- **Reporting order (decision 89)** as spec 50 states it; pinned by tests.
- **`E_CLAIM_OPENING_CURRENCY_INVALID` (decision 90)** also when a
  `deposit_opening_balances[]` row exists and the world has no `money` section.
- **`E_DEPOSIT_OPENING_INVALID` (decision 91)** for an authored
  `deposit_opening_balances` on a product that is not a custodian, an empty list
  included. Normalize writes the key on custodians only.
- **Static route walk.** The `Load` and `Withdraw` walks follow the settlement demands
  of the chain, so a posting or transfer triggered by `sd_load_pop_to_rail`,
  `sd_load_rail_to_issuer` or `sd_withdraw_issuer_to_rail` has its references resolved
  at load.
- **Shipped configs.** The issuer profile of `configs/prototype_v3_runtime_example.yaml`
  and of `tests/fixtures/v3_pipeline_full.yaml`: the `customer_funds` ledger path ends
  with `[{ctx.holder}]`; a new ledger `withdrawn_funds`; new posting rules on
  `sd_load_rail_to_issuer` (`settlement_funds` to `customer_funds`), `Withdraw`
  (`customer_funds` to `settlement_funds`) and `sd_withdraw_issuer_to_rail`
  (`settlement_funds` to `withdrawn_funds`). Nothing else in them changed.

### Retired (no flag, no fallback)

- The pending-debit hold and everything that placed, reduced or ended it.
- A vendor side settled through the accruing product, the chain's instrument or the
  vendor's products in id order.
- Netting between two products of one vendor.
- The non-payment aggregate, penalty and sequence gate per debtor vendor.
- The lenient loads: a holder container on an instrument with no balance container, a
  creditor with no receipt, an empty `deposit_opening_balances` on a non-custodian, an
  opening row with no `money` section.

### Readings where the chapters leave room

1. **The ledger moves by the posted amount**, the amount `posting_entry_event` carries
   (rounded to `amount_scale_dp`), so a holder's ledger row equals the container row
   whenever every transfer has executed.
2. **Which postings a failed-for-good `Withdraw` returns** (spec 33 §Available balance
   and the approval rule): the postings its acceptance took out of that holder's
   `customer_funds` row at the instrument, the amount and each fee, each back to where
   it came from. Postings of the same `Withdraw` between other ledgers stay.
3. **Same-vendor demands are invoiced per accrued demand** (spec 40: "invoiced and paid
   for its own amount"), the same shape as a demand with `netting` false, not one
   invoice per demand id and day.
4. **A recurring penalty with a fixed amount** (`continue_while_unpaid`) charges the
   authored amount on each recurrence. "Once per unpaid episode" is read against "once
   per invoice", not against an authored recurrence.
5. **`disabled_counterparties` and the warning.** The snapshot list still carries
   counterparty ids, so a closure for one product shows the vendor's id, the same as an
   operator `DisableTx`. `non_payment_warning` now also carries `debtor_product_id`
   (null for a Pop) beside the `debtor_agent_id` it already had. Spec 52 was not
   revised for ADR-0007 decision 19.
6. **A sequence `disable_tx` whose debtor product is not the instrument of the
   intent.** The gate is closed for the product the overdue invoices name (spec 31
   §Non-payment consequences), and a routed intent is checked with its instrument. A
   contract whose debtor product is never an instrument therefore refuses nothing.
7. **What names a product on a side** (spec 50 `E_INVOICE_PARTY_PRODUCT_MISSING`): a
   role resolving to a product (`{ product_id }`, `local`, `ctx.instrument`,
   `ctx.origin`, `ctx.upstream`), for every side. The fee beneficiary names its product
   through `beneficiary_product_role`, or through `beneficiary_role` itself when that
   resolves to a product. Spec 40 (§pipeline, and §Intent of
   `beneficiary_product_role`) still says `beneficiary_product_role` is required when
   the beneficiary vendor owns more than one product, which is stricter than decision
   86 and the spec 50 row; the loader and the run time follow the decision.
8. **What "can issue" means** (spec 50 `E_CREDITOR_RECEIPT_MISSING`): every fee and
   demand of a profile a product binds, triggered on a walked route or not, in any
   schema version; `non_payable_statement` fees included; a demand with a `penalty`
   step also needs a `fee` receipt. The creditor product is found as a payment finds
   it: the named product when the creditor vendor owns it, else that vendor's one
   product. A creditor side that names a product its vendor does not own, or an agent
   that is no vendor, Pop or `MAL` of the world, has nowhere to receive and is
   `E_CREDITOR_RECEIPT_MISSING`.
9. **Criterion 31 after decision 85.** A creditor with no receipt no longer loads, so
   the run-time order of decision 92 is tested by taking the policy out of the loaded
   config.

### Still open

Each of these needs a line in a chapter; none is resolved in code.

1. **Nothing ends a payment for good** (spec 33 §Available balance and the approval
   rule; ADR-0008 decision 94; handoff 92 criterion 23). The chapter requires the
   reversal "when that payment fails for good and will not be attempted again", and
   says in the same paragraph that this delivery retries every unpaid due payable on
   the next tick. No chapter names the event that makes a payment terminal. The
   reversal is implemented and tested through `payment_failed_for_good`; no engine rule
   calls it. The ruling should also say, for an invoice that failed for good: whether
   it leaves the overdue aggregate of a non-payment sequence, `obligations[]` and a
   Pop's reserved own funds; what an operator `pay_now` on it answers (today it is
   accepted and then not acted on); and whether an asset transfer the `Withdraw` fee
   already made, or has waiting, is undone with the fee posting.
2. **An issuer profile that does not keep `customer_funds` per holder** (spec 40
   §Money storage says the path contains `{ctx.holder}`; spec 50 names no code). Such a
   world loads. The instrument reads a row no posting moves: it stays at the opening
   balance, and a load never raises it. The same holds for a profile with no posting
   on `sd_load_rail_to_issuer`.
3. **A fee taken from customer funds on top of a full `Withdraw`** (spec 33
   §Issuer-directed roots: the ratio is `min(1, available / requested)`). The fee is
   not counted at approval, so a `Withdraw` of the whole available balance with such a
   fee leaves the ledger row below zero by the fee, and the later debit of the
   principal meets a short container row. No shipped profile takes a fee from the row.
4. **Cent rounding across several clearings of one Pop** (`CLAUDE.md` numeric typing
   contract: holds keep float precision; spec 33: a clearing is not checked against
   the balance). Three
   authorizations of 50.075, 30.045 and 20.03 hold 100.15 in all; their clearings post
   and transfer 50.08, 30.05 and 20.03. The ledger row ends at -0.01 and the last
   transfer fails for want of a cent. The cause predates this pass; the default world
   does not reach it, because share of wallet never asks for a whole card balance.
5. **`ledgers[]` in the snapshot** (spec 52: one entry per `(product_id, ledger_ref)`).
   For the per-holder `customer_funds` it is one entry, labelled with the path of the
   first holder posted, whose net is every holder's postings together and does not
   include the opening rows. The holder's row is on the wire only as
   `available_balance + held_amount` of the Pop link.
6. **Unknown posting triggers.** Spec 50 calls a settlement demand id a known trigger
   and names no code for a posting `trigger_id` that matches nothing. Such a posting
   loads and never fires.
7. **Codes the reporting order does not reach** (spec 50 §Money storage, Validation
   order; decision 89 names pairs, not these):
   - `E_HOLDER_CONTAINER_INVALID` is reported before `E_CUSTODIAN_INVALID` when an
     instrument has both a holder container it may not have and a
     `correspondent_product` of another class.
   - A row with a negative `opening_amount` and a wrong currency reports the older
     `E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK`, raised by the model before the loader.
   - `deposit_opening_balances: null` on a non-custodian is `E_CONFIG_INVALID` (not a
     list), not `E_DEPOSIT_OPENING_INVALID`.
8. **A payer or debtor side that names a product its vendor does not own** loads. A
   vendor with one product pays through that product, as on the creditor side. A
   vendor with more than one has no source: the invoice stays unpaid and is reported
   `missing_container_mapping`. Spec 50 names no load-time code for it. The same
   holds for a fee with no payer at all (no `payer_role` and no binding of that name):
   it loads and its payable invoice has an empty debtor.

### Tests and checks

- `tests/test_money_storage_delivery.py`:
  - 16, 32: a cleared `Spend` and a single-message `Spend` leave the ledger while the
    correspondent is closed, the container row waits, a later `Spend` or `Withdraw`
    cannot use the amount, and each waiting transfer runs once on reopening; the
    ledger is per holder on a two-Pop card and follows the container row; the same on
    the default world; a base-class instrument reads the ledger.
  - 23: an accepted `Withdraw` leaves the ledger in its tick and is posted to
    `withdrawn_funds` when the rail is paid; its fee leaves the row when taken; a
    retried payment reverses nothing; a payment declared failed for good inside a tick
    returns the amount and the fee, the stream and `ledgers[]` carry the reversals, and
    the invoice is not attempted again; of two waiting `Withdraw`s only the one
    declared failed returns, and the other is paid later. The default world with
    withdrawals turned on posts both steps and keeps the ledger rows with the
    container rows. A posting rule that is alone on a demand id in its profile runs
    when the demand is paid.
  - 17, 18, 19: as before. 26: the serial is on a lone transfer too.
  - 21: two cards of one vendor, with products named on every side, are invoiced and
    pay per card; a side bound to a product or to `local` names its vendor and product;
    two cards that each charge the Pop the same fee are invoiced apart and each is
    paid to its own fee claim. A payer with no mapping for the category is reported
    once per invoice and stays unpaid.
  - 28: purchases and refunds net between two vendors and are invoiced apart when the
    scheme and the issuer are one vendor.
  - 29: with two cards of one vendor, only the late card is warned, charged once and
    stopped at the processor; the other card goes on; paying reopens it; a later
    episode is charged once more; operator `DisableTx` stops both. A step with
    `overdue_amount` fires on each card's own overdue invoices. With the custodian as
    creditor, its sequence refuses the late card's claim movements and not the other
    card's, the overdue fee passes the closed gate, and `EnableTx` naming the vendor
    lifts a closure made for one product.
- `tests/test_money_storage_validation.py` (new): criteria 24, 25, 27, 30, the order of
  decision 89, and the demand-triggered postings on the static walk.
- `tests/test_money_storage.py`: criterion 31 (missing receipt and a closed payer
  custodian), criterion 22, and the cases migrated to named products and to worlds
  that pass the new rules. `tests/test_world_builder.py`: the builder answers with the
  loader's code for the four codes of decisions 84, 85, 86 and 91.
- Three tests of the previous pass are deleted with the readings they pinned (a fee to
  a vendor named by agent only; a fee payer named by agent only; netting between two
  products of one vendor). The hold tests are rewritten as ledger tests.
- **Regression:** `python -m pytest -q -p no:cacheprovider --ignore=tests/test_tui.py`:
  1031 passed, 1 skipped. `tests/test_tui.py` is outside this pass by owner instruction.
- **Default config through 2026-02-01:** funds-share sum `0.24113803024124408` (Alpha
  `0.1490`, Beta `0.0921`), inside the band `0.22`–`0.28` and the same as before this
  pass. No operator message and no failed transfer. Against the previous commit the
  default world's `tick_committed` totals are equal for 40 ticks; the only added events
  are the load-credit postings.
- All four shipped worlds load; World Builder validates, normalizes and analyzes both
  pipeline worlds.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The executor gained ledger rows and lost the hold bookkeeping. It creates no root and sizes no request. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | The Pop still emits the five roots. The ledger row only sets the available balance the instrument adjudicates against and the Pop sizes `Withdraw` from. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | The config change is a ledger path, a ledger and three posting rules on the issuer profile: bookkeeping, not demand. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | The delivery tests drive every case through Pop roots; the one direct engine call is `payment_failed_for_good`, which emits postings only. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No new event type. `non_payment_warning` gained `debtor_product_id`; reversal postings are `posting_entry_event`s. |

---

## Money storage, delivery-review fixes (handoff 92, ADR-0008 decisions 71–81)

**Handoff:** `docs/spec/92-money-storage-handoff.md` (status "Ready for the
delivery-review fixes"), criteria 16–22; ADR-0008 decisions 71–81; spec 31 §Holds,
§Non-payment consequences; spec 33 §Money storage; spec 40 §Money storage, §Lifecycle
date semantics; spec 50; spec 52 §Money storage.
**Delivered:** 2026-12-29 on `main`. The delivery review of 2026-12-28 did not accept
`7091103`; this entry is the fix pass. The TUI-suite failures are left out of it by
owner instruction. Income, fee prices and load targets are unchanged.

### What changed

- **Holds until the customer-funds debit (decision 71).** An accepted `Spend` that
  moves money (a clearing, or a single-message financial) and an accepted `Withdraw`
  now stay held against the Pop's available balance at the instrument until their
  customer-funds debit executes or is terminally rejected. The clearing replaces the
  authorization hold with a hold of the cleared amount; a `Withdraw` adds its accepted
  amount. A debit a custodian refuses is not a terminal rejection: the transfer waits
  and the hold stays. So a balance whose debit waits for a closed correspondent can no
  longer be spent or withdrawn a second time. The holds are product state on
  `GenericProduct` (any instrument with a balance container), per Pop and per
  instruction, and are part of `held_amount` in the snapshot, which a base-class
  instrument now reports too.
- **Counterparty of an issuer's claim (decision 72).** On a custodian, the gate reads
  the issuer **vendor** for a product's claim and the Pop for a Pop's claim. The
  instrument's `product_id` keys the row and is no longer a counterparty.
- **Asset-transfer ids (decision 74).** `xfer_<owning product_id>_<trigger>_<tick>[_<pop>]_<serial>`.
  The serial starts at `1` each tick and counts the transfers of that product, trigger
  and Pop in emission order. Two issuers on one profile, and several needs cleared for
  one Pop in one tick, no longer share an id, so `backing_of_transfer_id` names exactly
  one transfer. A waiting transfer keeps the id it was refused with.
- **Invoices per product (decision 77).** The fee grouping key and the netted
  settlement-demand grouping key carry the product of each vendor side, and so do the
  invoice ids (`inv_<fee>_<date>_<creditor product>_<payer product>_…`,
  `inv_sd_<profile>_<product a>_vs_<product b>_<date>`). Two instruments of one vendor
  are invoiced apart, their demands do not net together, and each invoice is paid from,
  and to, the product it names.
- **Claim refs as objects, bound custodian roles, new codes, `cash_share` 1, receipt
  fallback (decisions 75, 76, 78, 80, 81).** See **Validation and config** below.
- **Unchanged and verified:** the wire names of decision 73 (per-end
  `source_holder_id` / `source_claim_ref` / `destination_holder_id` /
  `destination_claim_ref`; `transfer_ids` naming the claim transfer, then `pop_cash`;
  backing cash as its own event with `backing_of_transfer_id`, outside `transfer_ids`)
  and the cycle rule of decision 79 (demand id together with the chain: root kind, Pop,
  instrument, tick and need). The code of the cycle rule is unchanged; tests cover its
  tick and Pop components (see **Tests and checks**).

### Validation and config

- **Claim refs are objects (decision 76).** `settlement_claim_ref` and `fee_claim_ref`
  are `{custodian_role, claim_ref}` and must equal an entry of the product's
  `claims[]`. A bare string, a list, a number, a missing key or an unknown pair is
  `E_CLAIM_REF_INVALID`. The bare-string form is retired with no fallback. The two
  issuers of the default config and the issuer of the fixture are migrated.
- **`custodian_role` is a bound role (decision 75).** A context reference (`ctx.…`, or
  `load_payer`) in `claims[].custodian_role`, `source_claim`, `destination_claim`,
  `settlement_claim_ref`, `fee_claim_ref` or `ledger_value_container_map[]` is
  `E_PIPELINE_CONTEXT_REF_INVALID`, also in a profile no product binds.
- **New codes (decision 78), exactly as written.**
  - `E_HOLDER_CONTAINER_INVALID`: a `{ctx.holder}` container on a product that is
    neither a custodian nor an instrument, or a second holder container beside an
    instrument's balance container.
  - `E_CLAIM_CUSTODIAN_INVALID`: `claims[].custodian_role` is unbound, or bound to a
    missing product, to an agent only, or to a product that is not a
    `CustodianProduct` (was `E_CLAIM_REF_INVALID`).
  - `E_CLAIM_OPENING_CURRENCY_INVALID`: a `deposit_opening_balances[]` row with no
    `currency`, a value that is not an ISO code, or a currency other than
    `money.default_currency`. A Pop's row reports this code too.
  - `E_DEPOSIT_OPENING_INVALID`: rows on a product that is not a custodian, or nested
    under `pipeline_role_bindings` (was `E_CONFIG_INVALID`).
- **`cash_share` 1 (decision 80).** A banked Pop that keeps everything as cash and
  still has a custodian opening row for its `(pop_id, claim_ref)` is
  `E_POP_CLAIM_OPENING_INVALID`, at any amount, zero included.
- **No receipt by name (decision 81).** The fallback that credited the first container
  whose ref contains `settlement` is removed, and with it the symbolic
  `external_payments_received` destination. A creditor product with no claim and no
  payment policy for the invoice category has no receipt: the payment is not made,
  nothing is drawn, every attempt emits its failed `settlement_resolution_event`, and
  `missing_container_mapping` is reported under the message rules of handoff 88. The
  receipt is looked for before any gate. The scheme, processor and funding-rail
  profiles of the default config and of the fixture gained a `fee` entry in
  `settlement_payment_policies` naming the container the fallback used to credit, so
  every shipped fee lands where it did.
- **World Builder.** validate, normalize and analyze answer with the loader's code for
  each case above; analyze reports a malformed claim ref on the product node and does
  not raise.

### Retired (no flag, no fallback)

- The bare-string `settlement_claim_ref` / `fee_claim_ref`.
- Context references in `custodian_role`.
- The settlement-name receipt fallback and the symbolic external destination.
- The instrument `product_id` as a counterparty at the custodian gate.
- The asset-transfer id `xfer_<profile>_<trigger>_<tick>[_<pop>]` and the invoice ids
  without products.

### Readings where the chapters leave room

*Superseded in part by decisions 83–94 (entry above): readings 1 and 2 (the hold is
retired), 4 (decision 86), 5 (decision 87), 6 (decision 88), 7 (decision 84), 9
(decision 90), 10 (decision 91) and 11 (decision 85) no longer describe the engine.*

1. **Which debit is "the customer-funds debit"** (spec 31 §Holds). It is an asset
   transfer that draws the Pop's row of the instrument's `balance_container_ref` for
   the amount of the held instruction itself: the amount of an intent of its chain, or
   of a settlement demand that follows from one, in any profile. A rule that takes a
   fee from the row (`amount_basis: fee_amount`, or a fee id as trigger) is not that
   debit and neither places nor ends a hold. A hold is placed only when the
   instrument's profile authors such a debit on a trigger the accepted intent can lead
   to. An instruction with nothing left outstanding at the end of the settlement pass
   (no waiting transfer, no demand of its chain still to be invoiced or paid) has its
   hold ended there, so a profile that never debits the row cannot hold money for good.
   An unpaid or operator-held settlement-demand invoice of the chain keeps the hold
   (a fee invoice carries no chain and keeps none).
2. **How much of a hold a debit ends.** A debit that executes, or fails for good, ends
   its own amount of the instruction's hold (a remainder under half an amount unit goes
   with it), so an instruction debited by two rules stays held for the part not yet
   debited. While a debit waits, the hold is at least the amount its transfer will
   draw, as rounded for the transfer. **The hold is the accepted amount only** (spec 31
   §Holds, spec 33 §Available balance and the approval rule). A fee a profile takes
   from the same row on top of that amount is not held, so with a large fee a later
   debit of the principal can meet a short row. No shipped profile takes a fee from the
   row. If such a fee should be held too, the chapters need to say so.
   **A debit with a later value date** (spec 33: a transfer is applied to balances on
   its resolved value date): the hold ends when the transfer is emitted `executed`,
   while the row falls only on the value date, so the same money can be approved again
   in between. This was already so for the authorization hold before this pass, and
   every shipped issuer rule is `same_day`. Spec 31 §Holds and spec 33 §Available
   balance do not say whether "executes" means scheduled or applied.
3. **The serial is always present** (spec 52: "when the same product, trigger, tick
   and Pop can emit more than one transfer"). Whether a rule can fire twice in a tick
   is not decidable from the profile alone (several needs and channels, a chain settled
   late, two rules on one trigger), so every asset-transfer id carries it.
4. **The product of a vendor side named by agent only** (spec 40: "when that side is a
   vendor product"). It is the product the role names; else the product that accrued
   the item, when that vendor owns it; else the chain's instrument, when that vendor
   owns it; else the vendor's only product. When none of these names one, the invoice
   carries no product for that side, and the side settles as before: through the
   vendor's products in id order, the first that has a receipt or a payment policy for
   the category. A fee is never labelled with a creditor product its beneficiary does
   not own.
5. **The netting direction between two products of one vendor** (spec 40
   §Refund/purchase netting direction rule fixes the sign by agent id). When both sides
   are one vendor the sign is fixed by product id, so that card's purchases and refunds
   net into one invoice.
6. **Non-payment when one debtor vendor has several products** (spec 33 §Non-payment
   consequences: the aggregate is "for one creditor product and one debtor"; "a product
   debtor pays it with the fee payment policy"). ADR-0007 is unchanged here, as the
   handoff requires: the debtor of the aggregate is the vendor, so the overdue invoices
   of its two cards add up, the penalty is one invoice paid by the product of the oldest
   overdue invoice, and `disable_tx` closes the gate for the vendor, both cards
   included. With invoices per product this needs a ruling: is the aggregate, the
   penalty and the gate per debtor vendor or per debtor product.

7. **`E_HOLDER_CONTAINER_INVALID` and an instrument with no `balance_container_ref`**
   (spec 50, the row of that code, against the row of
   `W_INSTRUMENT_NO_BALANCE_CONTAINER`). An instrument that names no balance container,
   on a profile that declares a `{ctx.holder}` container, still loads with the warning:
   it holds no balances, a `Load` is rejected `NO_BALANCE_CONTAINER`, and
   `E_OPENING_BALANCE_WITHOUT_CONTAINER` keeps its meaning. Read to the letter, the
   new row would make that shape an error and retire those three Stage 3 contracts for
   any profile with a holder container. The check is per product, so a profile no
   product binds is not judged either. This needs a ruling.
8. **Order of the money-storage checks** (spec 50 fixes only that
   `E_CORRESPONDENT_UNBOUND` is reported when `E_CLAIM_REF_INVALID` also holds). A
   `correspondent_product` of another class stays `E_CUSTODIAN_INVALID`. A Pop row
   wrong in both amount and currency reports the currency.
9. **`E_CLAIM_OPENING_CURRENCY_INVALID` with no `money` section**: any ISO code is
   accepted, since there is no default to compare with.
10. **An empty `deposit_opening_balances: []` on a product that is not a custodian**
   (spec 40 §Money storage: the array "is allowed only on a `CustodianProduct`") loads:
   it authors no row, and normalize writes the empty default on every product.
11. **A creditor with no receipt is found only at run time, and its debtor is then
   treated as a non-payer** (spec 50 §Money storage validation set has no code or
   warning for a fee or settlement-demand contract whose creditor product has no claim
   and no payment policy for that category; spec 33 §Non-payment consequences counts
   every unpaid due invoice in the overdue aggregate). Such a world loads. Its invoices
   stay unpaid with `missing_container_mapping`, addressed to the payer, and a
   non-payment sequence on that contract then runs against a debtor that holds the
   money: warning, penalty, `disable_tx`. The shipped worlds are not affected: every
   creditor there has a receipt. Both chapters need a ruling; ADR-0007's aggregate rule
   is outside what this handoff may change.
12. **A missing receipt and a closed payer custodian at once** (spec 40 §Money
   storage): the missing receipt is reported, and the payment is not marked as waiting
   on a gate.

### Tests and checks

- `tests/test_money_storage_delivery.py` (new) covers criteria 16–19 and 21:
  - 16: a cleared `Spend` and an accepted `Withdraw` stay held while the correspondent
    is closed, a later `Spend` or `Withdraw` cannot use the amount, each waiting debit
    executes once on reopening, a terminally rejected debit ends its hold, and with the
    correspondent open no such hold outlives its tick. Also: the hold of a
    single-message `Spend`; a fee taken from the row does not end the hold of the
    `Withdraw`; a profile with no debit of the row places no hold, and a hold with
    nothing behind it ends with the pass; a waiting debit keeps its hold when no
    invoice of the chain is open; a demand not yet invoiced keeps the hold of its
    `Withdraw`; a base-class `GenericProduct` instrument holds and reports
    `held_amount`.
  - 17: `DisableTx` on the correspondent naming the issuer vendor refuses the issuer's
    claim movements (a payment credit and an asset-transfer end) and leaves the Pop's
    claim alone; `EnableTx` lifts it; the instrument's `product_id` is not a counterparty.
    Also the paying side: the issuer's payment of the rail out of its settlement claim
    is refused, the claim and the Pop's cash stay, and the invoice is paid after
    `EnableTx`.
  - 18: on the default config, every payment the Pop's claim covers leaves `pop_cash`
    unchanged, checked at each payment and again on the wire through `transfer_ids`.
  - 19: on the default config, every transfer event has its own id, the ids follow the
    form above with serials in emission order, and each backing-cash event names
    exactly one transfer. On the two-Pop fixture the serial counts per Pop.
  - 21: one vendor with two cards gets one fee invoice and one netted settlement
    invoice per card, each paid from that card's own claim. Also: a fee to a vendor
    named by agent only, with two products, carries no creditor product and is paid to
    the one that receives fees; purchases and refunds net into one invoice when scheme
    and issuer are one vendor; a fee whose payer is named by agent only is invoiced
    per card and paid from each card's own fee claim.
  - Decision 79: the same demand id of two Pops, paid in different rounds of one pass,
    raises no cycle warning (the Pop component of the chain). The tick component is
    covered by the backlog test of criterion 22. The need, instrument and root-kind
    components have no test of their own.
- `tests/test_money_storage.py` covers criterion 20 (claim-ref objects in both shipped
  worlds; a context reference in every `custodian_role` position) and criterion 22 (a
  `cash_share` `1` Pop with a custodian row; a creditor with no receipt, banked and
  unbanked; the backlog of a reopened correspondent raises no cycle warning), and the
  exact code of every new and changed validation case.
- `tests/test_world_builder.py`: the builder returns the loader's code for each new
  case and analyzes both migrated worlds.
- Existing tests were migrated to the object form of the claim refs.
- **Regression:** `python -m pytest -q -p no:cacheprovider --ignore=tests/test_tui.py`:
  945 passed, 1 skipped. `tests/test_tui.py` is outside this pass by owner instruction; run
  alone it shows only its known failures in the cloud container (the four
  `test_selectable_log_*` tests on every run, and on some runs
  `test_h84_older_and_live_…` and `test_h90_world_summary_and_controls_sub_tabs`).
- **Default config through 2026-02-01:** funds-share sum `0.2411` (Alpha `0.1490`, Beta
  `0.0921`), inside the band `0.22`–`0.28` and the same as before this pass. No operator
  message, no failed transfer, no unpaid resolution.
- All four shipped worlds load; the two `invalid_*` configs fail with their own codes.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The executor gained hold bookkeeping, a transfer serial and product-scoped invoice keys. It creates no root and sizes no request. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | The Pop still emits the five roots. A hold only lowers the available balance the instrument adjudicates against and the Pop sizes `Withdraw` from. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | The only config change is the shape of `settlement_claim_ref` / `fee_claim_ref` and receipt policies on creditor profiles: storage, not demand. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_money_storage_delivery.py` drives every case through Pop roots; the waiting debits are the same rule firing for the same intent. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No new event type and no new field. Transfer and invoice ids changed form only. |

---

## Money storage, ADR-0008 (handoff 92)

Money is now either cash a holder keeps, or a claim on a custodian. The Pop
vault `pop_own_funds` and the issuer vaults `settlement_funds_container` and
`own_funds_container` are retired in place, with no schema gate. Every shipped
config, the pipeline fixture and the tests are migrated.

The first implementation was reviewed before it was pushed. The owner then
ruled on the points the specs left open (ADR-0008 decisions 58–70, 2026-12-28,
with a second clarification the same day) and added criterion 15 to the
handoff. This delivery applies those rulings and fixes the defects the review
found. The points that are still not settled by
the specs are listed at the end under **Still open**.

**Contract**

- **`CustodianProduct`** is a new product class. Its profile declares one cash
  container and exactly one `{ctx.holder}` deposit container, under names it
  chooses. A claim is a row of the deposit container keyed
  `(custodian_product_id, holder_id, claim_ref)`. Opening rows are authored on
  the custodian product in `deposit_opening_balances[]`, beside
  `pipeline_role_bindings` (decision 70); the list nested under the bindings
  is no longer read.
- **The Pop** holds cash-in-hand (`pop_cash`, built in) and, when
  `own_funds.custodian_product` is set, a claim there (`claim_ref`, default
  `own_funds`). `cash_share` splits the opening amount and each day's income.
  `own_funds` is the sum. A payment from own funds draws the claim first, then
  cash, all or nothing across the two. The claim leg is
  `min(claim, amount due)` in float precision and cash gives the rest
  (decision 58). A banked Pop with `cash_share` below `1` opens with the row
  the custodian authors for `(pop_id, claim_ref)`, which must equal the
  non-cash share of `opening_amount × pop_count` (decision 64).
- **The issuer** binds `correspondent_product`, declares `claims[]`,
  `settlement_claim_ref` and `fee_claim_ref`, and its policies and
  asset-transfer rules name claim ends with `source_claim` /
  `destination_claim` `{custodian_role, claim_ref}`. The cash behind customer
  balances stays at the issuer in `customer_funds_cash_container`.
  `E_OPENING_CASH_SHORT` now compares that container's opening amount with the
  links' opening balances.
- **Banked `Load`.** The root is addressed to the Pop's custodian, which
  forwards `Load-Funding` to the instrument's funding rail. The debtor
  `load_payer` resolves to the custodian for such a load and to the Pop
  otherwise, so one rail serves both. The demand is paid from that Pop's own
  funds and reserves them while unpaid. On the rail, the counterparty of
  `Load` and of `Load-Funding` is the Pop (decision 59), so `DisableTx` on
  the rail for a Pop stops its banked Load too.
- **A custodian that cannot act** (closed, not operational, or with the
  holder disabled) refuses every movement of a claim it holds: a payment
  from it, a credit to it, and either end of an asset-transfer rule
  (decision 63). Nothing moves. A payment stays unpaid and is attempted
  again under the existing retry rule; a rail payment to an issuer is not
  `paid` while the correspondent cannot credit the settlement claim, so the
  issuer's load credit waits with it. The gate is checked before any stock
  is drawn, so a banked `Load` fails with its bank also when the Pop's claim
  is empty. A refused asset transfer emits its
  failed event once, waits, and executes under the same `transfer_id` at the
  start of the first tick, or in the first round of a settlement pass, in
  which the custodian can act.
- **`F` and a blocked claim** (decision 67). `F` counts the Pop's claim only
  while its custodian can pay from it. While it cannot, the Pop still pays
  `MAL` and its other own-funds invoices from cash; the claim is left out of
  the draw. A banked `Load` is the bank's own instruction and fails whole.
  Snapshot `own_funds` is still cash plus claim.
- **Non-payment on a banked `Load`** (decision 65). The debtor of the unpaid
  aggregate of `sd_load_pop_to_rail` is the Pop of the demand, although the
  invoice names its bank. The warning, the penalty invoice and `disable_tx`
  are per Pop. The Pop pays the penalty from own funds, claim first, then
  cash, and the rail receives it in the container it receives fees in.
- **Paying through the gate** (decision 66). A payment of an invoice in the
  overdue aggregate behind a sequence `disable_tx` is accepted by that
  custodian although its gate is closed for the payer, so paying can lift
  it. Other instructions of that counterparty stay refused. A gate the
  operator closed with `DisableTx` is not passed.
- **`{ctx.pop}` in a container path is rejected** (`E_BALANCE_CONTAINER_INVALID`);
  instrument balances use `{ctx.holder}`. It stays valid in ledger paths.
- **New hard errors**: `E_CUSTODIAN_INVALID`, `E_CASH_SHARE_INVALID`,
  `E_CORRESPONDENT_UNBOUND`, `E_CUSTODIAN_CASH_SHORT`, `E_CLAIM_SOURCE_INVALID`,
  `E_CLAIM_REF_INVALID`, `E_LOAD_FUNDING_UNFORWARDED`,
  `E_CUSTOMER_FUNDS_CASH_MISSING`, `E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID`,
  and from decisions 64 and 69 `E_CUSTODIAN_CASH_MISSING`,
  `E_POP_CLAIM_OPENING_INVALID`, `E_LOAD_FUNDING_UNTRIGGERED`.
  `E_POP_SETTLEMENT_INVALID` also checks the `load_payer` / `ctx.pop` debtor.
  `E_PIPELINE_CONTEXT_REF_INVALID` now also covers `load_payer` anywhere but
  `sd_load_pop_to_rail.debtor_role` and `ctx.holder` anywhere but a
  `path_pattern` (decision 62).
- **Snapshot.** A Pop carries `own_funds`, `cash_in_hand`, `bank_claim`,
  `cash_share` and its custodian ids. Container rows carry `holder_id` and
  `claim_ref`, which are the identity of a claim; `pop_id` is set only when
  the holder is a Pop. The TUI Pop block shows the three amounts, and
  Accounts lists custodian cash, issuer customer-funds cash and one deposit
  row per holder and claim.
- **Events** (decision 68, spec 52 §Money storage).
  - A payment that draws two stocks emits one `value_transfer_event` per
    stock and one `settlement_resolution_event`. The resolution carries
    `transfer_ids`, the ids of those transfers in draw order: the claim,
    then `pop_cash`. A payment from one stock has one id, a failed
    resolution none. The singular `transfer_id` of the resolution is
    retired. The first transfer has the id `xfer_pay_<invoice>_<tick>`; the
    second adds `_part2`. Their amounts add up to the invoice amount.
  - A transfer end that is a holder row carries the row's identity in
    `source_holder_id` / `source_claim_ref` or `destination_holder_id` /
    `destination_claim_ref`. Both are null on an ordinary container.
  - The cash behind a row moves in an event of its own. Its `transfer_id` is
    the transfer's id with `_cash`, and the new field
    `backing_of_transfer_id` names that transfer (null on every other
    transfer). It names the cash container on each side that has one: the
    custodian's cash behind a claim, `customer_funds_cash_container` behind
    a customer-funds row. A side with no backing cash is null, because the
    transfer itself already names that stock. A claim-to-claim transfer at
    one custodian moves no cash and emits none.
  - With these, `movement_net` of every container row, backing cash
    included, follows the change of its balance apart from income. It is
    exact while the stocks hold whole amount units. When a claim holds a
    fraction of a unit, the claim gives that fraction (decision 58) and the
    event shows the rounded amount, with the cash leg carrying the
    difference; the two rows then drift apart by less than a unit per
    payment, and the sum over both stays exact.
  - A zero-amount invoice is `paid` by one zero transfer, named in
    `transfer_ids`, with no cash event behind it.
  - Pipeline events carry amounts at `simulation.amount_scale_dp` decimal
    places. They were fixed at two.
  - A claim row is named by the custodian's `product_id`, the custodian's
    vendor as `source_agent_id` / `destination_agent_id`, and the authored
    deposit path with `[<claim_ref>]` appended.
  - A custodian's refusal of a payment is reported with the existing
    payment-failure message (`message_type` `insufficient_funds`); its body
    and the failed transfer's `reason_code` carry the gate reason.
- **Conservation** counts stocks that are not holder rows
  (`ContainerBalanceStore.total_cash()`): cash-in-hand, custodian cash, issuer
  customer-funds cash, path-sink and rail vaults, and the `MAL` sink. Their
  change per tick equals that tick's income.

**Default world.** `vendor_proto_bank` / `prod_proto_bank_deposits` is an
ordinary authored vendor; no engine code names it, and a test runs the world
with the bank and its containers renamed. Each issuer opens with a settlement
claim of `10000000.00` and a fee claim of `15000.00`; the Pop opens with 20%
cash and 80% bank claim. Income, fee prices, load targets, cadences and the
ADR-0007 terms are unchanged.

**Funds share (criterion 13).** The default config run through the tick whose
`simulation_date` is 2026-02-01 gives a sum of instrument `wallet_share` of
`0.2411` (Alpha `0.1490`, Beta `0.0921`), inside `0.22`–`0.28`. That run emits
no operator message and no failed transfer, and the bank's cash equals the sum
of its deposit rows.

**Criterion 15.** The default config with `daily_income` lowered to `5`, run
for 120 ticks, pays 104 invoices from claim and cash together and fails none.

**Implementation notes**

- The engine models a payment source and destination as an ordered list of
  stocks (`_Endpoint` of `_Part`s in `engine/pipeline/executor.py`). A claim
  part carries the custodian's cash container as its backing, and a
  customer-funds row carries `customer_funds_cash_container`; a debit or
  credit of the row moves the backing with it.
- **The custodian's cash container** is the source of its payment policies,
  else its first container that is not holder-scoped. The engine requires no
  container name. A profile without one is `E_CUSTODIAN_CASH_MISSING`.
- **The custodian gate** (`PipelineExecutor._custodian_gate_reason`) is
  checked on both ends of every payment and asset transfer. The counterparty
  of a product's claim is that product and the vendor that owns it; of a
  Pop's claim, the Pop.
- **A party named by agent only** (`self_agent`) settles through the product
  that issued the invoice, else the instrument of the chain
  (`_settling_product`, decision 60), then its other products in id order.
- **The pipeline fixture** keeps both Pops unbanked (debtor `ctx.pop`); its
  bank is named `vendor_bank` with containers `vault` and `accounts`. Tests
  bind a Pop to it where the banked path is the subject.
- **World Builder.** `analyze` traces money storage: a `holds_claim_at` edge
  from each product claim and each banked Pop to its custodian, claim ends
  of transfer rules, payment policies and ledger maps connected to the
  custodian's deposit container, and opening rows on the custodian. No
  issuer rule or policy of the default world is left without an end. The
  bundled UI was not rebuilt: its details pane lists a claim end under the
  edge attributes, not in the summary card.
  A list, mapping or scalar where a money-storage id or list belongs gives
  a report with errors, not an exception. The older passes of the graph
  still raise on a list or mapping as a product id, profile id or role
  selector id; that predates this handoff and is left alone.
- **TUI.** The container row key reads `holder_id` and `claim_ref` only; the
  fallback to the retired row shape is removed. A backing-cash line shows
  its empty side as `-`.
- `tests/test_money_storage.py` covers criteria 1–12, 14 and 15 and
  decisions 58–70.
- **Tests.** Without `tests/test_tui.py`: 669 passed. `tests/test_tui.py`
  run on its own: 108 passed, 5 failed. Four are the `test_selectable_log_*`
  tests, which fail on every run. The fifth changes between runs:
  `test_h84_older_and_live_are_keyboard_reachable_and_the_run_strip_is_unchanged`
  (either size) or `test_h90_world_summary_and_controls_sub_tabs`. All of
  them fail the same way on `main` before this handoff in the cloud
  container the suite ran in (the two varying ones in three of four runs
  there); none touches money storage.

**Defects of the first implementation fixed here**

- A two-stock payment that claim plus cash covered could fail by one cent:
  the claim leg was rounded down on its own (decision 58).
- `DisableTx(rail, Pop)` had no effect on a banked Pop (decision 59).
- With two instruments under one vendor, a rail payment was credited to, and
  a withdrawal paid from, the vendor's first product in id order
  (decision 60).
- An unpaid banked `Load` that was not yet invoiced reserved nothing when the
  custodian and the rail belonged to one vendor (decision 61).
- A settlement resolution named a transfer id that no event carried when two
  stocks paid; `destination_agent_id` of a payment into a claim named the
  holder's vendor, not the owner of the credited row.
- A fee or demand with several `trigger_ids` reported the first authored one,
  not the one that occurred (`Load-Funding` on the rail for a banked Load).
- `E_CORRESPONDENT_UNBOUND` was masked by `E_CLAIM_REF_INVALID`; one holder
  could not use the same `claim_ref` at two custodians; a claim end had to
  name its custodian through the same role name as `claims[]`; an opening
  claim row lost its authored currency (decision 62).
- `load_payer` and `ctx.holder` were accepted as role references anywhere.
- The TUI fell back to the retired container row shape, and its tests still
  built snapshots in that shape.
- World Builder `analyze` left claim ends dangling.

**Still open**

The delivery review of 2026-12-28 ruled on the points that were listed here
(ADR-0008 decisions 71–81). They are applied in the entry above, **Money
storage, delivery-review fixes**: the usable balance behind a waiting debit
(71), the counterparty of an issuer's claim (72), the wire names (73),
asset-transfer ids (74), context references in `custodian_role` (75), the
claim-ref objects (76), invoices per product (77), the missing validation
codes (78), the cycle rule (79), a custodian row for a `cash_share` `1` Pop
(80) and the settlement-name receipt fallback (81).

What remains:

1. **Cash-in-hand of the shipped Pop is never spent** (decisions 29 and 35):
   every payment the claim covers leaves cash alone, so cash only grows with
   income. Criterion 18 now pins the first half on the default world.
2. The readings listed in the entry above under **Readings where the
   chapters leave room**.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The executor gained stock endpoints, claim rows and the custodian gate. `Load-Funding` is an authored `outgoing_intent_id` of the custodian's profile, routed like any hop. The executor creates no root. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | The Pop still emits `Onboard`, `Load`, `Spend`, `Return`, `Withdraw`. Only the addressee of a banked `Load` changed, and the Pop chooses it from its own config. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `custodian_product`, `cash_share` and `claim_ref` are under the Pop's `own_funds`. Claims, claim ends and opening rows are storage, not demand for spend. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_money_storage.py` shows the banked `Load` root at the custodian with the Pop as origin and one routed `Load-Funding`; the existing suites are green. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No new event type. The new fields (`transfer_ids`, `backing_of_transfer_id`) describe how a payment or transfer the pipeline already made was carried out. A retried transfer is the same rule firing for the same intent, not a new one. |

---

## Late-payment terms on the default world (owner instruction, 2026-12-27)

Config only; no engine change. `configs/prototype_v3_runtime_example.yaml` now
authors `non_payment_sequence` on five contracts. This replaces the statement
in the handoff 91 entry below, and in spec 33 §Non-payment consequences, that
the shipped default config authors no sequence. The pipeline fixture still
authors none.

- **Processor fees** (`fee_processor_services`, `fee_processor_card_issue`) and
  **scheme fees** (`fee_scheme_access`, `fee_scheme_access_refund`): a warning
  on the day after the due date; interest of 10% a year on the unpaid
  aggregate, charged monthly in arrears (`amount_percentage: 0.008333`, first
  on the due day of the next month, recurring on the `payment_due_date`
  series); `disable_tx` when still unpaid at the end of the 20th working day.
- **Scheme settlement** (`sd_scheme_purchase_clearing`), all steps only while
  more than 1000 USD is unpaid: a warning and a one-off 500 USD charge on the
  due date; `disable_tx` when still unpaid after 10 working days.
- The interest is simple, not compound: penalty invoices are never part of the
  unpaid aggregate.
- The 500 USD charge is once per unpaid episode of an issuer, not once per
  invoice: several missed invoices in one episode draw one charge.
- The default world configures no calendar, so `next_working_day_plus_x`
  counts calendar days there.
- With the shipped opening balances no step fires in the first months; the
  trajectories the other tests read are unchanged.
- `tests/test_non_payment_consequences.py`: the criterion-10 test now covers
  the fixture alone, and a new test checks that every sequence of the default
  world is indexed and carries a penalty and a `disable_tx`.
- Engine and API suite: 518 passed with the shipped `15000.00` opening
  balances.

## Non-payment consequences, ADR-0007 (handoff 91)

**Handoff:** `docs/spec/91-non-payment-consequences-handoff.md` (ADR-0007 decisions 1–17;
spec 31, 33, 52 §Non-payment consequences; spec 40 fee and settlement-demand
`non_payment_sequence`; spec 50 §Non-payment consequences validation set; spec 51
§Example prototype commands; spec 60 §World / Controls).
**Delivered:** 2026-12-27 (`engine/config/models.py`, `engine/config/loader.py`,
`engine/agents/product.py`, `engine/agents/vendor.py`, `engine/pipeline/executor.py`,
`engine/simulation/engine.py`, `engine/api/server.py`, `engine/world_builder/analyze.py`,
`client/tui.py`, `tests/test_non_payment_consequences.py`, `tests/test_tui.py`).

### What changed

- **`non_payment_sequence`** is optional on every fee and every settlement
  demand (`NonPaymentStepConfig`). A step has `event_type` (`warning`,
  `penalty`, `disable_tx`), `date_policy` / `date_offset_days` counted from
  `payment_due_date`, `text`, and optional `overdue_amount`. A penalty step
  adds `penalty_fee_id`, `amount_percentage` and / or `fixed_amount`, and
  optionally `continue_while_unpaid` with `recurrence_date_policy`,
  `recurrence_date_offset_days` and `recurrence_anchor`. A contract that
  omits the sequence has no non-payment consequences. The shipped configs
  and the pipeline fixture author none, and their trajectories are unchanged.
- **Evaluation** (`PipelineExecutor._evaluate_non_payment`) runs at the end
  of `run_post_adjudication`, after the settlement pass, so a payment that
  landed in the tick is counted first. Contracts are taken in order of
  `(product_id, contract id)`, debtors in id order, steps in authored order.
  The unpaid aggregate is the sum of the contract's unpaid payable invoices
  whose `payment_due_date` has been reached, per creditor product and
  debtor. A step fires when its date, counted from the due date of the
  oldest of those invoices, has been reached and, if it authors
  `overdue_amount`, the aggregate is above it.
- **`warning`** emits one `operator_message_event` (`message_type`
  `non_payment_warning`, severity `warning`) per unpaid episode. `body` and
  `text` carry the authored text; `unpaid_aggregate` is a money object; the
  message also names the creditor agent and product, the debtor, the
  contract id and the oldest unpaid invoice. An episode ends when the
  aggregate is paid; a later episode may warn again.
- **`penalty`** issues one fee invoice (`fee_id` = `penalty_fee_id`) from the
  creditor to the debtor for `amount_percentage` of the aggregate,
  `fixed_amount`, or their sum. It is issued on the fire date, due by the
  originating contract's payment-due policy, and paid by the debtor's fee
  payment policy like any fee invoice. It is outside every unpaid aggregate
  and starts or advances no sequence. With `continue_while_unpaid` it fires
  again on its recurrence date while the originating aggregate is unpaid;
  otherwise once per episode.
- **`disable_tx`** closes the creditor product's gate for that debtor. The
  gate is new product state (`GenericProduct.disabled_counterparties`),
  apart from `accepting_transact`, which nothing here changes. A product
  whose gate is closed for the counterparty of an intent refuses it with
  `COUNTERPARTY_TX_DISABLED` (`PipelineExecutor._evaluate_path`, before the
  product's own ratio, so no draw is made). A clearing refused this way
  stays open and is retried, like one stopped by any gate. Paying the
  aggregate lifts the closure that contract made. While the step's
  conditions hold it closes the gate at every evaluation, so a gate lifted
  by `EnableTx` is closed again after that tick's settlement pass.
- **`DisableTx` / `EnableTx`** (`POST /command` with `counterparty_id`, and
  the TUI) close and lift the same gate for one counterparty, with the
  intake-window timing of the other agent commands. `EnableTx` lifts the
  gate whoever closed it. An operator `DisableTx` is lifted only by
  `EnableTx`. A command whose product is unknown, whose counterparty is
  missing, or whose counterparty is not a vendor or a Pop (`MAL` included)
  is answered `accepted: false` with `rejection_reason` `unknown_product`,
  `counterparty_required` or `unknown_counterparty`, and is not queued.
- **Snapshot.** Every product entry carries `disabled_counterparties`, sorted,
  empty when none.
- **Validation.** `E_NON_PAYMENT_EVENT_TYPE_INVALID`,
  `E_NON_PAYMENT_STEP_INVALID`, `E_NON_PAYMENT_PENALTY_INVALID` and
  `E_NON_PAYMENT_PENALTY_ID_INVALID`, as in spec 50. A penalty
  `fixed_amount.currency` other than `money.default_currency` is
  `E_NON_PAYMENT_PENALTY_INVALID`.
- **TUI** (spec 60 §World / Controls). A second selector lists every vendor
  and Pop of the snapshot, never `MAL`, with no default. **Enable TX for
  counterparty** and **Disable TX for counterparty** stay disabled until a
  creditor product and a counterparty are both selected. A product row in
  World / Agents shows `tx_disabled_for=` when its gate is closed for
  someone. A rejected `command_ack` shows its reason in the log.
- **World Builder.** `validate`, `normalize` and `analyze` accept the new
  fields; a fee or demand node carries `non_payment_sequence` when the
  contract authors one.

### Implementation choices worth knowing

These are the readings taken where the chapters leave room. Each is one rule
applied to every contract; none names a party or a product.

- **Which invoices are in the aggregate.** Only unpaid invoices whose
  `payment_due_date` has been reached. An invoice that is issued and not yet
  due is not owed late, so it neither starts an episode nor keeps one open.
  Without this a contract that accrues every tick with a later due date
  would never see its aggregate paid, and decision 6 could not lift a
  `disable_tx`.
- **Counterparty of an intent.** At the product the Pop addresses (the root's
  origin) and at the instrument, the counterparty is the Pop. At every other
  product of the route it is the issuer of `ctx.instrument`. This gives the
  cases spec 31 lists (scheme, processor, funding rail on `Load` and on the
  `Withdraw` leg, the instrument) and also covers the products it does not
  list: at a channel the counterparty is the Pop, at an acquirer the issuer.
- **`Load` at the instrument.** A `Load` is addressed to the rail and need
  not route through the instrument, so an instrument that has closed its
  gate for the Pop refuses the `Load` before it reaches the rail, beside the
  decision 46 checks (`VendorAgent._route_load`).
- **Which product's gate closes.** The creditor product of the unpaid
  invoices: the fee's beneficiary product, or the demand's creditor product
  (the authoring product when the creditor role names only the authoring
  agent). A `disable_tx` step whose creditor is a Pop has no product gate
  and closes nothing; its warnings and penalties still fire.
- **Netted demand invoices.** An invoice that nets several demand ids counts
  toward a demand contract when one of its components is that demand and
  the invoice's creditor is that component's creditor. Its residual is the
  netted amount.
- **Recurrence anchored on `payment_due_date`.** The recurrence policy is
  applied repeatedly from the due date of the oldest unpaid invoice; the
  penalty fires on the next date of that series after its last fire.
  Anchored on `previous_fire`, the policy is counted from the last fire. A
  penalty fires at most once per tick, and a recurrence also needs the
  step's `overdue_amount`, when authored, to hold.
- **Root reason.** The refusing product's leg carries
  `COUNTERPARTY_TX_DISABLED`; the root carries it in the existing
  `SYNC_SUBDEP_FAILED:<reason>` form when the refusal is below the origin.
- **A penalty is an invoice only.** No `fee_accrual` event precedes it.
- **No event for `disable_tx`.** Spec 52 defines none; the closure is
  visible in the snapshot and in the refused intents.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The executor adds a gate check on intents Pops emitted, invoices and messages. It creates no intent. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `engine/agents/pop.py` is unchanged. A Pop still emits the same roots; a closed gate refuses them on the route. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `non_payment_sequence` is a creditor's contract term on a fee or demand (dates, amounts, text). It generates no demand for spend. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Existing suites unchanged and green; `tests/test_non_payment_consequences.py` covers criteria 1–11 and shows refused roots are Pop roots and clearings of Pop roots. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No new event type. `non_payment_warning` is an `operator_message_event`; a penalty is an `invoice_transaction_event` of category `fee`. |

Full suite at delivery: 518 engine and API tests passed (48 new in `tests/test_non_payment_consequences.py`). `tests/test_tui.py` has 110 tests (one new, `test_h91_*`); in two full runs of the file 108 passed and 2 failed: `test_h84_older_and_live_are_keyboard_reachable_and_the_run_strip_is_unchanged` and `test_tui_reconnect_never_creates_second_stream_or_loop`. Both pass when run on their own. The first also fails in a full run of the file on the commit before this change (focus lands on the neighbouring control), so it is a timing fault of those tests under a long run, not of this handoff; the second did not fail in that one baseline run, so its cause is not established. They are left as they are.

---

## TUI history from the server, ADR-0006 Stage 3 (handoff 84)

**Handoff:** `docs/spec/84-tui-history-browse-stage3-handoff.md` (ADR-0006 decisions 14–16;
spec 60 §TUI history window "Stage 3 — history from the server"; spec 52 §Event history
"Client use of history (Stage 3)", "Sequence numbers", "Snapshot additions"; spec 51
§Event history query).
**Delivered:** 2026-12-27, client only (`client/tui.py`, `client/widgets.py`, `tests/test_tui.py`).

### What changed

- **State from the snapshot** (spec 60 §Stage 3). The Obligations list takes
  its open obligations from `obligations[]`: every row is the invoice payload
  with `on_hold` and `last_resolution`, so a client that connects at tick `T`
  lists and can act on obligations issued long before it connected, and a
  held one shows `(held)` in its row and `(on hold)` in the detail pane, also
  after a reconnect. An accepted `hold` / `release_hold` acknowledgement
  moves the held flag at once; the next snapshot confirms it. Books totals
  come from `ledgers[]` and Accounts movement totals from
  `containers[].movement_net` / `movement_count`; `posting_entry_event` and
  `value_transfer_event` now write their Movements lines only. **Retired:**
  the client's own accumulation of open obligations, Books totals and
  Accounts movement totals from stream events (`_record_book_movement`,
  `_record_account_movement`).
- **Join rule for open obligations.** A snapshot lists every open
  obligation. An open invoice the client holds that the snapshot does not
  list, and whose event the snapshot already reflects
  (`seq <= last_event_seq`), has been closed and leaves, unless a paid
  settlement of the window keeps it listed as closed. An invoice whose event
  is newer than the snapshot stays until a snapshot that reflects it decides.
- **Fill on connect** (spec 60 §Stage 3, spec 52 §Client use of history).
  After every connect and reconnect the client reads `GET /snapshot`, then
  `GET /history/events` from `tick - N + 1` (2000 records a page, following
  `next_after_seq`), applies the records in `seq` order as lines of Logs,
  Pipeline, Books and Accounts (with the closed obligations and the unread
  messages they carry), then applies the live envelopes that waited during
  the fill. The join: a buffered event whose `seq` a record already covered
  is not applied again, a buffered `state_snapshot` older than the one
  applied is not applied, and `world_*` / `server_shutdown` are always
  applied because the server never records them. A record applied from
  history sets no run mode, intake flag, countdown, banner, speed or ack
  label; the snapshot already described the server. Messages filled from
  history are unread. A closed obligation whose settlement is in the window
  but whose invoice predates it is backfilled with one
  `event=invoice_transaction_event` query over the older retained ticks.
  After a reconnect to the same world the refill skips every record already
  applied, so no line appears twice and none is missing. A history response
  for another `world_generation` is discarded and the snapshot read again
  (three attempts); a failed request is logged with its reason and the
  client keeps the live stream. The fill yields to the event loop every 200
  records, so keys and clicks are taken while it runs. The stream closing
  during a fill ends it at once and applies what the stream delivered.
- **Older / Live** (spec 60 §Stage 3) on Logs, Pipeline, Books / Movements
  and Accounts / Movements: two one-row buttons beside the section label,
  focusable and pressed with Enter, with a note that says why Older is
  disabled or which ticks it would fetch. Older fetches the `N` ticks before
  the section's oldest held tick with that section's event names only
  (`SECTION_EVENTS`), places them above the existing lines in order
  (`SelectableRichLog.move_tail_to_front`: the new lines are written at the
  end and rotated to the top, already-rendered lines are not rendered again,
  a cursor follows its line) and scrolls to the top of the block. While a
  section holds fetched blocks the tick window does not trim it; the line cap
  does, oldest lines first, cutting a block that does not fit. Older is
  disabled when the server retains nothing older (the last response's
  `retained_from_tick`, moved forward by `debug_history_max_ticks` as ticks
  commit) and when the cap is reached. Live drops the fetched blocks, trims
  the section to the window and scrolls to the end. Fetched lines are
  selectable, copyable and show their payload in the detail pane. Other
  sections are untouched.
- **One formatter for every line.** `_format_event_line(event, data)` gives
  the list and the markup of an event from its payload alone; the live
  dispatch, the fill and Older all use it, so a filled or fetched line reads
  like a live one. `tick_committed` lines read `inter_tick_wait_ms` from the
  payload. Each log entry now carries `seq`.
- **Layout.** The run-controls strip, `F1`–`F7`, the sub-tabs, the scope
  selectors, the detail panes and click-to-select are unchanged; at `120x36`
  the Logs list keeps at least 12 rows with its detail pane open, because
  the controls share the row of the former section label.
- **Fixture fix.** The reconnect fixture's `vendors` / `pops` were lists; the
  old snapshot poll swallowed the resulting error. The poll now logs a
  failure to apply a snapshot instead of ending its worker.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | No file under `engine/` or `configs/` changes. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | Client-only change; spec 31 untouched. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config changes. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Engine suites unchanged and green; `tests/test_tui.py` `test_h84_*` cover criteria 1–17 and 19, the restored 455-tick replay (with the fill in place) criterion 18. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | The client sends read-only `GET /history/events` queries (spec 51: never queued for a tick) and the server emits no new event. |

Full suite at delivery: 579 passed (470 engine and API tests in about 51 s; 109 in `tests/test_tui.py`, about 9 minutes on its own now that the handoff 82 replay is back at 455 ticks; do not run it beside another pytest process). Smoke-tested against the real engine on the default config: at tick 12 the fill placed 1,947 events of ticks 6–12 in the four lists in `seq` order with no duplicate, both open obligations came from the snapshot, Older on Pipeline added 652 lines of ticks 1–5 above the window and Live returned it, and a live tick joined without a gap.

---

## Event history store and endpoint, ADR-0006 Stage 2 (handoff 83)

**Handoff:** `docs/spec/83-event-history-store-stage2-handoff.md` (spec 30 §Event
history store, spec 51 §Event history query, spec 52 §Event history, spec 40
§Simulation and observability, spec 60 §TUI history window "Depth").
**Delivered:** 2026-12-27 (`engine/simulation/history.py`, `engine/simulation/engine.py`,
`engine/api/server.py`, `client/tui.py`, `tests/test_event_history.py`, `tests/test_tui.py`).

### What changed

- **`seq` on every stream envelope** (spec 52 §Sequence numbers). The envelope is
  `{event, data, seq}`; `seq` is `1` for the first event of a world generation
  and rises by one per emitted event, in emission order. `state_snapshot`
  carries `last_event_seq`, the `seq` of the last event emitted before the
  snapshot was built, snapshot events' own `seq` not included; it is `0`
  while the generation has emitted nothing, and `GET /snapshot` returns the
  same value as the latest `state_snapshot` event (clarified and delivered
  2026-12-27). A world reload starts again at `1` with `world_restarted`,
  whose embedded snapshot carries `last_event_seq` `0`; the `state_snapshot`
  after it carries the `seq` of `world_restarted`.
- **Event history store** (spec 30 §Event history store, spec 52 §History store).
  `EventHistoryStore` records every emitted event except `state_snapshot`,
  `server_shutdown`, `world_restarting`, `world_restarted` and
  `world_restart_failed`, with `seq`, `tick_id`, the event name and the whole
  payload as the stream sent it. The record's tick is the payload's `tick_id`,
  else the in-progress tick, else the last committed one. It is embedded
  (SQLite, in memory), belongs to every world (pipeline or not) and to one
  generation, and is emptied on reload. When tick `T` commits, records of
  ticks `<= T - debug_history_max_ticks` are removed. Nothing in the
  simulation reads it; a run read heavily has the same trajectory and `seq`s.
- **`GET /history/events`** (spec 51 §Event history query). Optional `from_tick`,
  `to_tick`, repeatable `event`, `product_id`, `after_seq`, `limit` (1..5000,
  default 500). Returns `world_generation`, `retained_from_tick` /
  `retained_to_tick` (null when empty), `events` ordered by `seq`, and
  `next_after_seq` for paging. A range outside retention returns `200` with
  the retained part. Invalid parameters return `400` with `rejection_reason`
  `invalid_tick_range`, `invalid_limit` or `invalid_cursor`. Read-only.
- **Snapshot additions** (spec 52 §Snapshot additions), in `state_snapshot` and
  `GET /snapshot` alike: `config.debug_history_default_ticks` and
  `config.debug_history_max_ticks`; `last_event_seq`; `obligations[]`, every
  payable invoice without a `paid` settlement, with the fields of its
  `invoice_transaction_event`, `on_hold` and `last_resolution`; `ledgers[]`,
  one entry per `(product_id, ledger_ref)` posted to with `path`, `currency`,
  `net_amount` (postings in minus postings out since tick 0) and
  `posting_count`; and `movement_net` / `movement_count` on every
  `containers[]` row over the non-failed `value_transfer_event`s since tick 0.
  Counts are integers and amounts are at `amount_scale_dp`. A world without a
  runtime pipeline has `obligations` and `ledgers` present and empty.
- **Retired:** the per-family tables of `engine/pipeline/store.py` (`intents`,
  `fees`, `postings`, `transfers`, `invoices`, `settlements`). The module is
  gone; the one test that read it is replaced by `tests/test_event_history.py`.
- **TUI depth** (spec 60 §Depth, Stage 2). Without `--history-ticks` the depth
  is `config.debug_history_default_ticks` from the first snapshot (the Stage 1
  default `7` stands in until it arrives). A depth above
  `config.debug_history_max_ticks`, explicit or default, is clamped to it and
  the clamp is logged once as a client notice. The window notes follow the
  depth. The TUI accepts `seq` and the new snapshot fields and does not use
  them yet; it does not read `/history/events` (Stage 3, handoff `84`). The
  Stage 1 window, the handoff `90` layout and click-to-select are unchanged.
- **Test-suite time.** Profiling showed the pure-Python YAML parser as the
  main cost of the engine tests (about 0.1 s per config load and 0.05 s per
  dump, hundreds of times). `engine/yamlio.py` now routes every YAML load and
  dump in the engine and the tests through PyYAML's libyaml bindings when
  they are installed (ten times faster, same data). The engine test files
  also drained the event queue by waiting on a 0.1 s timeout after every
  tick; they now take what is queued without waiting. The TUI performance
  test replays 152 ticks instead of 455 (both are 2 mod 3, so the two
  windows hold the same every-third-tick messages).

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The store and the accumulator read emitted events only; `engine/pipeline/executor.py` gains one read-only property (`held_invoice_ids`). |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | Spec 31 untouched; no agent code changes. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config key added; `debug_history_*` validation unchanged. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_event_history.py` (criteria 1–22, determinism under heavy reads); `tests/test_tui.py` `test_h83_*` (criteria 23–25). |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No new event; `seq` and the snapshot additions describe emitted events. |

Full suite at delivery: 566 passed. The 470 engine and API tests take about 48 s (120 s before this delivery); `tests/test_tui.py` (96 tests) takes about 5 minutes on its own, of which the two performance replays are about 47 s (117 s before); the rest is Textual's headless app start of about 1 s per test. Do not run `tests/test_tui.py` beside another pytest process.

---

## TUI section layout and selected-row detail (handoff 90)

**Handoff:** `docs/spec/90-tui-section-layout-handoff.md` (spec 60 §Section layout and
§Selected-row detail, owner 2026-12-27; spec 12 §Section layout).
**Delivered:** 2026-12-27, client only (`client/tui.py`, `tests/test_tui.py`).

### What changed

- **Sub-tabs** (spec 60 §Sub-tabs). World is split into Summary, Agents, Pops and
  Controls; Books into Ledgers and Movements; Accounts into Balances and
  Movements. Only the active sub-tab's content is visible; the active sub-tab
  of each section is kept for the session; `Shift+Left` / `Shift+Right` move
  between sub-tabs and are listed in the footer only while a section with
  sub-tabs is active; the sub-tab bar is keyboard reachable. A world reset
  returns every section to its first sub-tab and clears every scope selector.
  `F1`–`F7`, the run-controls strip, Reconnect and Exit are unchanged; at
  `120x36` the Logs list keeps at least 12 rows with its detail pane open.
- **Scope selectors built from the snapshot** (spec 60 §Scope selectors).
  World / Agents: one vendor or `MAL`, default the first vendor id in sort
  order, showing only that vendor's products or only the `MAL` row.
  World / Pops: one Pop. Books / Ledgers and Accounts / Balances: `All` or one
  product, default the first product id; Accounts / Balances adds `All Pops`
  or one Pop when the selected product has Pop-scoped containers, default the
  first Pop with a row, and hides that selector otherwise. A Pop filter
  narrows the Pop-scoped rows and leaves the product's own containers in
  view. No vendor, product or Pop id is written into the client (the test
  checks the source); a value that disappears from the snapshot moves to its
  default; a selector change re-renders at once.
- **World / Summary** shows the simulation context (tick, date, mode, speed,
  currency, generation), the world totals (vendors, Pops, population,
  onboarded, and the last tick's onboarding, transactions, income, loaded,
  withdrawn and absorbed figures) and the `MAL` row. **World / Controls**
  keeps the target selector and the four gate buttons; a gate command still
  requires an explicit target.
- **Detail panes** (spec 60 §Selected-row detail). Obligations shows every
  field of the selected invoice and its latest settlement; Messages every
  field of the selected message including `body`, `read` and the correlation
  ids; Logs the event name and every payload field of a stream-event line,
  or the line text and a statement that a client notice has no event payload.
  Fields are listed as `key: value` in sorted order, nested values as JSON,
  text literally. With no row selected each pane says so; when the selected
  row leaves the list the pane returns to that state. The panes scroll when
  the record is taller than the pane. Pipeline, Books and Accounts panes are
  unchanged apart from literal text. After drill-through the Obligations list
  takes focus (it also keeps the section switch from being undone by the
  focus notice of the clicked Messages button).
- **Click selects a log line** (fix, 2026-12-27). Clicking a line of any log
  list puts the cursor on that line and the detail pane shows that line's
  payload; `Shift+click` extends the range. Before the fix a click only
  focused the log, and focusing put the cursor on the newest line, so the
  pane showed the newest event whatever line the operator clicked. The hint
  above each log names the click.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | No file under `engine/` changes. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | Client-only change; spec 31 untouched. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config changes. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Engine suites unchanged and green; `tests/test_tui.py` `test_h90_*` cover criteria 1–18. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | The client sends no new request and the server emits no new event. |

Full suite at delivery: 530 passed (92 in `tests/test_tui.py`, which takes about five minutes on its own; do not run it beside another pytest process, the headless Textual waits stretch under contention).

---

## TUI bounded history, ADR-0006 Stage 1 (handoff 82)

**Handoff:** `docs/spec/82-tui-bounded-history-stage1-handoff.md` (ADR-0006 decisions 1–9,
owner 2026-12-25; spec 60 §TUI history window; spec 52 §Event history, client rule).
**Delivered:** 2026-12-27, client only (`client/tui.py`, `client/widgets.py`, `tests/test_tui.py`).

### What changed

- **History window** (spec 60 §What the client holds, §Window). When tick `T`
  commits, every line and detail payload of a tick `<= T - N` leaves the
  Logs, Pipeline, Books and Accounts lists. An event belongs to its
  `tick_id`; a line with no tick (command acknowledgements, connection and
  client notices) to the tick current when it was written. Closed obligations
  belong to the tick that closed them (the `paid` settlement's tick, or the
  issue tick when `payable = false`); read messages to the tick they arrived
  in. Open obligations and unread messages are exempt. Each list has a line
  cap; the oldest lines go first, even inside the window; the Messages list is
  bounded by the cap only. Balances, the Books totals and the Accounts
  movement totals are running state and do not depend on the depth. Each
  windowed list states the depth and that older entries are not held.
- **Options.** `--history-ticks N` (default `7`) and `--history-max-lines N`
  (default `2000`); a value below 1 or not an integer is a usage error at
  startup. The usage text at the top of `client/tui.py` names both.
- **Bounded work** (spec 60 §Display rules). The World blocks, the Books and
  Accounts summaries and the Obligations and Messages lists are refreshed once
  per tick, on the post-commit snapshot; a section not on screen is brought
  current when it is shown; a filter change, a selection and an operator
  action refresh the affected block at once. The Obligations and Messages
  lists update labels in place, or append rows, and rebuild only when the row
  set changes otherwise; a refresh keeps the selected row and the scroll
  position unless the selected row left. `SelectableRichLog.drop_oldest`
  removes lines whether or not the widget has been sized and moves the cursor
  and anchor with the surviving lines; a dropped selection clears and the
  detail pane shows no selection.
- **Literal text.** Identifiers, ledger and container paths and other payload
  text are escaped before Rich markup and the summary blocks and detail panes
  receive `Text`, so `[Funds][OwnFunds][<vendor>]` and a `[OK]` reason code
  appear in full. This also removes the per-line style lookups that took about
  60 % of client time in the ADR-0006 profile.
- **Measured** on the reference replay (default config, 455 ticks, about 272
  events per tick): tick handling 0.097 s at tick 20 and 0.092 s at tick 455
  with the default selection, 0.166 s and 0.184 s with `vendor_scheme`
  selected as creditor; no section's first show was slower at tick 455 than at
  tick 20. The record for follow-up 5 is in ADR-0006. `tests/test_tui.py`
  `test_h82_*` cover criteria 1–18 (criteria 9–11 on a synthetic stream of
  455 ticks shaped like the default world's, so the suite stays fast).

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | No file under `engine/` changes. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | Client-only change; spec 31 untouched. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | No config changes; the two new options are client settings. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | Engine suites unchanged and green; `tests/test_tui.py` `test_h82_*`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | The client sends no new request and the server emits no new event. |

---

## Load cadence and funds share (handoff 89)

**Handoff:** `docs/spec/89-load-cadence-and-funds-share-handoff.md` (ADR-0005 decision 47,
owner 2026-12-27). Closes ADR-0005.
**Delivered:** 2026-12-27.

### What changed

- **Cadence in times per month** (decision 47; spec 31 §Stage 3 Load and
  Withdraw passes, spec 32, spec 40 §Stage 3). `product_links[].loads_per_month`
  and `withdraws_per_month` replace `daily_load` and `daily_withdraw`. Each
  tick the active mass loads or withdraws the share `min(1, times / 30)`; the
  loading share closes that share of the gap to the target, which is still
  sized by `onboarded_count`; the request count is `active_count × share`.
  Dormant mass neither loads nor withdraws. A config that still authors a
  daily rate fails with `E_RATE_OUT_OF_RANGE`; a negative cadence with
  `E_FUNDING_CADENCE_INVALID`. `W_POP_NEVER_LOADS` reads the new key.
  Snapshots carry `loads_per_month` / `withdraws_per_month` per link.
- **Default world calibration.** `loads_per_month` 2 and `withdraws_per_month`
  0 on both links. The handoff's starting targets (Alpha 130, Beta 78) gave a
  funds share of 0.1565 on 2026-02-01, below the 0.22 to 0.28 band, and were
  reported back as the handoff requires; the owner chose **Alpha 200 and
  Beta 120** at two loads a month, which gives **0.2411**. Measured as the
  sum of the Pop's instrument `wallet_share` values, the allocation share
  `B_i / W` of the tick dated 2026-02-01, not the snapshot available balance.
  Income stays 30; fee prices and the issuer opening own funds are unchanged.
- **Fixture.** Both links use `loads_per_month` 30, so the whole active mass
  loads every tick as before and the Stage 1 to 3 quantities are unchanged.

Alternatives measured for the record, same method: 130/78 at 4 loads a month
0.2054, at 30 a month 0.2390; 260/156 at 2 a month 0.3139.

### Retired (no flag, no fallback)

- `daily_load` and `daily_withdraw` (ADR-0005 decision 26's daily rates), in
  the model, the Pop, the loader, the snapshot, the shipped configs and the
  tests.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The cadence lives in `engine/agents/pop.py` (`_monthly_share`, the Load and Withdraw passes) and `engine/config/models.py`; `engine/pipeline/` is untouched. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | Spec 31 §Stage 3 Load and Withdraw passes define the share; the rail and issuer still only adjudicate. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `loads_per_month`, `withdraws_per_month`, `load_target_amount` are Pop link config; no profile changed. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_load_cadence.py` (criteria 1–6). |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | No new event; Load and Withdraw counts and amounts come from the Pop's cadence and target. |

Full suite at delivery: 498 passed.

---

## Settlement message flood (handoff 88)

**Handoff:** `docs/spec/88-settlement-message-flood-handoff.md` (ADR-0005 decision 48,
owner 2026-12-27, ruling on review note `87`).
**Delivered:** 2026-12-27.

### What changed

- **A failed payable is retried in a later round of the same pass only when
  its source balance has risen** (decision 48; spec 33 §Stage 5). The
  repeating post-step pass still settles same-day chains in their tick, but a
  payable that failed for insufficient funds or a missing mapping is skipped
  in the following rounds unless its payer's source container holds more than
  it did at the failure. The next tick attempts every unpaid due payable again.
- **Failure and hold messages are emitted on change, not on every attempt**
  (spec 52 §Message and action acknowledgement contract). `insufficient_funds`,
  `missing_container_mapping` and `autopay_skipped_hold` are emitted when the
  condition first holds for an invoice, again only when the reason or the
  residual changes, and once more with severity `info` when the item leaves
  the condition (it is paid). Every payment attempt still emits its
  `settlement_resolution_event`, so the audit trail is unchanged.
- **Issuers open with fee money** (spec 40 §Stage 3). Each issuer's
  `own_funds_container` opens at `15000.00` in the default config and in the
  pipeline fixture, and the fixture's issuer now pays fees from that container
  rather than from its settlement container, as the default config already
  did. Load cadence, fee prices and the TUI are unchanged (handoffs `89` and
  `82`).

Measured on the world of review note `87` (the default config with the
issuers' own funds at zero, so that the monthly fee invoices fail from tick
36): 12 messages over 75 ticks instead of 444, and 148 failed attempts
instead of 444, with the invoices still unpaid and every attempt still on
the stream (`tests/test_settlement_message_flood.py::test_the_pre_88_default_world_no_longer_floods`).
With the 15,000 opening the shipped default world runs 75 ticks with no
message at all. In the pipeline fixture, whose Pops spend everything through
the card, the 15,000 covers the card-issue and processor fees of January but
not the scheme fee (5,907), which fails on 6 February, is retried daily and
is reported once; `tests/test_pipeline.py::test_v4_settlement_resolution_transfer_backed_on_due_date`
now checks the first attempt's date rather than every attempt's.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | Retry gating and message de-duplication are settlement mechanics in `PipelineExecutor`; no intent is created or sized. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | No Pop contract touched. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | The only config change is an opening balance on the issuers' own-funds container. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_settlement_message_flood.py` (criteria 1–6). |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | The only new emission is the `info` message when a reported condition ends. |

Full suite at delivery: 490 passed.

---

## ADR-0005 Stage 5 remediation — netting option, Load gates, uncapped settlement pass

**Handoff:** `docs/spec/86-stage5-remediation-handoff.md` (ADR-0005 decisions 45 and 46,
owner 2026-12-26; decision 44 restated). Stage 5 counts as delivered with this remediation.
**Delivered:** 2026-12-26.

### What changed

- **`netting` on settlement demands** (decision 45; spec 40
  §settlement_demand_sequences, §Refund/purchase netting direction rule).
  `settlement_demands[].netting` defaults to `true`: the demand joins the
  signed aggregation of the other `netting` demands in its grouping tuple.
  With `netting` false the demand gets an invoice of its own and is paid for
  its own amount. The engine decides this from the option alone, never from
  the demand id. The shipped funding demands (`sd_load_pop_to_rail`,
  `sd_load_rail_to_issuer`, `sd_withdraw_issuer_to_rail`,
  `sd_withdraw_rail_to_pop`) and the built-in `sd_mal_absorb` set it false;
  purchase and refund demands keep the default and still net.
  `settlement_demand_event` carries `netting`. `E_NETTING_INVALID` rejects a
  non-boolean value.
- **A `Load` the instrument cannot take is rejected** (decision 46; spec 33
  §Stage 5). Before the rail routes it, the `Load` fails with
  `VENDOR_NOT_OPERATIONAL` when the issuer is offline, `TRANSACT_CLOSED` when
  the instrument is not accepting transact, or `NO_BALANCE_CONTAINER` when it
  has no balance container. No `sd_load_pop_to_rail` accrues and own funds do
  not move. The rail's own gates still apply on the route. The Pop no longer
  skips such loads silently; it emits them and records the rejection.
- **The settlement pass has no fixed round cap** (decision 44; spec 33
  §Stage 5). The post-step pass repeats invoice emission and autopay until a
  round pays nothing. If a round pays a demand id that an earlier round of
  the same pass already paid, the demands trigger one another in a cycle:
  the pass stops and emits `operator_message_event` with
  `message_type = settlement_cycle_detected`.
- **Criterion 13 of handoff `81`** was corrected in the spec; the engine is
  unchanged there.

### Retired (no flag, no fallback)

- Netting of the funding demands by aggregation; the 64-round cap and the
  `settlement_rounds_exhausted` message; the Pop's silent skip of a `Load` to
  an instrument without a balance container.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules. | Pass | The changes are settlement mechanics (`netting` grouping, uncapped pass with cycle detection) and gate checks on an already-decided `Load` (`VendorAgent._route_load`); `engine/pipeline/executor.py` creates no intent. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | The Pop still decides every `Load`; the issuer's gates adjudicate it (spec 31 §Control gates), as they adjudicate every root. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `netting` is a settlement option on the demand, not a volume or ratio; no Pop knob changed. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_share_of_wallet.py::test_funding_demands_are_not_netted_and_netting_demands_still_net`, `::test_load_is_rejected_when_the_instrument_cannot_take_it`, `::test_settlement_pass_has_no_round_cap_and_stops_on_a_cycle`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | The only new event is an operator message on a settlement cycle; invoices and resolutions are consequences of accepted roots as before. |

Full suite at delivery: 484 passed.

---

## ADR-0005 Stage 5 — Share of wallet

**Handoff:** `docs/spec/81-share-of-wallet-stage5-handoff.md` (ADR-0005 decisions 7 and
31–44; 32–44 reviewed by the owner 2026-12-26, 44 accepted 2026-12-26).
**Delivered:** 2026-12-26.

### What changed

- **Multi-provider onboarding** (decision 7, end state). A Pop can be fully
  onboarded to several instruments at once; `Onboard` requests are limited per
  link to `pop_count − onboarded_count`. Exclusive onboarding, `MAL` mass and
  `E_ONBOARDED_TOTAL_INVALID` are gone. Rejected mass is not offboarded: it
  stays outside `onboarded_count` and may apply again (decision 36).
- **Active and dormant stocks** (decision 35). Per link, `onboarded_count =
  active_count + dormant_count`; `daily_attrition` moves active mass to
  dormant once per tick, after `Withdraw`. Only active mass loads, spends and
  withdraws; a link with no active mass receives no spend and keeps its
  balance. `E_ATTRITION_OUT_OF_RANGE` guards the rate.
- **Spending needs** (decision 32). `world.pops[].spending_needs[]` is
  required (`geography`, `category`, `presence`, `share`, `avg_ticket`; shares
  sum to 1, `E_SPENDING_NEEDS_INVALID`). Per need, amount = `pop_count ×
  daily_active × daily_transact_amount × share` and count = amount /
  `avg_ticket`; `daily_transact_count` is retired. Demand is sized by
  `pop_count`, not by the onboarded stock.
- **Share of wallet** (decision 31, amended). After the Load pass the Pop
  reads `B_i` (available balance at each instrument with active mass) and
  `F` (own funds less unpaid demands of which it is debtor); `W = Σ B_i + F`.
  Each need is split `B_i / W` per instrument and `F / W` to `MAL`, so the
  category mix of every need is preserved on every instrument. `W = 0`
  spends nothing. An instrument's slice goes to the known channels whose
  `served_needs` match the need and that accept the instrument, split by
  `spend_share`; `Return` follows accepted `Spend` of the same need. A need
  no channel serves goes wholly to `MAL` (decision 33, `W_NEED_UNSERVED`).
  `MAL` absorbs `min(its total, F)`, count scaled by the same factor; each
  piece is one `Absorb` outcome carrying the need when it is one.
- **Merchant coding** (decision 34). A `SinkChannelProduct` declares
  `served_needs[]` and a `coding_table` with a `default` entry
  (`E_CHANNEL_NEEDS_INVALID`). The channel writes `mcc` and `threeds_rate` on
  the intent context from the need's category and every later hop copies
  them; the Pop's outcome does not carry them and no fee reads them yet. No
  draw is made for 3DS.
- **The Pop and `MAL` are settlement parties** (decisions 37 and 42). Every
  Pop has one built-in own-funds container, credited by the opening amount and
  by income from outside the model, and one built-in payment policy; `MAL`
  has one built-in sink container. `ctx.pop` resolves to the Pop of an
  intent or demand. `ctx.pop.own_funds` is retired and rejected anywhere
  (`E_POP_FUNDS_REF_INVALID`).
- **`Load` settles through the rail** (decisions 38, 39, 44). The Pop
  addresses the `Load` to the instrument's bound `funding_rail_product`
  (`E_FUNDING_RAIL_UNBOUND` without it); the rail is the origin, the
  instrument is in the context, the rail bills the issuer. An accepted `Load`
  accrues `sd_load_pop_to_rail` (creditor rail, debtor `ctx.pop`); when it is
  paid, `sd_load_rail_to_issuer` (declared at the issuer, trigger
  `sd_load_pop_to_rail`) accrues; when that is paid, the issuer's
  asset-transfer rule triggered by `sd_load_rail_to_issuer` credits the Pop's
  customer-funds row from its settlement container. Nothing credits a balance
  before the rail has paid. The stand-in rail settles `same_day`: the
  post-step pass repeats invoice emission and autopay until a round pays
  nothing, so both legs settle in the tick of the load and the load is
  spendable from the next tick. `Spend` reads the balance as it stands.
- **`Withdraw` settles issuer → rail → Pop** (decisions 40 and 41). The
  issuer accrues `sd_withdraw_issuer_to_rail` on an accepted `Withdraw` and
  forwards the payout leg on which the rail bills `fee_funding_rail_withdraw`;
  when the issuer has paid, its rule debits the customer-funds row and the
  rail's `sd_withdraw_rail_to_pop` (trigger `sd_withdraw_issuer_to_rail`)
  accrues; when the rail has paid, own funds rise.
- **`MAL` absorption is a demand** (decision 42): the built-in `sd_mal_absorb`
  (creditor `MAL`, debtor the Pop), paid from own funds into `MAL`'s sink
  container in the same pass. `MAL` stays off every route.
- **Reserved own funds** (decision 43). An unpaid demand of which the Pop is
  debtor reserves that amount: the loads of a tick are scaled to the
  unreserved own funds, and `F` in the wallet split excludes it.
- **Validation** (spec 50 §Stage 5): `E_SPENDING_NEEDS_INVALID`,
  `E_CHANNEL_NEEDS_INVALID`, `E_ATTRITION_OUT_OF_RANGE`,
  `E_POP_FUNDS_REF_INVALID` (extended), `E_POP_SETTLEMENT_INVALID`,
  `E_FUNDING_RAIL_UNBOUND`, `E_OPENING_CASH_SHORT`; `W_NEED_UNSERVED`;
  `W_BALANCE_NOT_FUNDED` now looks for a rule triggered by
  `sd_load_rail_to_issuer`. A settlement demand id is a valid trigger of a
  later demand in any profile and of an asset-transfer rule.
- **Conservation** (spec 32): every tick, Δ(every container, Pop own-funds
  and `MAL` containers included) = income.
- **Events and snapshots** (spec 52 §Stage 5): Pop entries lose `mal_count`
  and gain `wallet_funds_total`, `mal_wallet_share` and, per link,
  `wallet_share`, `active_count`, `dormant_count`, `daily_attrition`;
  `transaction_intent_event` for a `Spend` / `Return` carries `geography`,
  `category`, `presence` and, from the channel onward, `mcc`, `threeds_rate`;
  `settlement_demand_event` carries `pop_id`; `Load` outcomes name the rail;
  the `mal` snapshot object carries `container_balance` and no population
  fields; channel snapshots list `served_needs`. The containers payload lists
  the Pop and `MAL` containers with their party as `agent_id`.
- **TUI** (spec 60 §View A, Stage 5): the Pop block shows `wallet=`,
  `mal_share=` and, per instrument, `active=`, `dormant=`, `share=`; the
  `MAL` row shows no population and a `sink_balance=`; a spend line in the
  pipeline log shows `need=category/presence/geography` and `mcc=` once
  coded; a `Load` outcome line names the rail (`at=vendor/product`).
- **Configs.** `configs/prototype_v3_runtime_example.yaml`: a second issuer
  (Vendor Beta) on the same scheme, processor and rail; four spending needs,
  the overseas travel need served by no channel; `served_needs` and a
  `coding_table` on the merchant channel; the Stage 5 demands at the rail and
  the issuer profile; `daily_attrition` on both links. From a cold start both
  cards and `MAL` receive spend from tick 2 and each need keeps its mix.
  `tests/fixtures/v3_pipeline_full.yaml`: the same demands and coding; the
  Pops start with settled opening balances and no own funds, so the Stage 1
  and 2 tests keep their quantities (each pop_main need has `avg_ticket`
  22.5 / 1.2). `prototype_v0.yaml` and the v2 example gain one need each.

### Implementation choices worth knowing

- The built-in containers share the `ContainerBalanceStore`, keyed by the
  party's id as `product_id` (`pop_own_funds`, `mal_sink_container`). The
  Pop's `own_funds` is a property over the store; income is an immediate
  adjustment, not a transfer event.
- Demand-triggered items run at the products of the accruing chain (its
  instrument, origin, issuing product and the products bound in the
  instrument's `entity_roles`), with the chain's intent context, so two
  issuers on one rail never run each other's follow-ups. Opposite demands
  that net to zero in one invoice are treated as settled: their follow-ups
  run at emission.
- A key re-emitted on the same date (a same-day follow-up) gets an invoice
  id suffix `_rN`. The settlement pass is capped at 64 rounds and emits an
  operator message if it hits the cap.
- The `Load` request count is `active_count × daily_load`; the target gap is
  sized by `onboarded_count` (spec 31 §Stage 5, "onboarded_count still sizes
  the Load target"). A Pop skips a `Load` for an instrument with no balance
  container or no bound rail.
- A short balance is served in need order, not apportioned across needs
  (ADR-0005 known simplification): later needs of the tick decline with
  `INSUFFICIENT_BALANCE` while earlier ones pass in full.
- Criterion 13 of the handoff ("raising one instrument's target lowers the
  other instrument's share") holds when own funds are modest next to the
  balances. With large unloaded own funds the higher target drains `F`
  faster than it raises `W`, and the other card's share of realised spend
  can edge up while `MAL`'s falls. The split is `B_i / W` as decision 31
  states; the test uses a world where `F` is small.

### Retired (no flag, no fallback)

- Exclusive onboarding and `MAL` mass (`GenericPop.mal_count`,
  `resolved_share`, the onboard limit by `MAL` mass, `E_ONBOARDED_TOTAL_INVALID`,
  the snapshot `mal_count`, `pop_count`, `population_share` fields).
- The Stage 4 load limit and `MAL` limit; the per-instrument spend demand
  from `onboarded_count`; the single `daily_transact_count` /
  `daily_transact_amount` demand.
- `ctx.pop.own_funds`, the `_OwnFundsEndpoint`, and every asset-transfer rule
  that named it; the rule that an accepted `Load` credits the balance in the
  same `Transact()`; `Load` routed through the issuer (`Load-Funding`).
- `MAL` absorption that reduced own funds with no settlement demand.
- Tests asserting any of the above: `tests/test_market_at_large.py` keeps
  only the `MAL` contracts that survive Stage 5; the Stage 1–3 files were
  migrated to one spending need per world, `pop_count`-sized demand and the
  rail-settled `Load`.

### Known Stage 5 simplifications (from ADR-0005 §Consequences)

- Funding is same-day over one stand-in rail; a short balance is served in
  need order; the instrument balance is one stock per Pop segment; `MAL` has
  no attractiveness model; no offboarding and no resurrection of dormant mass;
  MCC and 3DS are carried, not priced.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | Spending needs, the wallet split, attrition and the `MAL` pieces live in `engine/agents/pop.py`. `engine/pipeline/executor.py` gained settlement mechanics only (parties, demand-triggered items, the repeating pass); it creates no intent and reads no Pop behaviour knob (`tests/test_share_of_wallet.py::test_unmatched_need_is_absorbed_in_full_and_never_enters_the_pipeline`, `::test_mal_absorption_is_a_settlement_demand_paid_from_own_funds`). |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §Stage 5 §GenericPop defines needs, the split, the Load pass and attrition; the channel's `coding_table` is transport metadata (decision 34), applied in `PipelineExecutor.route_root` after the Pop has decided the spend; `MAL` adjudicates nothing. |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `spending_needs[]`, `daily_attrition`, `load_target_amount`, `daily_load`, `daily_withdraw`, `own_funds` are Pop / link config. `served_needs` and `coding_table` are channel product config and select or label, never size, a spend. Profiles gained settlement demands and transfer triggers only (`::test_pop_outcome_and_fees_do_not_depend_on_coding`). |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `::test_need_requested_amount_and_count`, `::test_funds_split_30_70_keeps_each_need_mix_on_both_instruments`, `::test_mal_receives_its_funds_share_of_every_matched_need`, `::test_return_follows_accepted_spend_of_the_same_need`, `::test_load_is_not_spendable_in_its_own_tick`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Every `transaction_intent_event` still carries one of the five Pop root kinds; the new settlement events (`sd_load_*`, `sd_withdraw_*`, `sd_mal_absorb`) are consequences of accepted roots, carry the Pop of their chain and create no spend (`::test_load_settles_pop_to_rail_then_rail_to_issuer_then_credits_the_row`, `::test_withdraw_chain_issuer_to_rail_then_rail_to_pop`, `::test_snapshots_and_events_carry_stage5_fields`). |

Full suite at delivery: 480 passed.

---

## ADR-0005 Stage 4 — Market At Large

**Handoff:** `docs/spec/80-market-at-large-stage4-handoff.md` (ADR-0005 decisions 6, 7,
29 and 30; 29–30 accepted by the owner 2026-12-24).
**Delivered:** 2026-12-26.

### What changed

- **`MAL` (Market At Large) exists in every world** (spec 11 §MAL, spec 31
  §Stage 4 contracts). It is a built-in `mesa.Agent`, exactly one per world,
  iterated after the vendors and before the Pops in both phases; its own turn
  does nothing. Optional `world.mal` names it (`mal_id` default `MAL`,
  `mal_label` default `Market At Large`). It is not a vendor: no products, no
  profile, no gates, no control command, no random draw, not in any command
  target list. It is the **terminal** sink: it plugs into nothing, unlike the
  path sinks that sit on a route.
- **`MAL` mass is derived**: `pop_count − Σ onboarded_count` over a Pop's
  instrument links (`GenericPop.mal_count`). It is never stored.
- **Exclusive onboarding** (decision 29). A unit of population is on `MAL` or
  on exactly one resolved instrument. The `Onboard` requests of one
  `Onboard()` call are computed per link as before and then limited by the
  `MAL` mass at the start of the call; if together they exceed it, every link
  is scaled by the same factor. `Σ onboarded_count <= pop_count` holds at
  config load (`E_ONBOARDED_TOTAL_INVALID`) and at every tick. Once `MAL` is
  empty the Pop emits no onboarding traffic. Nothing returns population to
  `MAL`.
- **Own funds are shared per capita** (decision 30). After income the Pop fixes
  two limits from own funds at that moment, with `r = Σ onboarded_count /
  pop_count`: the loads of the tick are scaled to the **load limit**
  `own_funds × r`, and `MAL` absorbs at most the **`MAL` limit**
  `own_funds × (1 − r)`.
- **The `MAL` pass** runs last in each Pop's `Transact()` (after income,
  `Load`, `Spend`/`Return`, `Withdraw`): demand is `MAL mass × daily_active ×
  (daily_transact_count, daily_transact_amount)` at the Pop's own parameters;
  the absorbed amount is `min(demand amount, MAL limit)` and the count is
  scaled by the same factor. The Pop calls `MarketAtLarge.AbsorbFromPop`,
  reduces its own funds and records one outcome (`action_type = Transact`,
  `intent_kind = Absorb`, `vendor_id = mal_id`, `product_id` null, no
  instrument fields, reason `OK_MAL_ABSORBED`). A pass with zero demand
  records nothing. No `Return` follows, and no intent, fee, settlement demand,
  posting or transfer is produced: the pipeline does not know `MAL`.
- **Conservation** (spec 32): money is created only by income and destroyed
  only by absorption. Every tick, Δ(all Pops' own funds + all container
  balances) = income − absorbed; the cumulative `MAL` amount closes the
  identity.
- **Validation** (spec 50 §Stage 4): `E_MAL_ID_INVALID` (empty `mal_id`, or
  equal to a `vendor_id`), `E_ONBOARDED_TOTAL_INVALID` (links together exceed
  `pop_count`; a single oversized link still gives `E_ONBOARDED_COUNT_INVALID`).
  A link that names `mal_id` as its vendor fails with the existing
  target-missing codes; a control command addressed to `mal_id` is ignored
  like one for an unknown vendor.
- **Events and snapshots** (spec 52 §Stage 4): `state_snapshot` gains a
  top-level `mal` object (`mal_id`, `mal_label`, cumulative and committed-tick
  `absorbed_txn_count` / `absorbed_amount`, plus `mal_count`, `pop_count`,
  `population_share` and per-Pop rows for the View A row) and `mal_count` on
  every Pop entry; `tick_committed` reports `absorbed_txn_count` /
  `absorbed_amount` apart from the `transact_*` totals of resolved products.
  Counts are integers, amounts at `amount_scale_dp` (money objects in v2 mode).
- **TUI** (spec 60 §View A, Stage 4): a `Market At Large (MAL)` row apart from
  the vendor roster shows population on `MAL` with its share and the absorbed
  spend (cumulative and for the tick); it has no gates and no drill-down and
  is not in the command-target list. The Pop block shows `on_mal=`; the
  `tick_committed` log line shows `absorbed=`.
- **Configs.** The default config and the fixture run unchanged: every shipped
  Pop starts wholly on `MAL` (`onboarded_count: 0`), so from a cold start
  `MAL` absorbs spend in the first tick and its population share falls as the
  issuer onboards (default world: 95.9% → 91.9% → 87.7% over three ticks).

### Implementation choices worth knowing

- The emitted `mal_count` of a Pop is `pop_count − Σ emitted onboarded_count`,
  so the identity holds in integers on the wire; internally it is the float
  complement.
- `MarketAtLarge.snapshot` carries `mal_count`, `pop_count` and
  `population_share` (a float in `[0, 1]`, the same convention as the Stage 5
  shares) beyond the fields spec 52 lists, so the TUI need not derive them.
- The `MAL` limit is additionally capped by own funds at the time of the pass
  (a no-op by construction, since loads cannot exceed the load limit); the
  absorbed amount keeps float precision internally like every other stock.
- The per-link cap `min(pop_count × daily_onboard, remaining)` of Stage 3 is
  subsumed by the `MAL` mass limit and no longer appears separately.

### Retired (no flag, no fallback)

- Onboard requests limited only per link; loads limited by the whole of own
  funds; a world in which the sum of a Pop's `onboarded_count` can exceed
  `pop_count`; the Stage 3 own-funds identities that ignored absorption
  (`tests/test_funding_and_balances.py` now nets out the `Absorb` outcomes).

### Known Stage 4 simplifications (replaced by Stage 5 or open)

- Exclusive onboarding: a Pop cannot leave an instrument quietly for `MAL`,
  and pop mass never returns to `MAL` (issuer offboarding is ADR-0005 open
  question 8).
- `MAL` has no attractiveness, pricing or marketing model; it competes through
  population and the per-capita share of own funds only.
- No refunds of absorbed spend; one `MAL` per world.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/` is untouched by Stage 4. `MAL` mass, the load / `MAL` limits and the absorbed demand are computed in `engine/agents/pop.py` only; `engine/agents/mal.py` only accumulates what it is handed (`tests/test_market_at_large.py::test_absorbed_spend_is_one_outcome_and_no_pipeline_event`). |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §Stage 4 §GenericPop defines the onboarding limit, the two limits and the `MAL` pass; `MarketAtLarge` adjudicates nothing (`AbsorbFromPop` accepts the full quantity, no gate, no friction). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | Stage 4 adds no Pop parameter: `MAL` absorbs at the Pop's own `daily_active`, `daily_transact_count`, `daily_transact_amount`. `world.mal` carries only `mal_id` / `mal_label`. No profile key changed. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_market_at_large.py::test_onboard_requests_are_limited_by_mal_mass_and_scaled_together`, `::test_own_funds_are_split_per_capita_between_loads_and_mal`, `::test_mal_absorbs_demand_at_pop_parameters_capped_by_its_limit`, `::test_mal_absorption_makes_no_pseudo_random_draw`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Absorbed spend emits exactly one `action_outcome` per Pop and tick and no pipeline event; every `transaction_intent_event` still carries one of the five Pop root kinds (`::test_absorbed_spend_is_one_outcome_and_no_pipeline_event`, `::test_events_and_snapshots_carry_stage4_fields`). |

Full suite at delivery: 442 passed.

---

## ADR-0005 Stage 3 — Funding and balances

**Handoff:** `docs/spec/79-funding-and-balances-stage3-handoff.md` (ADR-0005 decisions
4 and 22–28, reviewed by the owner 2026-12-24; 27 changed: no offboarding).
**Delivered:** 2026-12-25.

### What changed

- **Two stocks, not one** (spec 32). Every Pop has **own funds** (`own_funds`
  is required config: `opening_amount` and `daily_income` per unit of
  `pop_count`), fed by exogenous income at the start of every `Transact()`.
  The **instrument balance** is held at the issuer, per Pop, as the Pop's row
  of the instrument's `balance_container_ref`: a **context-scoped** value
  container whose path contains `{ctx.pop}`. The Pop reads balance and
  available balance from the issuer and stores no copy.
- **Five Pop-emitted roots.** `Onboard` in `Onboard()`; then in `Transact()`,
  per Pop and in fixed order: income, `Load` for every instrument link,
  `Spend`/`Return`, `Withdraw`. `Onboard`, `Load` and `Withdraw` are addressed
  to the instrument (`instrument` = `origin` = the instrument, `message_kind`
  absent), matched in its profile, forwarded and adjudicated like any root.
  `Onboard` carries population as its count and zero amount; count-based
  drivers apply to it, amount-based drivers yield zero and emit nothing.
- **Load and Withdraw** follow the Pop's link parameters (`load_target_amount`,
  `daily_load`, `daily_withdraw`, `opening_balance`). The loads of one tick
  are scaled by one factor so that together they never exceed own funds.
  `ctx.pop.own_funds` is the asset-transfer endpoint for the Pop's own funds:
  same-day, all-or-nothing, never below zero. The issuer's profile authors the
  movements: `Load` own funds → balance, `Withdraw` balance → own funds, and
  the purchase and refund clearings between the balance and the issuer's
  settlement container.
- **The issuer approves against the available balance** (balance − holds):
  own ratio for a `Spend` approval is `(1 − friction) × min(1, available /
  requested)`. The friction draw is made whenever the gates are open, whatever
  the balance; a short balance gives `INSUFFICIENT_BALANCE`. A `Return` and a
  clearing are never checked against the balance. `Withdraw` is limited to the
  available balance; `Load` to an instrument without a balance container is
  `NO_BALANCE_CONTAINER`.
- **Approval needs the instrument.** A `Spend` approval whose synchronous
  route does not include the instrument is rejected with
  `INSTRUMENT_NOT_ON_ROUTE`. A config without a pipeline still loads; its
  Pops onboard and never spend.
- **Funding rail.** A fifth Rest-of-World sink (`vendor_funding_row` /
  `prod_bank_transfer`) receives one synchronous leg of every `Load` and
  `Withdraw`; its gates can stop them and it bills the issuer per load. The
  money itself moves same-day between own funds and the balance.
- **No offboarding.** Customers leave quietly through `daily_load` and
  `daily_withdraw`; nothing lowers `onboarded_count` (ADR-0005 decision 27).
- **Events and snapshots** (spec 52 §Stage 3): `action_outcome.intent_kind` is
  one of the five root ids, with `vendor_id`/`product_id` naming the instrument
  for issuer-directed roots; `transaction_intent_event` for `Onboard`, `Load`,
  `Withdraw` and their legs; `value_transfer_event.pop_id` when an endpoint is
  the Pop's balance or own funds; Pop snapshots carry `own_funds`,
  `daily_income` and per link `instrument_balance`, `available_balance`,
  `held_amount`, `load_target_amount`, `daily_load`, `daily_withdraw`;
  instrument snapshots carry `customer_balance_amount`; container rows carry
  `pop_id` (one row per Pop for a context-scoped container); `tick_committed`
  carries `income_amount`, `loaded_count/amount`, `withdrawn_count/amount`,
  `onboarded_count`.
- **Validation** (spec 50 §Stage 3): `E_POP_OWN_FUNDS_INVALID`,
  `E_POP_LINK_AMOUNT_INVALID`, `E_BALANCE_CONTAINER_INVALID`,
  `E_CONTEXT_CONTAINER_MISUSE`, `E_POP_FUNDS_REF_INVALID`,
  `E_OPENING_BALANCE_WITHOUT_CONTAINER`; `E_RATE_OUT_OF_RANGE`,
  `E_AMOUNT_CURRENCY_*` and `E_PIPELINE_INTENT_ID_RESERVED` extended;
  `W_INSTRUMENT_NO_BALANCE_CONTAINER`, `W_BALANCE_NOT_FUNDED`,
  `W_POP_NEVER_LOADS`; `W_SPEND_ROUTE_MISSES_INSTRUMENT` now means every such
  spend is rejected. The static route walk also walks `Onboard`, `Load` and
  `Withdraw` from every known instrument link.
- **Engine.** `ContainerBalanceStore` is keyed `(product_id, container_ref,
  pop_id)`; products read balances through a bound store; asset transfers
  resolve endpoints (ordinary container, Pop row, own funds); the executor
  tallies loaded and withdrawn totals; zero-amount postings and transfers are
  not emitted.
- **Migrated in place:** `configs/prototype_v3_runtime_example.yaml` (own
  funds 200 per unit and income 30 per unit per tick, target balance 100 per
  onboarded unit loaded at 25% of the gap per tick, no customer-funds seed,
  funding rail with a per-load fee, processor card-issue fee);
  `tests/fixtures/v3_pipeline_full.yaml` (both Pops load fully each tick);
  `configs/prototype_v0.yaml` and `configs/prototype_v2_foundations_example.yaml`
  (own funds; their Pops onboard and never spend). The TUI shows own funds and
  per-instrument balances in the Pop block, the customer balance on
  instrument rows, income / loaded / withdrawn on the tick line, and one
  Accounts row per Pop.

### Implementation choices worth knowing

- The Pop floors requested `Load` and `Withdraw` amounts to `amount_scale_dp`,
  and the instrument floors the available balance before computing the
  balance factor, so an approved amount never exceeds the stock it is drawn
  from once the transfer rounds it. Everything else keeps float precision
  internally.
- `GenericProduct` is treated as an instrument class too (it may carry
  `balance_container_ref`); sink classes never are.

### Retired (no flag, no fallback)

- Onboarding adjudicated outside the pipeline (`onboard_product`); the seeded
  customer-funds balance in every shipped config and fixture; spend that no
  balance limits; acceptance of a `Spend` whose route misses the instrument;
  `intent_kind` values other than the five root ids.

### Known Stage 3 simplifications (replaced by later stages or open)

- The instrument balance is one stock per Pop segment, so declines for
  insufficient balance appear only when the whole segment runs short
  (ADR-0005 open question 7).
- One sink stands in for every funding rail; funding is same-day and never
  rests on the rail. No interest, overdraft, value-dated funding.
- No `MAL` and no share of wallet (Stages 4 and 5). No offboarding.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/executor.py` routes the roots it receives and the clearings of recorded authorizations; it reads no Pop knob (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_executor_has_no_intent_synthesis`). `daily_load`, `load_target_amount`, `daily_withdraw`, `daily_income` are read only in `engine/agents/pop.py`. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §Stage 3 §GenericPop defines `Onboard`, `Load`, `Spend`, `Return` and `Withdraw` generation; the issuer only adjudicates (spec 33 §Issuer-directed roots). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `own_funds.*` and `product_links[].load_target_amount` / `daily_load` / `daily_withdraw` / `opening_balance` live on `world.pops[]`; profiles carry only routing and money-movement rules. `TransactionIntentConfig` keeps `extra="forbid"`. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_funding_and_balances.py::test_load_request_follows_target_gap_and_zero_is_not_emitted`, `::test_withdraw_empties_the_balance_and_quietly_stops_the_spend`, `::test_onboard_is_a_root_intent_with_population_count_and_zero_amount`, `::test_no_offboard_exists_and_onboarded_count_never_falls`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Every `transaction_intent_event` of the five roots shares the `root_intent_id` and `root_tick_id` of a Pop-emitted root; every `value_transfer_event` is an authored profile rule triggered along such a root (`::test_events_and_snapshots_carry_stage3_fields`, `::test_money_is_conserved_every_tick`). |

Full suite at delivery: 416 passed.

---

## ADR-0005 Stage 2 — Message patterns

**Handoff:** `docs/spec/78-message-patterns-stage2-handoff.md` (ADR-0005 decisions
16–21, reviewed by the owner 2026-12-24).
**Delivered:** 2026-12-25.

### What changed

- Every channel (`SinkChannelProduct`) declares a **`message_pattern`**:
  `single_message` or `dual_message`. There is no default. `dual_message`
  requires `capture_delay_days` (integer `>= 1`) and accepts `capture_rate`
  (`0..1`, default `1.0`). Pattern parameters are channel product config and
  never appear in pipeline profiles.
- The channel turns a Pop's `Spend` / `Return` into **channel messages** with
  reserved ids, and its profile is matched against those ids: `Spend` /
  `Return` (`financial`) under `single_message`; `Spend-Authorization`,
  `Spend-Clearing`, `Return-Authorization`, `Return-Clearing` under
  `dual_message`. A profile may carry all six entries and serve both patterns.
- **Authorization chain** (dual message, tick of the root): decides the root,
  moves no money, records the authorized quantity in the new
  `authorized_transact_count` / `authorized_transact_amount` counters of every
  product on the chain, opens a **hold** at the instrument for a `Spend`
  (`RetailPayment-Card-Prepaid.held_amount`, per Pop), and leaves an **open
  authorization** at the channel. The Pop receives the authorized quantity.
- **Clearing chain** (dual message, `capture_delay_days` ticks later): submitted
  by the channel from `VendorAgent.Transact()`, before any Pop transacts, as
  its own synchronous chain. Stopped only by gates, makes no pseudo-random
  draw. Clears `authorized × capture_rate` for a `Spend` (a `Return` clears in
  full), commits it to the successful counters, runs the rules triggered by
  clearing ids with the clearing tick's accrual dates, and releases the hold
  of the authorization in full. A clearing stopped by a closed gate stays open
  and is resubmitted every tick (each attempt emits `rejected` events); it
  clears exactly once after the gate reopens. A clearing of zero quantity
  still releases the hold and closes the authorization.
- **Refunds follow the channel's pattern.** At a dual-message channel a
  `Return` is authorized in the tick of the `Spend` (declined only by gates,
  the instrument included; never reduced by friction; no hold) and cleared in
  full after the delay. At a single-message channel it stays one `financial`
  chain.
- **Friction** applies to the approval message of a `Spend` only
  (`authorization` or `financial`), never to a clearing or to a `Return`. The
  Stage 1 rule "friction when `root_kind` is `Spend`" is retired.
- **Events and snapshots** (spec 52 §Stage 2): `transaction_intent_event` carries
  `message_kind` and `root_tick_id`, and on clearings `authorized_txn_count` /
  `authorized_amount`; a clearing repeats the `root_intent_id` of its
  authorization and is emitted as `original_incoming` with `intent_id =
  Spend-Clearing` / `Return-Clearing`. `action_outcome` carries
  `message_pattern`. Product snapshots carry the authorized counters; channel
  snapshots `message_pattern`, `capture_delay_days`, `capture_rate` and open
  (refund) authorization count and amount; instrument snapshots `held_amount`.
  `tick_committed` reports `spend_authorized_*`, `spend_cleared_*`,
  `return_authorized_*`, `return_cleared_*`.
- **Validation** (spec 50 §Stage 2): `E_CHANNEL_MESSAGE_PATTERN_INVALID`,
  `E_CHANNEL_CAPTURE_PARAM_INVALID`, `E_PIPELINE_INTENT_ID_RESERVED`; the
  static route walk starts from the channel messages of the pattern, each
  walked separately; `W_SPEND_ROUTE_MISSES_INSTRUMENT` is evaluated on the
  `Spend-Authorization` walk and the new `W_CLEARING_ROUTE_MISSES_INSTRUMENT`
  on the clearing walks.
- **Engine:** a `PipelineExecutor` is wired for every config. Without an
  executable pipeline it treats the channel as the terminal and emits no
  pipeline event, which replaces the vendor-side fallback path.
- **Migrated in place:** `configs/prototype_v3_runtime_example.yaml` (server
  default) is dual message with `capture_delay_days: 1`, `capture_rate: 1.0`;
  the acquirer, scheme and processor forward the authorizations; the issuer's
  customer-funds debit and cardholder fee, the scheme's fee and settlement
  demand, and the processor's fee are triggered by clearing ids; the
  refund-side rules by refund clearing ids. `tests/fixtures/v3_pipeline_full.yaml`
  carries a dual-message card channel and a single-message QR channel with a
  second Pop. `configs/prototype_v0.yaml` and
  `configs/prototype_v2_foundations_example.yaml` declare `single_message`.
- **TUI** View A rows show authorized and cleared totals side by side, the
  channel's pattern and open authorizations, and the instrument's held
  amount; the Pipeline log shows the message kind.

### Retired (no flag, no fallback)

- Issuer friction keyed on `root_kind`; a `root_intent_id` shared by every
  instance of a root; a channel without `message_pattern`; a `Return` that
  travels as one message at a dual-message channel; same-day money movement
  and scheme/processor charges in the default world; the vendor's
  no-executor transact path.

### Known Stage 2 simplifications (replaced by later stages)

- The `Return` basis is the authorized `Spend` of the same tick.
- Holds are recorded but do not limit spending (Stage 3).
- No authorization expiry, reversals, partial or multiple captures.
- Seeded customer funds; no `Load` / `Withdraw` (Stage 3); no `MAL` and no
  share of wallet (Stages 4 and 5).

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/executor.py` routes roots it receives from `VendorAgent.handle_transact_from_pop` and clearings of authorizations the channel recorded from those roots; it reads no Pop knob and carries no capture rate or delay (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_executor_has_no_intent_synthesis`). `capture_rate` / `capture_delay_days` are channel product behavior, read from the channel product, never from a profile. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §GenericPop (channel-directed) and §Stage 2 §GenericPop define `Spend` / `Return` generation; `SubmitDueClearings()` is a derivative of a Pop-emitted root (ADR-0005 decision 18, spec 31 §Stage 2 §VendorAgent). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `refund_to_purchase_ratio`, `daily_active`, `daily_transact_*`, `channel_links[].spend_share` live on `world.pops[]`; `message_pattern`, `capture_delay_days`, `capture_rate` live on the channel product (`world.vendor_agents[].products[]`). `TransactionIntentConfig` keeps `extra="forbid"` (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_models_forbid_behavior_fields`). |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_message_patterns.py::test_clearing_events_correlate_with_their_authorization` (a clearing produces no `action_outcome` and repeats the Pop root's `root_intent_id`), `::test_capture_parameters_do_not_change_the_authorization_series`, `tests/test_channel_routing.py::test_pop_never_addresses_an_instrument_for_spend_and_no_links_means_no_spend`, `tests/test_pipeline.py::test_adr0003_pop_emits_only_purchase_when_ratio_zero`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Every `transaction_intent_event`, authorization and clearing alike, shares the `root_intent_id` and `root_tick_id` of a Pop-emitted root and carries the Pop's context (`tests/test_message_patterns.py::test_authorization_chain_emits_five_events_with_one_root`, `::test_root_intent_ids_are_unique_per_root_instance`, `::test_events_and_snapshots_carry_stage2_fields`). |

Full suite at delivery: 367 passed.

---

## ADR-0005 Stage 1 — Channel-directed spend and scheme-mediated routing

**Handoff:** `docs/spec/77-channel-routing-stage1-handoff.md` (ADR-0005, accepted 2026-12-23).
**Delivered:** 2026-12-25.

### What changed

- The Pop spends at a **channel** (`SinkChannelProduct`) with an instrument it
  holds. The spend travels channel → acquirer → scheme → processor → issuer as
  one synchronous, same-day clearing chain. The pop→issuer transact path is
  retired for every config; there is no schema gate and no fallback.
- `world.pops[].channel_links[]` (channels used, with `spend_share`) joins
  `product_links[]` (instruments held). `Spend` and `Return` are the fixed
  Pop-emitted root ids.
- Every intent carries an **intent context** (root kind, pop, instrument,
  origin, upstream). Profiles may name parties through `ctx.instrument`,
  `ctx.instrument.<role>`, `ctx.upstream` and `ctx.origin`; the scheme and
  processor bill whichever issuer's card was used.
- **Chained routing** with exact `intent_id` matching to any depth. The
  `refund` substring convention is retired.
- **Acceptance ratio** along the synchronous path replaces all-or-nothing
  gating: one accepted quantity is committed on every product of the route and
  returned to the Pop, so Pop outcome and root intent always agree. A closed
  product anywhere on the route fails the spend at the channel in the same tick
  (`SYNC_SUBDEP_FAILED:<reason>`).
- `root_intent_id` is unique per root instance (tick, Pop, instrument, origin,
  root kind).
- New validation set (spec 50): ten hard codes, three warnings, and a static
  route walk with cycle detection.
- Shipped configs and the test fixture were migrated in place
  (`configs/prototype_v3_runtime_example.yaml` stays the server default).

### Known Stage 1 simplifications (replaced by later stages)

- Single clearing message; no authorization (Stage 2).
- Seeded customer funds; no `Load` / `Withdraw`; spend is not limited by
  balances (Stage 3).
- No `MAL` and no share of wallet (Stages 4 and 5).
- A `Spend` whose route does not reach the instrument is still accepted at the
  channel (`W_SPEND_ROUTE_MISSES_INSTRUMENT`); Stage 3 rejects it.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/executor.py` only routes roots it receives from `VendorAgent.handle_transact_from_pop`; it reads no Pop knob (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_executor_has_no_intent_synthesis`). The `refund` substring branch was removed. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §GenericPop (channel-directed) defines `Spend` / `Return` generation; routing config only relabels (ADR-0005 §Reading of ADR-0003). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `refund_to_purchase_ratio`, `daily_active`, `daily_transact_*`, `channel_links[].spend_share` live on `world.pops[]`. `TransactionIntentConfig` keeps `extra="forbid"` and `E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN` (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_models_forbid_behavior_fields`, `::test_v4_pipeline_source_volume_ratio_field_rejected`). |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_channel_routing.py::test_pop_never_addresses_an_instrument_for_spend_and_no_links_means_no_spend`, `::test_return_volume_equals_accepted_spend_times_ratio_same_tick_same_channel`, `tests/test_pipeline.py::test_adr0003_pop_emits_only_purchase_when_ratio_zero`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Every `transaction_intent_event` shares the `root_intent_id` of a Pop-emitted root and carries the Pop's context (`tests/test_channel_routing.py::test_one_spend_produces_five_intent_events_sharing_one_root`, `::test_events_and_snapshots_carry_channel_directed_fields`). |

Full suite at delivery: 319 passed.
