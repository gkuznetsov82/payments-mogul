# Payments Mogul — Agent Instructions

This file is read automatically by every Claude Code session and subagent.
It contains hard constraints and orientation that must be respected before any code is written or modified.

---

## What this project is

A game-shaped simulation platform for the retail payments industry.
Vision: "Dwarf Fortress of payments." Users build virtual payment companies and observe emergent P&L from strategic decisions.
Full pitch and non-goals: `docs/spec/00-overview.md`.

---

## Role boundaries (persistent)

This project uses a strict separation of responsibilities:

- **Codex agent (this assistant)**
  - Acts as **System Architect + Business Analyst** only.
  - Owns requirements analysis, spec authoring/refinement, versioning strategy, and acceptance criteria definition.
  - Must **not** implement runtime/code/config changes.
  - Must **not** run tests. Delivery review reads the handoff, the specs, the code, and the implementer's recorded test and measurement results.
  - Must **not** propose implementation task breakdowns unless explicitly requested for Claude handoff.
- **Claude**
  - Owns all software implementation work: code, config wiring, tests, and runtime behavior changes.
  - Executes only against approved numbered specs and explicit handoff notes.

**Spec agent stops at the handoff (hard rule)**

- Unless you are Claude Code, or the user explicitly tells *you* to implement, you are the spec agent. Write specs and handoff notes, then stop.
- "Hand off to Claude" means: write the handoff note and give the user its path. Do **not** launch a subagent or any tool that implements it.

If there is ambiguity between spec intent and implementation detail, route back to spec clarification first.

---

## No branching — everything goes to `main` (until further notice)

Set by the project owner on 2026-12-22. Applies to every agent and session.

- Commit all work directly to `main` and push to `origin/main`.
- Do **not** create feature branches, pull requests, or side branches of any kind.
- If a session starts on another branch, or a tool creates one automatically, switch to `main` before making changes. If you cannot, stop and tell the user.
- Reason: the project has no users and no stable releases yet, so branch reconciliation costs more than it protects.
- Only the project owner lifts this rule, by explicit instruction.
- **Exception, owner 2026-12-27 (ADR-0009):** web-client implementation is committed on branch `web-client` and pushed to `origin/web-client`. Specs for that work still land on `main`. Do not merge `web-client` to `main` until the owner says so. Every other workstream stays on `main`.
- **Exception ended, owner merge 2026-12-31 (ADR-0012):** World Builder editor work was committed on branch `world-builder`. The owner merged that branch to `main` on 2026-12-31. Later World Builder specs and implementation land on `main`.

---

## No backward compatibility — retire, do not gate (until first release)

Set by the project owner on 2026-12-23. Applies to every agent and session, specs and code alike.

- When a spec or ADR changes a contract, the new contract **replaces** the old one in place. Retire the old schema and behavior.
- Do **not** add schema-version gates, feature flags, fallback branches or shims whose purpose is to keep an older config or behavior working.
- Do **not** keep old configs, fixtures or tests alive unchanged. Migrate them to the new contract, or delete them.
- Existing `pipeline_schema_version` values (`v2_foundations`, `v3_runtime`) stay as they are. Do not add a new value to mark a change of semantics.
- Reason: the project has no users and no releases yet, so carrying old schemas forward wastes effort and complicates the engine.
- This is held back until at least the first release, when backward compatibility starts to matter. Only the project owner lifts this rule, by explicit instruction.

---

## No hardcoding of world behavior

Set by the project owner on 2026-12-26. Applies to every agent and session, specs and code alike.

- Behavior that can differ by contract belongs in configuration, or in a general rule the engine applies to every case of that kind.
- Do **not** hardcode vendor ids, product ids, pop ids, demand ids, fee ids, or scenario-specific exceptions into engine logic, specs, or handoffs.
- A stable contract token is allowed when the spec names it as the contract itself: a validation code, a root intent id, a required field name. Using that token to switch on one world's parties or one rail's demands is hardcoding.
- If a rule seems to need a list of known ids, stop and put the choice on the config instead.
- Reason: the world is meant to be authored. A hardcoded exception works for the shipped example and fails for the next rail, issuer, or demand.

---

## Read the specs before touching code

Specs live in `docs/spec/` (flat numbered files). Read them in this order for any implementation work:

1. `docs/spec/00-overview.md` — pitch, glossary, doc map, conflict rules
2. `docs/spec/01-principles.md` — Sterman-style modeling rules; what NOT to simulate
3. `docs/spec/30-architecture.md` — tick model, play modes, determinism, pause/resume/next-day
4. `docs/spec/31-agents.md` — agent contracts (VendorAgent, GenericPop, GenericProduct)
5. `docs/spec/33-transaction-pipeline.md` — pipeline phase order within a tick
6. `docs/spec/40-yaml-config.md` — v0 config contract; required sections and fields
7. `docs/spec/50-validation-rules.md` — hard error codes and warnings
8. `docs/spec/51-api-contract.md` — REST control plane and command envelope
9. `docs/spec/52-realtime-ui-protocol.md` — SSE event shapes and delivery rules
10. `docs/spec/60-screen-specs.md` — per-screen UI contracts
11. `docs/spec/71-implementation-roadmap.md` — phases and done criteria
12. `docs/spec/11-scenarios.md` — scenario catalog; prototype_vendor_pop_v1 definition

Domain specs (`20-`–`23-`) for payment rails, fees, regulation, and KPIs as needed.

### Which file wins when specs conflict

1. Numbers and formulas → `21-fee-economics.md` and `40-yaml-config.md`
2. Agent behaviour → `31-agents.md`
3. API and validation → `50-validation-rules.md` and `51-api-contract.md`
4. UI look and IA → `12-ui-ux-spec.md`, `62-design-tokens.md`, `60-screen-specs.md`
5. Recorded architecture choices → a numbered ADR in `docs/spec/72-adr/` beats older narrative
6. `00-overview.md` is authoritative for where topics live

### SESSION-NOTED.md is NOT a spec

`docs/spec/SESSION-NOTED.md` is a conversational handoff file. Do not use it to infer requirements, resolve conflicts, or determine implementation behaviour.

### Unstructured notes are NOT specs

`docs/spec/unstructured-notes/` contains ideation and scratch notes only.
Do not treat files in this directory as implementation-driving requirements, conflict-resolution authority, or runtime behavior contracts.
Promote any accepted decisions from unstructured notes into numbered specs before implementation.

---

## Mandatory tech stack

Every layer must use the prescribed technology. Do not substitute without an ADR.

| Layer | Technology | Notes |
|---|---|---|
| Simulation core | **Mesa** (Python) | `mesa.Model` + `mesa.Agent`; scheduling via explicit sorted iteration with `stable_sorted_ids` policy |
| Validation | **Pydantic v2** | All config models; hard errors raise `ConfigValidationError` with stable codes |
| In-memory state | Python dicts / dataclasses | No external DB for normal play; SQLite for debug history (spec `30`) |
| Config | **YAML** via PyYAML | v0 contract defined in `40-yaml-config.md` |
| API server | **FastAPI** + **Uvicorn** | REST control plane; see `51-api-contract.md` |
| Realtime stream | **SSE** (Server-Sent Events) | ADR-0001 locked this; WebSocket is deferred |
| UI | **React + Tailwind + Recharts** | Industrial / command-center aesthetic; no charting in prototype v1 |
| Text client | **Textual** + **httpx** | TUI for prototype v1; connects to SSE stream |

**Never replace Mesa with a hand-rolled agent loop.** If Mesa's API changes or a limitation is hit, raise it with the user and record the decision in an ADR before deviating.

---

## Tick lifecycle — hard behavioural contract

Every tick `T` must execute exactly these phases in order:

1. `tick_intake_window_opened` — pending commands move to current-tick queue; `intake_open = True`
2. Intake window stays open for `intake_window_ms` (continuous mode) or zero (NextDay mode)
3. `tick_intake_window_closed` — `intake_open = False`; current-tick commands locked
4. `tick_user_inputs_processed` — control commands applied to agent state (gates only; no agent execution)
5. Mesa `model.step()` — `Onboard()` on all agents in stable sorted order, then `Transact()` on all agents in stable sorted order
6. `tick_committed` + `state_snapshot` emitted

Commands received while `intake_open = True` → apply in tick T.
Commands received while `intake_open = False` → apply in tick T+1.

---

## Agent execution rules

- `Onboard()` runs on **all** agents before `Transact()` runs on **any** agent. This is not negotiable.
- Agent iteration order: **stable sorted by domain ID** (`vendor_id`, `pop_id`). Enforced in `PaymentsMogulModel.step()`. Within each phase the position order is vendors, then `MAL`, then Pops.
- **`MAL` (Market At Large, ADR-0005 Stages 4–5)** is a built-in `mesa.Agent`, exactly one per world (`model.mal`), named by optional `world.mal` (`mal_id` default `MAL`, `mal_label` default `Market At Large`). It is **not a vendor**: not in `model.vendors`, no products, no gates, no pipeline profile, no control command, no random draw. It holds no population (Stage 5): it competes through share of wallet. Its `Onboard()` / `Transact()` do nothing; each Pop calls `MarketAtLarge.AbsorbFromPop(pop_id, txn_count, amount)` at the end of its own `Transact()` and accrues the built-in demand `sd_mal_absorb` through the executor. Do not add a switch that turns `MAL` off.
- **The Pop and `MAL` are settlement parties (Stage 5, as changed by ADR-0008).** Each Pop has one built-in cash container (`product_id = pop_id`, ref `pop_cash`) and `MAL` one sink container (`product_id = mal_id`, ref `mal_sink_container`), both registered by `PipelineExecutor` in every world; `ctx.pop` resolves to the Pop of a demand. A banked Pop also holds a claim at its custodian. `pop_own_funds` is retired. Neither built-in container is authored in the world.
- **External/API commands mutate control state only** (e.g. `CloseOnboarding`, `OpenTransacting`). They never directly call `OnboardProduct()` or `TransactProduct()`.
- Pop methods **generate requests**; Vendor/Product methods **adjudicate** accept/reject/success/failure.
- Pops are **stock-flow aggregates**, not individual persons.

---

## Determinism contract

Same `seed` + same `config` + same ordered command stream → identical trajectory.

- `model.random` (Python `random.Random` seeded via `rng=seed` in Mesa 3.5+) is the **sole RNG source**.
- Do not introduce `numpy` random, `os.urandom`, `time`-based seeds, or any other entropy source into simulation logic.
- Wall-clock pacing (speed multipliers, intake window timing) must **not** affect simulation outcomes.

---

## Config validation — stable error codes

These codes must be returned exactly as written. Do not rename or add prefixes.

| Code | Condition |
|---|---|
| `E_SCENARIO_ID_UNSUPPORTED` | `scenario.id != "prototype_vendor_pop_v1"` |
| `E_METHOD_ORDER_INVALID` | `agent_method_order != ["Onboard", "Transact"]` |
| `E_DEBUG_WINDOW_INVALID` | `debug_history_default_ticks > debug_history_max_ticks` |
| `E_WORLD_MISSING_VENDOR` | no `vendor_agents` entries |
| `E_WORLD_MISSING_POP` | no `pops` entries |
| `E_LINK_TARGET_MISSING` | `product_links[]` references unknown `(vendor_id, product_id)` |
| `E_POP_COUNT_INVALID` | `pop_count <= 0` |
| `E_RATE_OUT_OF_RANGE` | `daily_onboard` or `daily_active` outside `[0, 1]`; or a `product_links[]` entry that still authors the retired `daily_load` / `daily_withdraw` |
| `E_FUNDING_CADENCE_INVALID` | `product_links[].loads_per_month` or `withdraws_per_month` negative |
| `E_FUNDING_CADENCE_INVALID` | `product_links[].loads_per_month` or `withdraws_per_month` is negative |
| `E_TXN_PARAM_INVALID` | `daily_transact_amount < 0` (`daily_transact_count` is retired) |
| `E_ONBOARDED_COUNT_INVALID` | `onboarded_count < 0` or `> pop_count` |
| `E_FRICTION_RANGE_INVALID` | friction `min > max` or either outside `[0, 1]` |
| `E_INTAKE_WINDOW_INVALID` | `intake_window_ms < 1` |
| `E_TICK_WALL_CLOCK_INVALID` | `tick_wall_clock_base_ms < 0` |
| `E_INTAKE_EXCEEDS_TICK` | `intake_window_ms > tick_wall_clock_base_ms` (when total > 0) |
| `E_ROUNDING_MODE_INVALID` | `count_rounding_mode` or `amount_rounding_mode` not in the allowed set |
| `E_AMOUNT_SCALE_INVALID` | `amount_scale_dp < 0` |
| `E_START_DATE_INVALID` | `scenario.start_date` not `"today"` or `YYYY-MM-DD` |
| `E_DEFAULT_CURRENCY_INVALID` | `money.default_currency` not ISO 4217 alpha-3 |
| `E_CURRENCY_CATALOG_FORMAT_INVALID` | `currency_catalog.local_file.format` not `yaml`/`json` |
| `E_FX_LOCAL_FORMAT_INVALID` | `fx.sources.local_file.format` not `yaml`/`json`/`csv` |
| `E_FX_POLICY_INVALID` | `fx.source_policy` not in allowed set |
| `E_FX_SOURCE_DUPLICATE` | duplicate `fx.frankfurter_sources[].source_id` |
| `E_FX_SOURCE_REF_NOT_FOUND` | `fx.source_refs` entry has no matching `frankfurter_sources[].source_id` |
| `E_FX_POLICY_SOURCE_MISMATCH` | `fx.source_policy` selects sources that aren't enabled/configured |
| `E_FRANKFURTER_PROVIDER_UNRESOLVED` | Frankfurter source has neither `country_provider_map` nor `default_provider` |
| `E_COUNTRY_CODE_INVALID` | ISO 3166-1 alpha-2 expected (`base_country` / `nager_date.country_code`) |
| `E_WEEKEND_PROFILE_INVALID` | `calendars[].weekend_profile` not in `{sat_sun, fri_sat}` |
| `E_HOLIDAY_POLICY_INVALID` | `calendars[].holiday_source_policy` not in allowed set |
| `E_NON_WORKING_DATE_INVALID` | a value in `non_working_overrides` isn't a valid `YYYY-MM-DD` date |
| `E_CALENDAR_DUPLICATE` | duplicate `calendars[].calendar_id` |
| `E_CALENDAR_NOT_FOUND` | `regions[].calendar_id` references unknown calendar |
| `E_REGION_DUPLICATE` | duplicate `regions[].region_id` |
| `E_REGION_NOT_FOUND` | `world.vendor_agents[].region_id` / `world.pops[].region_id` references unknown region |
| `E_AMOUNT_CURRENCY_WITHOUT_MONEY` | any money-typed Pop field (`daily_transact_amount`, `own_funds.*`, `product_links[].load_target_amount` / `opening_balance`) authored as money-object but `money.default_currency` not set |
| `E_AMOUNT_CURRENCY_MISMATCH` | the currency of any money-typed Pop field ≠ `money.default_currency` |
| `E_INVALID_PRODUCT_CLASS` | `world.vendor_agents[].products[].product_class` not in `{GenericProduct, RetailPayment-Card-Prepaid, SinkProduct, SinkChannelProduct, CustodianProduct}`, or a value of `accepted_instrument_classes` not in that set |
| `E_PIPELINE_SCHEMA_VERSION_INVALID` | `pipeline.pipeline_schema_version` not in `{v2_foundations, v3_runtime}` |
| `E_PIPELINE_PROFILE_DUPLICATE` | duplicate `pipeline.pipeline_profiles[].pipeline_profile_id` |
| `E_PIPELINE_PROFILE_NOT_FOUND` | product `pipeline_profile_id` references unknown profile |
| `E_PIPELINE_ROLE_UNRESOLVED` | profile path/destination references a role not bound in the product's `pipeline_role_bindings` |
| `E_PIPELINE_ROLE_SELECTOR_INVALID` | role selector lacks exactly one of `{agent_id, product_id, local}` |
| `E_VALUE_DATE_POLICY_INVALID` | `value_date_policy` not in spec set |
| `E_VALUE_DATE_OFFSET_REQUIRED` | policy contains `plus_x` but no `value_date_offset_days`/`settlement_value_date_offset_days` set |
| `E_LEDGER_REF_NOT_FOUND` | posting/map references undefined `ledger_ref` |
| `E_CONTAINER_REF_NOT_FOUND` | asset_transfer/map references undefined `container_ref` |
| `E_FEE_TRIGGER_UNKNOWN` | fee or settlement-demand `trigger_ids`, or a posting or asset-transfer `trigger_id`, references unknown intent/outgoing-intent/fee/settlement demand (a Pop root id or a channel message id is a known intent); a fee id in settlement-demand `trigger_ids` is rejected |
| `E_FEE_DRIVER_MISSING` | fee declares neither `count_cost`, `amount_percentage`, nor `formula_ref` |
| `E_FEE_CURRENCY_INVALID` | fee `count_cost.currency` not ISO 4217 alpha-3 |
| `E_LEDGER_NORMAL_SIDE_INVALID` | `normal_side` not `debit`/`credit` |
| `E_MAPPING_MODE_INVALID` | `ledger_value_container_map.mapping_mode` not `one_to_one`/`aggregate` |
| `E_CURRENCY_MODE_INVALID` | `currency_mode` not `inherit`/`fixed_currency`/`fx_convert` |
| `E_CHANNEL_ACCEPTANCE_INVALID` | `accepted_instrument_classes` missing/empty on a `SinkChannelProduct`, or present on any other class |
| `E_CHANNEL_LINK_TARGET_MISSING` | `world.pops[].channel_links[]` references unknown `(vendor_id, product_id)` |
| `E_CHANNEL_LINK_CLASS_INVALID` | `channel_links[]` target is not a `SinkChannelProduct` |
| `E_CHANNEL_LINK_DUPLICATE` | same `(vendor_id, product_id)` twice in one Pop's `channel_links[]` |
| `E_CHANNEL_SHARE_INVALID` | `spend_share` outside `[0, 1]`, or a Pop's `channel_links[].spend_share` sum `> 1` |
| `E_PIPELINE_ROLE_NAME_RESERVED` | an `entity_roles` key begins with `ctx.` |
| `E_PIPELINE_CONTEXT_REF_INVALID` | a `ctx.` reference is not `ctx.instrument`, `ctx.instrument.<role>`, `ctx.upstream`, `ctx.origin`, `ctx.pop` or `ctx.holder`; `ctx.holder` is allowed only in a `path_pattern`; `load_payer` is allowed only as `sd_load_pop_to_rail.debtor_role`; a context reference in `custodian_role` is rejected |
| `E_PIPELINE_CONTEXT_REF_UNRESOLVED` | the static route walk meets a context reference that cannot resolve (`ctx.instrument.<role>` unbound on the instrument; `ctx.upstream` on the root at the origin; a destination resolving to no existing product) |
| `E_PIPELINE_ROUTE_CYCLE` | the static route walk visits the same `(product, incoming intent id)` twice on one path |
| `E_CHANNEL_MESSAGE_PATTERN_INVALID` | `message_pattern` missing on a `SinkChannelProduct`, not `single_message`/`dual_message`, or present on any other class |
| `E_CHANNEL_CAPTURE_PARAM_INVALID` | `dual_message` without `capture_delay_days`; `capture_delay_days` not an integer `>= 1`; `capture_rate` outside `[0, 1]`; or either key on a `single_message` channel or another class |
| `E_PIPELINE_INTENT_ID_RESERVED` | an `outgoing_intent_id` equals a channel message id (`Spend-Authorization`, `Spend-Clearing`, `Return-Authorization`, `Return-Clearing`) or a Pop-emitted root id (`Spend`, `Return`, `Onboard`, `Load`, `Withdraw`) |
| `E_POP_OWN_FUNDS_INVALID` | `own_funds` missing on a Pop, or `opening_amount` / `daily_income` negative |
| `E_POP_LINK_AMOUNT_INVALID` | `product_links[].load_target_amount` or `opening_balance` negative |
| `E_BALANCE_CONTAINER_INVALID` | `balance_container_ref` on a non-instrument class, naming a container not in the product's profile, or naming a container whose path has no `{ctx.holder}` |
| `E_CONTEXT_CONTAINER_MISUSE` | a context-scoped container in `value_container_balances` or as a `settlement_payment_policies[].source_container_ref` |
| `E_POP_FUNDS_REF_INVALID` | `ctx.pop.own_funds` appears anywhere in a profile (retired in Stage 5; the Pop settles as the party `ctx.pop`) |
| `E_OPENING_BALANCE_WITHOUT_CONTAINER` | `product_links[].opening_balance > 0` on a link whose instrument has no `balance_container_ref` |
| `E_MAL_ID_INVALID` | `world.mal.mal_id` is empty or equals a `vendor_id` |
| `E_SPENDING_NEEDS_INVALID` | `spending_needs` missing or empty; a share outside `[0, 1]`; shares not summing to `1`; `avg_ticket <= 0`; `geography` not `domestic`/`overseas`; `presence` not `in_person`/`e_com` |
| `E_CHANNEL_NEEDS_INVALID` | `served_needs` or `coding_table` missing on a `SinkChannelProduct`, present on another class, `coding_table` without `default`, `mcc` not four digits, or `threeds_rate` outside `[0, 1]` |
| `E_ATTRITION_OUT_OF_RANGE` | `product_links[].daily_attrition` outside `[0, 1]` |
| `E_POP_SETTLEMENT_INVALID` | an instrument with a balance container whose rail profile lacks `sd_load_pop_to_rail` or `sd_withdraw_rail_to_pop` (creditor `ctx.pop`), or whose own profile lacks `sd_load_rail_to_issuer` or `sd_withdraw_issuer_to_rail`. `sd_load_pop_to_rail.debtor_role` is `load_payer` when any Pop binds a custodian, and `ctx.pop` when none does |
| `E_FUNDING_RAIL_UNBOUND` | an instrument has a `balance_container_ref` and binds no `funding_rail_product` |
| `E_OPENING_CASH_SHORT` | an issuer's `customer_funds_cash_container` opening amount is below the sum of `opening_balance` on links to that instrument |
| `E_CUSTODIAN_INVALID` | `own_funds.custodian_product` or `correspondent_product` names a missing product, or a product that is not `CustodianProduct` |
| `E_CASH_SHARE_INVALID` | `cash_share` missing when a custodian is bound, outside `[0, 1]`, or not `1` when no custodian is bound and another value is present |
| `E_CORRESPONDENT_UNBOUND` | an issuer instrument has a balance container and does not bind `correspondent_product` |
| `E_CUSTODIAN_CASH_SHORT` | a custodian's opening cash is below the sum of its `deposit_opening_balances[]` |
| `E_CLAIM_SOURCE_INVALID` | a payment policy or asset-transfer rule authors both a claim endpoint and a container ref on the same side, authors neither, or a claim endpoint does not resolve to a holder `claim_ref` at that custodian |
| `E_CLAIM_REF_INVALID` | a holder declares a duplicate `claim_ref` at one custodian, an issuer `settlement_claim_ref` or `fee_claim_ref` does not match `claims[]`, a Pop `claim_ref` is empty, or an opening row names a `(holder_id, claim_ref)` no holder declares |
| `E_HOLDER_CONTAINER_INVALID` | a `{ctx.holder}` container is neither a custodian deposit container nor an instrument balance container; also an instrument with no `balance_container_ref` whose profile declares a `{ctx.holder}` container |
| `E_CREDITOR_RECEIPT_MISSING` | a product that can issue a fee or a settlement demand has no claim and no payment policy that names a receipt for that category |
| `E_CLAIM_CUSTODIAN_INVALID` | `claims[].custodian_role` does not resolve to a `CustodianProduct` |
| `E_CLAIM_OPENING_CURRENCY_INVALID` | a `deposit_opening_balances[]` row omits `currency`, uses a currency other than `money.default_currency`, or the world authors such a row and has no `money` section |
| `E_DEPOSIT_OPENING_INVALID` | `deposit_opening_balances` is authored on a non-custodian, including an empty list, or nested under `pipeline_role_bindings` |
| `E_INVOICE_PARTY_PRODUCT_MISSING` | a fee or settlement demand names a vendor that owns more than one product, and that side does not name the product |
| `E_INVOICE_PARTY_PRODUCT_INVALID` | a fee or a settlement demand names a product that the named vendor does not own |
| `E_FEE_PAYER_MISSING` | a payable fee has no `payer_role` and no binding of that name |
| `E_CUSTOMER_FUNDS_LEDGER_INVALID` | an instrument has a balance container and its profile has no `customer_funds` ledger, that ledger path does not contain `{ctx.holder}`, or the profile has no posting triggered by `sd_load_rail_to_issuer` from `settlement_funds` to `customer_funds` |
| `E_LOAD_FUNDING_UNFORWARDED` | a `CustodianProduct` profile does not forward `Load` as `Load-Funding` to the instrument's funding rail |
| `E_CUSTOMER_FUNDS_CASH_MISSING` | an issuer instrument has a balance container and its profile does not declare `customer_funds_cash_container` |
| `E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID` | a `CustodianProduct` profile does not declare exactly one context-scoped deposit container |
| `E_CUSTODIAN_CASH_MISSING` | a `CustodianProduct` profile does not declare a cash container, or that container is context-scoped |
| `E_POP_CLAIM_OPENING_INVALID` | a banked Pop with `cash_share` below `1` has no matching custodian opening row, or that row's amount is wrong; or `cash_share` is `1` and such a row is authored |
| `E_LOAD_FUNDING_UNTRIGGERED` | a rail that can receive `Load-Funding` does not trigger `sd_load_pop_to_rail` or `fee_funding_rail_load` on `Load-Funding` |
| `E_NETTING_INVALID` | `settlement_demands[].netting` is present and not a boolean |
| `E_NON_PAYMENT_EVENT_TYPE_INVALID` | a sequence step's `event_type` is missing or not `warning` / `penalty` / `disable_tx` |
| `E_NON_PAYMENT_STEP_INVALID` | a step is missing `text`, has a bad date policy or offset, or has `overdue_amount` not above zero |
| `E_NON_PAYMENT_PENALTY_INVALID` | a penalty step lacks an amount driver, has a bad amount, or has recurrence fields that do not match `continue_while_unpaid` |
| `E_NON_PAYMENT_PENALTY_ID_INVALID` | `penalty_fee_id` is missing or collides with a fee or settlement-demand id in the same profile |

Warnings (`W_*`) are non-blocking. Hard errors (`E_*`) must prevent run start.
ADR-0005 warnings: `W_POP_NO_CHANNEL_LINKS`, `W_CHANNEL_NO_ELIGIBLE_INSTRUMENT`, `W_SPEND_ROUTE_MISSES_INSTRUMENT` (evaluated on the `Spend` or `Spend-Authorization` walk; every such `Spend` is rejected at run time with `INSTRUMENT_NOT_ON_ROUTE`), `W_CLEARING_ROUTE_MISSES_INSTRUMENT` (a `Spend-Clearing` or `Return-Clearing` walk of a `dual_message` channel misses the instrument), `W_INSTRUMENT_NO_BALANCE_CONTAINER`, `W_BALANCE_NOT_FUNDED`, `W_POP_NEVER_LOADS`.
ADR-0005 Stage 5 warnings: `W_NEED_UNSERVED` (a need no channel serves; absorbed by `MAL`), `W_BALANCE_NOT_FUNDED` in its Stage 5 form (no asset-transfer rule triggered by `sd_load_rail_to_issuer` credits the balance container).
Runtime reason codes (Stage 3): `INSUFFICIENT_BALANCE`, `INSTRUMENT_NOT_ON_ROUTE`, `NO_BALANCE_CONTAINER`. Stage 4: `OK_MAL_ABSORBED` (outcome reason of spend absorbed by `MAL`). Stage 5: `NOT_FUNDING_RAIL_OF_INSTRUMENT` (a `Load` addressed to a product that is not the instrument's bound rail). ADR-0007: `COUNTERPARTY_TX_DISABLED` (the creditor product has closed its gate for that counterparty). `E_ONBOARDED_TOTAL_INVALID` is retired (Stage 5): links may together exceed `pop_count`.
A `product_links[]` / `channel_links[]` entry naming `mal_id` as its vendor fails with the existing target-missing codes; a control command addressed to `mal_id` is ignored like one for an unknown vendor.

---

## Channel-directed spend (ADR-0005, closed 2026-12-27)

- A Pop spends at a **channel** (`SinkChannelProduct`) with an instrument it holds (`product_links[]` = instruments held, `channel_links[]` = channels used). Root ids are fixed: `Spend`, `Return`. A Pop never calls an instrument product for spend.
- Routing runs **inside** the Pop's `Transact()` call: `VendorAgent.handle_transact_from_pop` hands the root to `PipelineExecutor.route_root`, which turns it into the channel's approval message, evaluates the whole synchronous path (gates, friction draw once per product), then commits one accepted quantity on every product and runs stages in post-order. `model.pipeline_executor` is set by the engine **for every config** (without an executable pipeline the channel is terminal and no pipeline event is emitted); `begin_tick` runs before `model.step()`.
- Every intent carries an `IntentContext` (`root_kind`, pop, instrument, origin, upstream, `message_kind`, `root_tick_id`); profiles may reference `ctx.instrument`, `ctx.instrument.<role>`, `ctx.upstream`, `ctx.origin`. Incoming intents match `transaction_intents[].intent_id` exactly; no substring conventions.
- **Message patterns (Stage 2).** `message_pattern` is required channel product config. `single_message`: the root id (`Spend`/`Return`) is one `financial` chain that decides and moves money in the same tick. `dual_message`: `<root>-Authorization` (`authorization`) in the root tick decides the root, moves no money, records authorized counters, opens a hold at the instrument and an open authorization at the channel; `<root>-Clearing` (`clearing`) is submitted by the channel from `VendorAgent.Transact()` (before any Pop) in the first tick `>= root_tick_id + capture_delay_days`, stopped only by gates, makes no draw, commits `authorized × capture_rate` (a `Return` clears in full) to successful counters, runs the clearing-triggered rules and releases the hold. A rejected clearing stays open and is retried each tick. Reserved message ids are never `outgoing_intent_id`s.
- Friction applies to the approval message of a `Spend` only (`financial`/`authorization`); never to a clearing, never to a `Return`. Successful counters count money-moving `Spend` messages; authorized counters count `Spend` authorizations; no `Return` message changes a counter. Holds live on the instrument product per Pop (`held_amount`), not in a value container: open authorizations on `RetailPaymentCardPrepaid`. A dual-message authorization hold ends when the clearing is accepted. An accepted `Spend` clearing, an accepted single-message `Spend`, and an accepted `Withdraw` place no pending-debit hold (ADR-0008 decisions 93 and 94). The accepted amount leaves that Pop's `customer_funds` ledger in the acceptance tick, posted to `settlement_funds`. Available balance is that ledger minus open authorization holds, and is not below zero. A clearing posts even when that drives the ledger row below zero. A `Withdraw` is accepted only when available balance covers the amount that would be accepted plus every fee that acceptance will take from the same row; otherwise it is rejected with `INSUFFICIENT_BALANCE`. The Pop sizes its `Withdraw` request so that the amount and those fees fit (decision 105). The correspondent asset transfer may wait and does not decide available balance.
- `root_intent_id` is unique per root instance; a clearing repeats the id and `root_tick_id` of its authorization. `tick_committed` carries `spend_/return_` × `authorized_/cleared_` × `count/amount`, plus `income_amount`, `loaded_count/amount`, `withdrawn_count/amount`, `onboarded_count`.
- **Funding and balances (Stage 3, as changed by Stage 5 and ADR-0008).** Five Pop-emitted roots: `Onboard` (in `Onboard()`), then in `Transact()` per Pop in fixed order: income, `Load` for every instrument link, `Spend`/`Return`, `Withdraw`, attrition, the `MAL` pass. `Onboard` and `Withdraw` are addressed to the instrument (`instrument` = `origin` = the instrument, `message_kind` absent); a `Load` is addressed to the Pop's custodian when one is bound, otherwise to the instrument's bound `funding_rail_product`, with the instrument in the context; all are routed like any root; `Onboard` carries population as count and zero amount. Every Pop has `own_funds` (required config): cash-in-hand `pop_cash` plus claims at its custodian. Income is split by `cash_share`. The built-in vault `pop_own_funds` is retired. The **instrument balance** is the Pop's row of the instrument's `balance_container_ref`, a context-scoped container (path has `{ctx.holder}`) in `ContainerBalanceStore` keyed `(product_id, container_ref, holder_id)`. A custodian claim row is keyed `(custodian_product_id, holder_id, claim_ref)`. The instrument's approval ratio for a `Spend` is `(1 − friction) × min(1, available / requested)` with available = that Pop's `customer_funds` ledger − open authorization holds; a short balance gives `INSUFFICIENT_BALANCE` (an empty one receives no `Spend` at all, see Stage 5). A `Spend` approval whose route misses the instrument is rejected `INSTRUMENT_NOT_ON_ROUTE`. Money enters a balance only through settled loads and `product_links[].opening_balance` (already settled funds, covered by the issuer's opening `customer_funds_cash_container`). No `Offboard` exists; `onboarded_count` never falls.
- **Market At Large (Stage 4, as changed by Stage 5).** `MAL` holds no population and has no mass: exclusive onboarding, the load limit and the `MAL` limit are retired. It absorbs the needs no channel serves and its share of wallet `F / W` of every matched need, capped by `F`, the Pop's own funds not reserved by unpaid demands. Each absorbed piece is one `action_outcome` (`action_type = Transact`, `intent_kind = Absorb`, `vendor_id = mal_id`, `product_id` null, no instrument fields, reason `OK_MAL_ABSORBED`; `geography` / `category` / `presence` when the piece is one need). No intent, route, `Return` or routing event is involved. `tick_committed` carries `absorbed_txn_count` / `absorbed_amount` apart from the `transact_*` totals; the snapshot `mal` object carries the counters, per-Pop rows and `container_balance`.
- **Share of wallet (Stage 5).** A Pop may be onboarded to several instruments at once; `Onboard` requests are limited per link to `pop_count − onboarded_count`; rejected mass is not offboarded and may apply again. Per link, `onboarded_count = active_count + dormant_count`; `daily_attrition` moves active mass to dormant once per tick after `Withdraw`; only active mass loads, spends and withdraws. The Pop declares `spending_needs[]` (`geography`, `category`, `presence`, `share`, `avg_ticket`; shares sum to 1; `daily_transact_count` is retired). Per need, amount = `pop_count × daily_active × daily_transact_amount × share`, count = amount / `avg_ticket`. Funds after the Load pass: `B_i` = available balance of each instrument with active mass, `F` = own funds − unpaid demands of which the Pop is debtor, and minus unpaid banked `Load` demands of that Pop, `W = Σ B_i + F`; `W = 0` spends nothing. Each need is split `B_i / W` per instrument and `F / W` to `MAL`; an instrument's slice goes to the known channels whose `served_needs` match the need and that accept the instrument, split by `spend_share`; a need no channel serves goes wholly to `MAL`. One `Spend` root per need, instrument and channel (`root_intent_id` carries the need); `Return` follows with the same need. The channel writes `mcc` / `threeds_rate` from its `coding_table` (category or `default`) on the context and every later hop copies them; they are carried fields, not fee drivers and not a draw.
- **Settlement of funding (Stage 5, as changed by ADR-0008).** The Pop is a settlement party (`ctx.pop`). An accepted banked `Load` is addressed to the custodian, which forwards `Load-Funding` to the rail. `sd_load_pop_to_rail` uses debtor `load_payer`, which resolves to `ctx.origin` for a banked Load and `ctx.pop` otherwise. The bank pays the claim first; `pop_cash` pays any remainder. An unbanked `Load` is paid from `pop_cash`. When that demand is paid, `sd_load_rail_to_issuer` accrues; when that is paid, the settlement claim and correspondent cash rise, then cash moves from the correspondent to `customer_funds_cash_container`, the settlement claim falls, and the customer-funds row rises. An unpaid banked `Load` demand reserves the Pop's own funds. An accepted `Withdraw` posts that Pop's `customer_funds` to `settlement_funds` and places no hold. `Withdraw` at the issuer accrues `sd_withdraw_issuer_to_rail`; when paid, the issuer posts `settlement_funds` to `withdrawn_funds`, the issuer's rule debits the row, and the rail's `sd_withdraw_rail_to_pop` accrues; when paid, the bank claim rises if a custodian is bound, otherwise cash rises. An unpaid payment to the rail is retried. This delivery does not reverse an accepted `Withdraw`. `MAL` absorption accrues the built-in `sd_mal_absorb` (creditor `MAL`, debtor the Pop). A settlement demand id may be the trigger of a later demand or an asset-transfer rule, in any profile; those run when the demand is `paid` (or netted to zero), in the context of the chain that accrued it, at the products of that chain (`PipelineExecutor._settle_components`). **Netting is a demand option** (decision 45): `settlement_demands[].netting` (default `true`) joins the signed aggregation of its grouping tuple; `false` is invoiced and paid for its own amount. The engine never keys this off a demand id; the shipped funding demands and the built-in `sd_mal_absorb` set it `false`. The post-step pass repeats invoice emission and autopay until a round pays nothing (decision 44), with no fixed round cap; a demand id paid again in a later round of the same pass, for the same chain (root kind, Pop, instrument, tick, need), is a cycle: the pass stops and emits `operator_message_event` `settlement_cycle_detected`. A waiting invoice of that demand id paid late (a payment a custodian refused) is another chain and is not a cycle. **A payable that failed in the pass is attempted again in a later round only when its source container balance is higher than at the failure** (decision 48); the next tick attempts every unpaid due payable again. `insufficient_funds`, `missing_container_mapping` and `autopay_skipped_hold` are emitted when the condition first holds for an invoice, again only when the reason or residual changes, and once more (severity `info`) when the item leaves the condition; every attempt still emits its `settlement_resolution_event` (`PipelineExecutor._report_condition`). Each issuer's fee claim opens at `15000.00` at its correspondent and pays its fees; the settlement claim does not. **Load and withdraw cadence is times per 30 ticks** (decision 47, handoff `89`): per link `loads_per_month` / `withdraws_per_month`; each tick the active mass loads or withdraws the share `min(1, times / 30)`, the loading share closing that share of the gap to `onboarded_count × load_target_amount`; `daily_load` / `daily_withdraw` are retired and rejected. The default world ships `loads_per_month` 2, `withdraws_per_month` 0, targets Alpha `200` / Beta `120`, calibrated so the two cards hold about a quarter of the Pop's wallet funds on 2026-02-01 (owner, 2026-12-27). So a `same_day` chain settles in the tick it starts and a load is spendable from the next tick; the pass runs in every world, pipeline or not. **A `Load` is rejected before it reaches the rail** (decision 46) when the issuer is not operational (`VENDOR_NOT_OPERATIONAL`), the instrument is not accepting transact (`TRANSACT_CLOSED`) or it has no balance container (`NO_BALANCE_CONTAINER`); no demand accrues and own funds stay. The rail's own gates apply on the route. The Load pass is scaled to `F`; an unpaid debtor demand reserves own funds (`PipelineExecutor.reserved_for_pop`). Conservation counts cash-in-hand, custodian cash, issuer customer-funds cash, path-sink and rail vaults, and the `MAL` sink; claims are not counted twice. Δ(those cash stocks) = income each tick. Snapshot Pop fields: `own_funds`, `cash_in_hand`, `bank_claim`, `wallet_funds_total`, `mal_wallet_share`, per link `wallet_share`, `active_count`, `dormant_count`, `daily_attrition`; `mal_count` is gone.

---

## Non-payment consequences (ADR-0007, handoff `91`, delivered 2026-12-27)

- A fee or settlement demand may author `non_payment_sequence` (`NonPaymentStepConfig`): steps `warning`, `penalty`, `disable_tx`, each dated by `date_policy` / `date_offset_days` from the `payment_due_date` of the oldest overdue invoice, with optional `overdue_amount` (both criteria must hold). The pipeline fixture authors none. The default world (`prototype_v3_runtime_example.yaml`) authors late-payment terms by owner instruction of 2026-12-27: on the processor and scheme fees, interest of 10% a year charged monthly and `disable_tx` after 20 working days; on the scheme purchase settlement demand, above 1000 USD unpaid, a one-off 500 USD charge and `disable_tx` after 10 working days. The default world has no calendar, so working days count as calendar days. The owner ruled on 2026-12-27 that only overdue invoices count in the unpaid aggregate (ADR-0007 decision 18).
- `PipelineExecutor._evaluate_non_payment` runs at the end of `run_post_adjudication`. The unpaid aggregate is per `(authoring product, contract, creditor product, debtor, debtor product)` over unpaid payable invoices whose due date has been reached (the debtor product is the product the invoices name when the debtor is a vendor, ADR-0007 decision 19); penalty invoices (`_OpenPayable.is_penalty`) are never in it. An episode (`_NonPaymentEpisode`) ends when the aggregate is paid.
- `warning`: one `operator_message_event` `non_payment_warning` per episode, with `text` and `unpaid_aggregate`. `penalty`: a fee invoice `penalty_fee_id`, once per episode or recurring with `continue_while_unpaid`. `disable_tx`: closes the creditor product's gate for the debtor at every evaluation while its conditions hold.
- **The per-counterparty gate** lives on `GenericProduct` (`disable_tx` / `enable_tx` for the operator, `sequence_disable_tx` / `sequence_lift_tx` for a contract, which close it for a Pop or for one product of a vendor; `disabled_counterparties` in the snapshot lists the counterparty id either way). It is not `accepting_transact`. `counterparty_of(ctx)` is the Pop at the root's origin and at the instrument, and for a `Load` at the instrument's bound funding rail (banked or not); the issuer of `ctx.instrument` elsewhere. `_evaluate_path` refuses with `COUNTERPARTY_TX_DISABLED` before the product's own ratio; `VendorAgent._route_load` checks the instrument's gate for the Pop. For `sd_load_pop_to_rail` the non-payment debtor is the Pop of the demand, also when its bank is the invoice debtor (ADR-0008 decision 65, `PipelineExecutor._aggregate_key`).
- `DisableTx` / `EnableTx` carry `counterparty_id` (a vendor or a Pop). `SimulationEngine.submit_command` answers `accepted: false` (`unknown_product`, `counterparty_required`, `unknown_counterparty`) and does not queue the command; `MAL` is never a valid party. `EnableTx` lifts the gate whoever closed it.

## Event history (ADR-0006 Stage 2, spec 30/51/52)

- Every stream envelope is `{event, data, seq}`. `seq` starts at `1` per world generation and rises by one per emitted event; `last_event_seq` (in `state_snapshot`, in the snapshot embedded in `world_restarted` and in `GET /snapshot`) is the `seq` of the last event emitted before the snapshot was built, snapshot events' own `seq` not included; `0` while the generation has emitted nothing, so the `world_restarted` snapshot after a reload carries `0` and the `state_snapshot` after it carries the `seq` of `world_restarted`. `SimulationEngine._emit` is the single point that numbers, records and delivers.
- `simulation.debug_history_max_ticks` is the number of committed ticks of stream events the server retains in `EventHistoryStore` (plus the in-progress tick); records of ticks `<= T - max` are removed when tick `T` commits. It is also the largest depth a client may hold. `simulation.debug_history_default_ticks` is the depth a client uses when `--history-ticks` is not given. Both are in the snapshot `config` block. Their validation (`E_DEBUG_WINDOW_INVALID`) is unchanged.
- Recorded: every event except `state_snapshot`, `server_shutdown`, `world_restarting`, `world_restarted`, `world_restart_failed`, with the whole payload. A record's tick is the payload's `tick_id`, else the in-progress tick, else the last committed one. The store is in memory, scoped to one generation, emptied on reload, and read only through `GET /history/events`. Nothing in the simulation reads it.
- The snapshot carries `obligations[]` (payable invoices without a `paid` settlement, with `on_hold` and `last_resolution`), `ledgers[]` (one entry per ledger row: `holder_id` on a per-holder row, null on a product-wide row; `net_amount` includes the opening amount) and `movement_net` / `movement_count` per container row. `SnapshotAccumulator` accumulates the obligations and the movement totals from emitted events; `ledgers[]` is read from the executor's ledger rows (`LedgerBalanceStore.rows()`, ADR-0008 decision 99): a row exists once a link's `opening_balance` opened it or a posting moved it.
- The TUI takes its default depth from the snapshot and clamps to the max (Stage 2). **Stage 3 (handoff `84`, client only):** open obligations come from `obligations[]` (with `on_hold`, shown as held), Books totals from `ledgers[]` and Accounts movement totals from `containers[].movement_*`; the client accumulates none of them from events. On every connect and reconnect `MogulApp._fill_window` reads `GET /snapshot`, then `GET /history/events` from `tick - N + 1` (paged by `next_after_seq`), applies the records as lines in `seq` order and only then applies the live envelopes that waited in `_live_buffer`, skipping any whose `seq` was already applied and any `state_snapshot` older than the one applied; `world_*` and `server_shutdown` are never recorded, so they are always applied. A history response for another `world_generation` is discarded and the snapshot read again; a failed request is logged and the client goes on with the live stream. A closed obligation whose settlement is in the window but whose invoice predates it is backfilled with one `event=invoice_transaction_event` query over the older retained ticks. Logs, Pipeline, Books / Movements and Accounts / Movements have **Older** (fetch the N ticks before the section's oldest held tick with that section's event names, placed above by `SelectableRichLog.move_tail_to_front`) and **Live** (drop the fetched blocks, return to the window); a section holding fetched blocks is not trimmed by the tick window, only by the line cap; Older is disabled, with the reason beside it, when the server retains nothing older or the cap is reached. A live event line is formatted by `_format_event_line`, the same function a filled or fetched record uses.

## Numeric typing contract (40/51/52)

- **Counts** (persons, transactions) are emitted to all externally-visible channels (events, snapshots, API payloads) as **integers**, rounded from raw rate-derived floats using `simulation.count_rounding_mode` (v0 default `half_up`).
- **Amounts** (money) are emitted as floats at `simulation.amount_scale_dp` decimal places using `simulation.amount_rounding_mode`.
- Agents keep float precision **internally** for determinism and sub-unit accumulation (own funds, balances, holds included); rounding is applied only at emission boundaries (`ActionOutcome.as_dict`, `GenericProduct.snapshot`, `GenericPop.snapshot`, `MarketAtLarge.snapshot`, `SimulationEngine._build_summary`, `PipelineExecutor._emit_*`, `ContainerBalanceStore.snapshot`). The emitted `dormant_count` of a link is `emitted onboarded_count − emitted active_count`, so the identity holds in integers on the wire; wallet shares are raw floats in `[0, 1]`. Two deliberate exceptions keep transfers all-or-nothing: the Pop floors requested `Load` / `Withdraw` amounts to `amount_scale_dp`, and the instrument floors the available balance before computing the balance factor, so an approved amount never exceeds the stock it is drawn from once rounded for the transfer.
- Rounding helpers: `engine.numeric.round_count(value, mode)` / `round_amount(value, scale_dp, mode)`.
- `pop_count` and `onboarded_count` in config are typed as `int` in the Pydantic model and rejected if fractional.

---

## Tick cycle timing contract (40-yaml-config)

- `tick_wall_clock_base_ms` is the **TOTAL** wall-clock duration of one tick at 1× speed.
- `intake_window_ms` is the portion at the **start** of the tick reserved for command intake.
- Inter-tick wait (between `tick_committed` and the next intake open) = `tick_wall_clock_base_ms - elapsed-since-tick-start`. Never additive.
- `tick_wall_clock_base_ms = 0` is "no pacing" mode — ticks proceed back-to-back; the intake<=total constraint is relaxed.
- `tick_committed` event carries `inter_tick_wait_ms` (server-computed) so clients render "next tick in N" countdowns without re-deriving the math.

---

## Dev server (graceful reload)

Do **not** use `uvicorn --reload` on Windows: it kills the worker via `TerminateProcess`, bypassing lifespan shutdown and `server_shutdown` SSE emission. Clients see raw stream errors instead of the spec's graceful shutdown flow (52-realtime-ui-protocol).

Use `python dev.py [--port 8080]` instead. It watches `engine/` and `configs/`, and on changes POSTs `/control/shutdown` (clients receive `server_shutdown` with `will_restart=true`), waits for clean exit, then restarts uvicorn. Equivalent on Unix where reload uses SIGTERM but the wrapper is still preferable for consistent behavior.

---

## Module layout (current)

```
engine/
  config/
    models.py       # Pydantic config schema (v0 + v2 foundations + pipeline + channel links + message patterns + own funds / link funding / balance_container_ref + world.mal + spending_needs / served_needs / coding_table / daily_attrition + non_payment_sequence steps + ADR-0008 custodian, cash_share, claims, claim ends, deposit opening rows)
    loader.py       # YAML load, cross-entity validation (Stage 5: funding settlement demands, rail binding, opening cash, needs served), ADR-0005 static route walk per channel message and per issuer root (Load from the rail)
  agents/
    product.py      # GenericProduct (instrument: reads the holder's `customer_funds` ledger row as the balance it can use, container row for display, issuer-root ratios, per-counterparty gate of ADR-0007 with sequence closures per debtor product), RetailPaymentCardPrepaid (open authorization holds, friction), SinkProduct, SinkChannelProduct (pattern, open authorizations), CustodianProduct (ADR-0008: holds deposits, accepts a banked `Load` root); the product snapshot carries `bound_products` (handoff 95: role and product id of each role binding that names a product, ordered by role; observability only)
    vendor.py       # VendorAgent (mesa.Agent) — gates, hands Pop roots (channel- and issuer-directed) to the executor, Transact() submits due clearings, `quote_withdraw_fees` (read-only fee quote for a Pop, ADR-0008 decision 105)
    pop.py          # GenericPop (mesa.Agent), ActionOutcome — cash-in-hand and custodian claims, income split, Onboard/Load/Spend/Return/Withdraw (the `Withdraw` request leaves room for the fees taken from the same row, ADR-0008 decision 105), spending needs, share-of-wallet split, attrition, MAL pass
    mal.py          # MarketAtLarge (mesa.Agent) — the built-in MAL terminal sink: absorbed counters in total and per Pop, sink container, no gates, no draw
  pipeline/
    executor.py     # PipelineExecutor — route_root / route_clearing (ADR-0005), the `Withdraw` fee cover and its read-only quote (`_refuse_uncovered_withdraw`, `quote_withdraw_fees`), stages, transfer endpoints (ordered stocks: containers, holder rows, claims at a custodian with their backing cash; claim first, then cash; custodian gate), built-in Pop / MAL containers and policies, demand-triggered follow-ups, repeating settlement pass, invoices, autopay, tick totals, non-payment sequences after the pass (warning, penalty invoice, disable_tx)
    intents.py      # TransactionIntent, IntentContext (message_kind, root_tick_id, need fields, mcc / threeds_rate)
    role_resolver.py# bound roles + ctx.* context references ({ctx.holder} in a `path_pattern` only, {ctx.pop} in ledger paths, ctx.pop party, `load_payer` as the debtor of `sd_load_pop_to_rail` only), path expansion
    balances.py     # ContainerBalanceStore keyed (product_id, container_ref, holder_id, claim_ref); `total_cash()` sums the rows that are not holder rows (ADR-0008 conservation)
    postings.py     # PostingEntry; LedgerBalanceStore keyed (product_id, ledger_ref, holder_id): every posting moves its two rows (a row may go below zero), the link `opening_balance` opens the holder's `customer_funds` row; each row (`LedgerRow`) keeps its path, currency, balance and posting count for the snapshot `ledgers[]` (ADR-0008 decisions 93, 94, 98, 99)
    fees.py, invoices.py, transfers.py, value_dates.py
  simulation/
    model.py        # PaymentsMogulModel (mesa.Model) — simulation core; iterates vendors, MAL, Pops
    engine.py       # SimulationEngine — async orchestrator, SSE (`seq` per envelope), intake window, event history recording and retention, snapshot additions
    history.py      # EventHistoryStore (ADR-0006 Stage 2): in-memory SQLite record of every stream event with seq, paged/filtered reads, pruning; SnapshotAccumulator: open obligations and container movement totals from emitted events (ledger rows come from the executor's ledger store)
  api/
    server.py       # FastAPI app, REST routes, GET /history/events, SSE /events endpoint; serves the built web UI (`frontend/dist`, read at request time) at GET / and under /ui/, or a page naming the build command when the build is absent (handoff 93). No CORS
  world_builder/    # validate / normalize / analyze service (analyze traces ADR-0008 claims: `holds_claim_at` edges, claim ends to the custodian's deposit container) + bundled UI (`ui/`, built from `world-builder-frontend/`, committed) + the `v0.5_editor` (ADR-0012, handoff 98; built on branch `world-builder`, merged to `main` 2026-12-31)
    service.py      # FastAPI app: viewer routes `/validate`, `/normalize`, `/analyze`; installs the editor router and the assistant router; autosaves dirty sessions at shutdown
    editor/
      session.py    # EditorSession (document text, undo / redo stacks, pending previews, dirty = text differs from the last save), SessionStore (open from text, template or draft; one current UI session; close with save / discard / cancel)
      registry.py   # `@operation` catalog (name, group, JSON Schema arguments with the form marks `x-ref`, `x-new-id`, `x-choice`, `x-shape`, `x-when`, `x-required`, `x-any-of`, `x-money-fact`, `x-from-document`, `x-open-shape`; companions, validation codes, kit flag), argument check, OpContext (`apply`, `defer`, `money_fact`, `opening_fact` = one fact per opening row per batch, `kept`, `renames`, `will_remove`, `will_rebind`), `run_batch` (atomic, on a copy; delete paths judged by trial for the batch)
      errors.py     # OperationError (a batch cannot be applied; stable `reason`) and EditorError (HTTP status + reason)
      document.py   # helpers over the parsed YAML mapping (finders, id checks, money values); no second validator: validity is always the loader's answer
      operations/   # document_ops, world_ops, pop_ops, pipeline_ops, pricing_ops, rename_ops (reference rewrite), delete_ops (`on_reference`: refuse / rebind / remove_dependents / cascade; cascade on a vendor's last product deletes the vendor; `delete_pop` offers no rebind), kits + kit_profiles (kits expand to primitives through `ctx.apply`; omitted purchase, refund and authorization ids and `instrument_roles` are read from the document; the four-party kit authors scheme settlement)
      references.py # who names an id (links, role bindings, claims, opening rows, triggers)
      routes.py     # route follower over the raw draft (the loader's static walk, no loader code): kit candidates, `route_mismatches(before, after)` of a preview
      companion_fixes.py  # `companion_fixes(before, after, validation, renames)` of a preview: second product of a vendor (`E_INVOICE_PARTY_PRODUCT_MISSING`), load debtor (`E_POP_SETTLEMENT_INVALID`); never applied unasked; handoff 105: offers of kind `offer` (another rail fee on `Load` gets `Load-Funding` only when accepted), `withheld_fixes`, `of_kind`
      catalog_refs.py     # `helpers.references` of the catalog: the entries of the draft a picker offers, per reference kind, with the flags a `where` mark narrows by (`posts_customer_funds`, `declares_load`, `resolves_to_class`)
      diff.py, templates.py, drafts.py (draft files under `~/.payments-mogul/world-builder/drafts/`, or `PAYMENTS_MOGUL_WB_DRAFTS_DIR`), summary.py, inspect.py (labeled fields per node and edge), diagnostic_help.py, diagnostic_targets.py (graph node and field of a diagnostic)
      api.py        # REST: `/session/open`, `/session/{id}/preview|apply|undo|redo|save|export|close|summary|entity|inspect|operations`, `/drafts`, `/templates`, `/operations`
    mcp/            # stdio MCP server, no dependency (`python -m engine.world_builder.mcp [--with-ui --port N]`): twelve tools (`undo_last` and `export_world` among them), resources (`payments-mogul://brief` = the text of spec 102), prompts; stdout carries only MCP messages
    assistant.py, assistant_adapter.py  # in-app assistant: OpenAI-compatible chat-completions through httpx, user key held in process memory only, proposals arrive as previews, no apply, undo or export tool
  yamlio.py         # YAML load/dump through libyaml when installed (ten times faster, same data); every YAML call in engine/ and tests/ goes through it
configs/
  prototype_v3_runtime_example.yaml   # server default; ADR-0005 Stage 5 topology (two issuers, dual-message channel with served needs and coding, funding rail settling with the Pop's bank and the issuers, the default bank as custodian and correspondent, 7 profiles, four spending needs of which one is unserved)
  prototype_v0.yaml                   # no pipeline; Pops onboard and never spend through the card (no balance container: every need is absorbed by MAL)
  prototype_v2_foundations_example.yaml  # money/fx/calendars/regions; minimal pipeline
  invalid_scenario_id.yaml            # triggers E_SCENARIO_ID_UNSUPPORTED
  invalid_method_order.yaml           # triggers E_METHOD_ORDER_INVALID
  reference/                          # currency catalog, fx, calendar samples
client/
  tui.py            # Textual TUI client (MogulApp): sections and sub-tabs, bounded window, fill on connect from GET /history/events joined to the stream by seq, Older / Live, obligations and totals from the snapshot. After ADR-0009, new TUI features are disabled unless they are world-level controls
  widgets.py        # SelectableRichLog: line cursor, click / keyboard selection, copy, drop_oldest (window), move_tail_to_front (Older blocks)
frontend/           # React + Tailwind simulation UI (ADR-0009, handoff 93). `npm run build` writes `frontend/dist` (git-ignored, Vite base `/ui/`); `npm test` runs Vitest
  src/session/session.ts  # Session: GET /snapshot, fill from GET /history/events, SSE /events, join by `seq` (single check in `applyEnvelope`), reconnect policy, window and line cap, Older / Live, commands. State is the latest snapshot; nothing is accumulated from events. Handoff 94: closed obligations read from retained history (`readClosedObligations`, `closedObligations`), in-app navigation (`open*`, one-shot focus requests), filter values in `ui.scope`. Handoff 95: Flows view state (`state.flows`: focus, hop count, layers; `setFlowFocus`, `setFlowHops`, `setFlowLayer`, `openFlow`) and the held-tick mark `state.flowsHeldFrom`
  src/format.ts, scope.ts, useScope.tsx, nav.ts  # event lines and detail text; selector options built from the snapshot; sections (keys 1–8, `8` is Flows) and sub-tabs
  src/flows.ts            # handoff 95: the neighborhood diagram as pure functions: structural graph from the snapshot (`buildGraph`), hop rings (`neighborhood`), stocks (`stocksOf`), sums of one tick's held events (`tickFlows`), computed layout
  src/containers.ts       # handoff 96: the kind of a `containers[]` row in words (`describeContainer`, `containerStatement`, `stockLabel`) and the Balances row a link opens (`backingCashTarget`, `popCashTarget`, `popClaimTarget`, `instrumentBalanceTarget`)
  src/filters.ts          # handoff 94: the filter rules of every view (`FILTER_VIEWS`, `matchRow`, options from held rows and the snapshot) and which detail-pane fields are links (`linkKindOf`)
  src/components/         # RunStrip, LifecycleBanner (Reconnect), SelectList, DetailPane, LogSection (windowed list + Older / Live + filters), FilterBar, IdLink (in-app link)
  src/sections/           # World (Summary, Agents with the gate panel of the selected product in two groups: every counterparty, one counterparty (handoff 96), Pops), Pipeline, Books, Accounts (each Balances row states its kind and links its holder, custodian and backing cash; handoff 96), Obligations (Open / Closed / All), Messages, Logs, Flows (handoff 95: focus, `Hops` 0–8, layers; stocks from the snapshot, flows from the committed tick)
  src/test/harness.ts     # mocked fetch and EventSource for the frontend tests
world-builder-frontend/  # React World Builder UI (viewer + editor). `npm run build` writes the committed bundle `engine/world_builder/ui/`; `npm test` runs Vitest
  src/App.tsx             # the shell of chapter 104 (handoff 105): the bar, the view tabs, the banners and the batch tray, and the six views. World opens first
  src/views/              # WorldView (party and section list, labeled fields; side by side from 1100 CSS px, stacked below), GraphView (canvas, toolbar, selection strip with Open fields, Find a node that moves the viewport), KitsView (kit form inline), ChecksView (Open party, Show on graph), AssistantView, DraftView; useGraphModel.ts (what the graph shows; outlasts the Graph view: selection held as the node or edge itself, find text, viewport and pins per graph and layout), useViewNavigation.ts (Open fields, Show on graph, Open party), useViewLayout.ts (`data-layout` stacked / side)
  src/components/Chrome.tsx, Minimap.tsx, src/lib/camera.ts  # the one bar (draft name, saved state, badge, Undo, Save draft, Export, Menu); the page's own minimap (one mark per node of the shown graph, viewport rectangle, press and drag); camera math as pure functions (opening camera at zoom 1 on a neighborhood, focus, minimap transform). GraphCanvas has no React Flow MiniMap and never fits on its own; its handle is `focusNode`, `revealAny`, `fitView`, `getViewport`
  src/hooks/useEditorSession.ts, src/lib/editorApi.ts, inspectApi.ts, deleteFlow.ts, fieldFocus.ts, layout.ts  # session state (also `acceptCompanionFix`), REST clients, guided delete (rebind map from per-reference pickers), field focus from a diagnostic, layout that keeps placed nodes
  src/lib/catalogSchema.ts, formState.ts, src/components/forms/  # generated forms: the control of each catalog schema node (`controlOf`), form state and what is sent, SchemaFields (groups, rows, maps, choices, multi-selects), RefCombobox (picker over `helpers.references`)
  src/components/         # PreviewDialog (route mismatches, companion fixes with their accept action, diff, diagnostics, money facts, notes; confirm), OperationForm (generated from the catalog; raw JSON only for a fee `filter`) / OperationsMenu, BatchTray (edit of a queued operation), EntityPanel / EntityFields (labeled fields edited with the same generated controls; raw attrs collapsed), KitMenu, DeleteDialog (unavailable paths with their reason), Modal (focus kept inside), GraphActions, DraftsDialog, DirtyDialog, AssistantPanel
  scripts/capture-fixtures.mjs, src/__tests__/fixtures/capture_*  # the JSON fixtures of the page tests are captured from a running service; the five node fixtures must come from one capture (`--check` compares)
tools/wb_mcp_node_host_check.mjs  # second MCP host check: the official TypeScript SDK client against the stdio server
tools/wb_views_browser_check.cjs  # handoff 105: Playwright check of chapter 104 criteria 1–10 against a running World Builder service at a given viewport size (`node tools/wb_views_browser_check.cjs <url> 1280x800`)
docs/
  RELEASE-NOTES.md  # per-stage notes incl. Agency Boundary Audit (ADR-0003)
tests/
  fixtures/v3_pipeline_full.yaml  # hermetic Stage 5 fixture: dual-message card channel + single-message QR channel, two unbanked Pops on one card with settled opening balances and no own funds, issuer claims at a bank named `vendor_bank` (containers `vault`, `accounts`), funding rail settlement (zero friction, no pacing)
  test_config.py, test_engine.py, test_v2_foundations.py, test_pipeline.py,
  test_channel_routing.py (handoff 77 criteria 1–24, single-message world),
  test_message_patterns.py (handoff 78 criteria 1–24),
  test_funding_and_balances.py (handoff 79 criteria 1–28),
  test_market_at_large.py (handoff 80, the MAL contracts that survive Stage 5),
  test_share_of_wallet.py (handoff 81 criteria 1–36),
  test_non_payment_consequences.py (handoff 91 criteria 1–11),
  test_money_storage.py (handoff 92 criteria 1–12, 14, 15, 20, 22, 31 and ADR-0008 decisions 58–70, 75, 76, 78, 80, 81, 92),
  test_money_storage_delivery.py (handoff 92 criteria 16–19, 21, 23, 26, 28, 29, 32, 34: decisions 72, 74, 77, 79, 87, 88, 93–95, 97–99, 104),
  test_money_storage_validation.py (handoff 92 criteria 24, 25, 27, 30, 33, 35, 36: decisions 84, 85, 86, 90, 91, 96, 100–103),
  test_withdraw_room_for_fees.py (handoff 92 criterion 37: decision 105), test_world_builder.py, test_tui.py,
  test_world_builder_editor.py (handoff 98: spec 97 criteria 1–20, `test_c01_…`–`test_c20_…`), test_world_builder_mcp.py (spec 101 criteria 1–10), test_world_builder_assistant.py,
  test_world_builder_review_kits.py (spec 97 criteria 21–26, with engine runs), test_world_builder_review_editor.py (criteria 27–30), test_world_builder_review_mcp.py (spec 101 criteria 9–10): acceptance tests of the handoff 98 review fixes, written from the spec text,
  test_world_builder_views_kits.py (handoff 105: spec 97 criteria 31–38 and the amended criteria 3 and 24, `test_c31_…`–`test_c38_…`, with engine runs), test_wb_preview_shapes.py (offers, withheld fixes, note shape, MCP refusal shape),
  test_wb_routes.py (route follower against the loader), test_wb_companion_fixes.py, test_wb_catalog_shapes.py (every argument of the catalog has a control; the reference reading of the form marks),
  test_wb_*.py (operation families, rename / delete, kits, inspect, pricing and summary, core robustness, document operations), conftest.py (points the drafts directory at a temporary one for the whole run),
  test_web_client_serving.py (handoff 93 criteria 1–2: GET /, /ui/, missing-build page, API routes unchanged),
  test_neighborhood_flows.py (handoff 95 criteria 13–14: `bound_products` on every product entry)
```

---

## What is intentionally deferred (do not implement without a spec update)

- Issuer offboarding (`Offboard`) and profitability rules (ADR-0005 open question 8); nothing lowers `onboarded_count`; denied onboarding is not offboarding; resurrection of dormant mass and sub-status of dormant mass
- Pricing fees from MCC or 3DS (carried fields only); a simulated 3DS challenge, tokenization, acquirer miscoding; an attractiveness parameter for `MAL`; `MAL` in fees or ledgers; refunds of absorbed spend; more than one `MAL`; a second scheme or processor; player control of the second issuer
- Actual funding rails and a rail whose dates are later than `same_day` (the stand-in rail stays), value-dated funding, interest, overdraft, a spread of balances within a Pop segment (ADR-0005 open question 7); an issuer policy that credits a balance before the rail has paid
- Fee calculations and ledger postings (`21-fee-economics.md` later stages)
- A file-backed history store, date or agent filters and download formats on `GET /history/events`, a runtime control for retention, a control to change the depth during a session or to jump to a tick or period (ADR-0006 open questions); **Older** / **Live** on Messages or Obligations, browsing closed obligations or read messages older than the window, persisted message read state, history export from the TUI (handoff `84` out of scope)
- Normal vs debug play-mode switch and interactive debug-window controls (spec `30`)
- Speed multiplier UI (1×/2×/3× hook exists in engine; TUI buttons not wired)
- Multi-scenario support beyond `prototype_vendor_pop_v1`
- Full auth / control-authority graph (`31-agents.md` mid-term)
- Multiplayer tick lifecycle (`SESSION-NOTED.md` 2026-04-16 — not yet in numbered specs)
- Cost perception / PCI model (`SESSION-NOTED.md` 2026-04-16 — not yet in numbered specs)
- Customer-funds rebalance (ADR-0008 decision 107): an agent may later rebalance its `customer_funds_container` from its own funds so settlement obligations can still be met. Until then a clearing whose balance-container row cannot cover the cleared amount fails that transfer whole and does not retry it. Not part of handoff `92`.
- Payment failure actions (ADR-0008 decision 95): a payment that cannot complete takes another action instead of retrying forever. A settlement demand or an invoice stays due. A payment need that starts with the paying agent may later pay what it can. Not part of handoff `92`.

---

## ADRs

Architecture Decision Records live in `docs/spec/72-adr/`.
Any costly-to-reverse choice that deviates from or extends the specs must be recorded there before implementation.
Current ADRs:
- `0001` — SSE chosen as realtime transport for prototype v1 (WebSocket deferred)
- `0002` — Transaction pipeline promoted to `v3_runtime`
- `0003` — Agent-owned transaction-intent generation; release audit gate
- `0004` — Pause completes the current tick; intake freeze removed
- `0005` — Channel-directed spend and scheme-mediated routing. Closed 2026-12-27 after handoffs `88` and `89`. Pops spend at channels; spend reaches the issuer via acquirer, scheme and processor. Replaces the pop→issuer transact path in place, with no schema gate. Delivered in five stages, strictly in order, one handoff each under `docs/spec/`: `77-channel-routing-stage1-handoff.md` (delivered), `78-message-patterns-stage2-handoff.md` (delivered), `79-funding-and-balances-stage3-handoff.md` (delivered), `80-market-at-large-stage4-handoff.md` (`MAL` = Market At Large; delivered), `81-share-of-wallet-stage5-handoff.md` (delivered). Flood remediation `88` and load cadence `89` are delivered.
- `0006` — Bounded client history and server event history. Closed 2026-12-27 after handoff `84`. The TUI holds a window of recent ticks (Stage 1 default `7`; from Stage 2 the default comes from `debug_history_default_ticks`, `--history-ticks` override) and keeps balances and totals whatever the depth; the server keeps `debug_history_max_ticks` ticks of stream events and serves them through `GET /history/events`. No client-side database. Delivered in three stages, in order, one handoff each under `docs/spec/`: `82-tui-bounded-history-stage1-handoff.md` (delivered 2026-12-27, `05b800c`), `83-event-history-store-stage2-handoff.md` (delivered 2026-12-27, `195b834`, clarification `95f3f27`), `84-tui-history-browse-stage3-handoff.md` (delivered 2026-12-27, `30fde73`, client only). The owner reviewed decisions 6–16 on 2026-12-25. Open questions 1–5 stay outside this close. Handoff `90` (TUI section layout) is delivered in the same commit as `82`.
- `0007` — Non-payment consequences. Accepted 2026-12-27. The creditor authors a sequence of warning, penalty and disable_tx on each fee and settlement-demand contract. Handoff `91-non-payment-consequences-handoff.md` is delivered (2026-12-27). The owner ruled that only overdue invoices count in the unpaid aggregate (decision 18). Money storage stays in ADR-0008.
- `0008` — Money storage. Accepted 2026-12-27. Generalizes the existing claim that a Pop has money at the provider into cash-in-hand versus a claim on a custodian, for every agent. Proto-Bank is a default vendor, not a built-in singleton. Handoff `92-money-storage-handoff.md` is implemented (2026-12-28, `7091103`); the delivery review did not accept that commit and ruled decisions 71–81, which are implemented (2026-12-29, `1c46a11`, criteria 16–22). The review of that pass did not accept it. Decisions 83–92 rule the hold amount, the holder-container error, the missing creditor receipt, the transfer serial, the invoice product, same-vendor netting, per-product non-payment, validation order, opening currency, an empty deposit list, and the missing-receipt order. Decision 93 rules the `Spend` ledger. Decision 94 rules the `Withdraw` ledger: acceptance posts `customer_funds` to `settlement_funds`, and payment to the rail posts `settlement_funds` to `withdrawn_funds`. Decision 95 retires payment failure for good from this delivery: an unpaid payment to the rail is retried, and an accepted `Withdraw` is not reversed. Decisions 96–104 rule the per-holder ledger check, the `Withdraw` fee cover, a clearing that may drive the ledger negative, the snapshot ledger rows, the invoice-party codes, unknown posting triggers, and the validation order. The review of that pass (`2d9ea58`) did not accept it. Decision 105 (implemented 2027-01-02, criterion 37) has the Pop cap its `Withdraw` request so that the amount and the fees taken from the same row fit in available balance, using a read-only fee quote from the issuer's vendor. Decision 106 records the accepted readings of that review. Decisions 107 and 108 (owner, 2027-01-01) leave the short clearing transfer and a later `Withdraw` arrival at the instrument as they are. Rebalancing `customer_funds_container` from own funds is deferred. Where things are: `CustodianProduct` in `engine/agents/product.py`; claim rows, stock endpoints (`_Endpoint` / `_Part`), claim-first draw and the custodian gate in `engine/pipeline/executor.py`; `_validate_money_storage` in `engine/config/loader.py`. The default config through 2026-02-01 gives a funds-share sum of `0.2411`. Decisions 58–70 (2026-12-28) are applied. A payment that draws two stocks emits one `value_transfer_event` per stock (ids `xfer_pay_<invoice>_<tick>`, then `_part2`) and one `settlement_resolution_event` whose `transfer_ids` names them (the resolution's singular `transfer_id` is retired); a transfer end that is a holder row carries `source_holder_id` / `source_claim_ref` or `destination_holder_id` / `destination_claim_ref`; the claim leg is `min(claim, amount due)` unrounded and cash gives the rest. The cash behind a claim or a customer-funds row moves in an event of its own (`transfer_id` with `_cash`, `backing_of_transfer_id` naming the transfer, a side with no backing cash null). A custodian that cannot act refuses every movement of its claims, credits and asset-transfer claim ends included, and the gate is checked before any stock is drawn (`_custodian_gate_reason`, `_movement_gate_reason`): a payment stays unpaid and is retried when the gate opens (`_OpenPayable.failed_on_gate`), a refused asset transfer waits in `_pending_transfers` and is retried at `begin_tick` and in every round of the pass. A payment of the overdue aggregate behind a sequence `disable_tx` passes that custodian's gate (`GenericProduct.tx_disabled_only_by`); an operator `DisableTx` is not passed. `F` counts a Pop's claim only while its custodian can pay from it (`GenericPop.unreserved_own_funds`, `PipelineExecutor.pop_claim_payable`); the Pop then pays from cash (`_payer_endpoint`). A vendor side of an invoice settles through the product its role names, or through the vendor's one product when the role names the vendor (`PipelineExecutor._party_product`); a vendor with more than one product always names it (decision 86). `deposit_opening_balances[]` is authored on the custodian product. **Decisions 71–81:** the pending-debit hold of decision 71 is retired by decisions 93 and 94 (see below); on a custodian the counterparty of a product's claim is the vendor that owns the product, of a Pop's claim the Pop (72); an asset-transfer id is `xfer_<owning product_id>_<trigger>_<tick>[_<pop>]_<serial>`, the serial counting from `1` per tick, product, trigger and Pop (74); `custodian_role` is a bound role everywhere and a context reference there is `E_PIPELINE_CONTEXT_REF_INVALID` (75); `settlement_claim_ref` / `fee_claim_ref` are objects `{custodian_role, claim_ref}` equal to an entry of `claims[]` (76); fee invoices and netted settlement-demand invoices are per product, with the product of each vendor side in the grouping key and in the invoice id, and are paid by and to the product they name (77, `PipelineExecutor._party_product`); a banked Pop with `cash_share` 1 authors no custodian row (80); a creditor product with no claim and no payment policy for the invoice category has no receipt, so the payment stays unpaid with `missing_container_mapping` and no container is chosen by its name (81), which is why the scheme, processor and rail profiles author a `fee` payment policy. **Decisions 83–94 (implemented 2026-12-30, criteria 16–32):** every posting moves two rows of `PipelineExecutor.ledger_store` (`LedgerBalanceStore` in `engine/pipeline/postings.py`) by the posted amount in the tick its trigger fires, whatever the asset transfer of that trigger does; the issuer's `customer_funds` ledger path has `{ctx.holder}`, so it keeps one row per holder, opened by the link's `opening_balance`; available balance is that row minus open authorization holds (`GenericProduct.customer_funds_ledger`, `available_balance`), and no accepted clearing, single-message `Spend` or `Withdraw` places a hold (93, 94). A posting rule may be triggered by a settlement demand id and then runs when the demand is `paid` (`_settle_components`); the shipped issuer profile posts `Withdraw` (`customer_funds` to `settlement_funds`), `sd_withdraw_issuer_to_rail` (`settlement_funds` to `withdrawn_funds`) and `sd_load_rail_to_issuer` (`settlement_funds` to `customer_funds`). **Decisions 95–104 (implemented 2026-12-30, criteria 16–36):** no payment fails for good: an unpaid payment to the rail is retried every tick and an accepted `Withdraw` is never reversed (`_withdraw_postings` and `payment_failed_for_good` are gone) (95). A `Withdraw` is accepted only when available balance covers the requested amount plus every fee its acceptance takes from the same `customer_funds` row, otherwise it is rejected whole with `INSUFFICIENT_BALANCE` and nothing posts (97): the instrument compares the balance with the amount (`GenericProduct.covers_withdraw`), and `PipelineExecutor._refuse_uncovered_withdraw` completes the rule once the route is evaluated: `_withdraw_fee_cover` prices the fees of the `Withdraw` without accruing them (`_stage_fees`) and sums those a posting rule takes from the holder's `customer_funds` ledger, over every visit of the instrument on the synchronous route. The amount is never cut: a `Withdraw` for more than the available balance is rejected whole. A clearing posts even when that drives the ledger row below zero; available balance is never below zero (98). Snapshot `ledgers[]` is one entry per ledger row with `holder_id`, read from the ledger store, with the opening amount in `net_amount` (99). Load-time: `E_CUSTOMER_FUNDS_LEDGER_INVALID` (96), `E_INVOICE_PARTY_PRODUCT_INVALID` and `E_FEE_PAYER_MISSING` (101), `E_FEE_TRIGGER_UNKNOWN` for a posting, asset-transfer or settlement-demand trigger that matches nothing (102; `E_SETTLEMENT_DEMAND_TRIGGER_UNKNOWN` is retired), and the reporting order of spec 50 §Money storage, which replaces the order of decision 89 (103): the money-storage checks are one ordered list, `_MoneyStorageChecks.ORDER` in `engine/config/loader.py`, each run over the whole world before the next. Demands whose creditor and debtor are the same vendor are never netted (87, `_queue_settlement_demand_component`). When the debtor is a vendor the non-payment aggregate, the penalty invoice and sequence `disable_tx` are per debtor product: `_aggregate_key` ends with the debtor product, and `GenericProduct` keeps sequence closures keyed `(counterparty_id, product_id)` (88, ADR-0007 decision 19); operator `DisableTx` / `EnableTx` still name a vendor or a Pop. Load-time rules: `E_HOLDER_CONTAINER_INVALID` is strict for an instrument with no `balance_container_ref` (84), `E_CREDITOR_RECEIPT_MISSING` (85), `E_INVOICE_PARTY_PRODUCT_MISSING` (86), `E_CLAIM_OPENING_CURRENCY_INVALID` for an opening row with no `money` section (90), `E_DEPOSIT_OPENING_INVALID` for an authored key on a non-custodian, an empty list included (91). **Decision 105 (implemented 2027-01-02, criterion 37):** in its Withdraw pass the Pop asks `VendorAgent.quote_withdraw_fees` (spec 31 `QuoteWithdrawFees`) for the fees a `Withdraw` of its count and amount would take from its `customer_funds` row, and when amount plus fees exceed available balance it requests the largest smaller amount, in whole units of `amount_scale_dp`, that fits (`GenericPop._withdraw_leaving_room_for_fees`, a bisection over whole units; the count is unchanged; no `Withdraw` when no positive amount fits). The quote is priced by `PipelineExecutor.quote_withdraw_fees`, which evaluates the synchronous route with every gate read as open (`_evaluate_path(gates_open=True)`: no product is asked for its own ratio, so no draw) and sums the same `_withdraw_fees` the acceptance check uses; it accrues, posts, emits and keeps nothing. The Pop and the instrument compare with the same function, `balance_covers` in `engine/agents/product.py`. The pipeline never chooses the amount, and the instrument still accepts or rejects a request whole. No config key was added. The readings the chapters leave room for, and what is still open, are listed in the money-storage entries of `docs/RELEASE-NOTES.md`, decisions 95–104 and decision 105 (**Readings where the chapters leave room**, **Still open**).
- `0009` — Web client as primary UI. Accepted 2026-12-27. The browser UI is the primary operator surface. Vite builds it; the simulation server serves it. The TUI stays as basic server control; new TUI features are disabled unless they are world-level controls. Handoff `93-web-client-handoff.md` is delivered (2026-12-28, `45f8113`); its three review follow-ups are delivered (2026-12-29, `c013e91`). `web-client` was merged to `main` on 2026-12-29 by owner instruction. Play URL is `GET /` after `npm run build` in `frontend/`. Handoff `94-web-client-filters-handoff.md` is delivered on `web-client` (2026-12-29, `e88236f`, `b91f2de`). Review accepted. Handoff `96-web-gates-and-container-kinds-handoff.md` is delivered on `web-client` (2026-12-30, `d9589ad`, `4387b28`). Review accepted. Handoffs `94`, `95` and `96` were merged from `web-client` to `main` on 2026-12-30 by owner instruction.
- `0011` — Neighborhood flow diagram. Accepted 2026-12-29. The first flow visualization is a web neighborhood diagram. The hop count is adjustable while the view is open, from `0` through `8`, default `1`. Handoff `95-neighborhood-flows-handoff.md` is delivered on `web-client` (2026-12-30, `65819ce`, `4a1f1a9`, `b5b6473`), merged to `main` on 2026-12-30 by owner instruction. Review accepted. Time-series charts stay deferred. Handoff `103-flows-navigation-handoff.md` is ready (2027-01-01): focus picker, canvas pan and zoom, layered layout, Transfers and Payments, tick motion, and Open in Flows. Not delivered.
- `0010` — Pop lifecycle and cohort vintages. Proposed 2026-12-27. Tenure is a daily stock on the Pop's instrument link; cohort judgment is a monthly vintage with its own claim row and attributed totals. Hazard is authored as monthly retention. No handoff is ready. Numbered chapters stay unchanged until that handoff.
- `0012` — World Builder editor and assistant. Accepted 2026-12-29; the owner agreed to decisions 20–23. The World Builder gains named operations with preview, confirm, undo and redo; drafts that may be invalid; an export gate; rename rewrite; guided delete; kits; structured inspect and edit; an MCP stdio server; and an in-app assistant with a session-only user key. Handoff `98-world-builder-editor-handoff.md` (spec `97` criteria 1–20, spec `101` criteria 1–8, binding level `v0.5_editor`) is delivered on `world-builder` (2026-12-30, `a5c41a1`). The delivery review did not accept it. Decisions 24–31 rule kit intent ids and route mismatches, settlement in the four-party kit, structured forms, cascade of a last product, companion fixes, `delete_pop` without rebind, and MCP undo and export. The fixes are in `98` §Review fixes (spec `97` criteria 21–30, spec `101` criteria 9–10) and are delivered on `world-builder` (2026-12-31, `db8d2ec`). `world-builder` was merged to `main` on 2026-12-31 by owner instruction, before the delivery review of the fixes; on `main` an issuer that posts on an intent id no profile declares is the loader's `E_FEE_TRIGGER_UNKNOWN` (ADR-0008 decision 102) beside the editor's route mismatch. The fixes: kits read omitted intent ids and `instrument_roles` from the document (several candidates refuse with `missing_argument` and `details.candidates`); a preview carries `route_mismatches[]` and `companion_fixes[]` (editor findings, never a validation code, never applied unasked); `kit_four_party_card_path` settles purchases and refunds at the scheme with the required money fact `scheme.settlement_opening_amount`; `kit_prepaid_issuer` declares `Onboard`; operation and kit forms and the details pane are generated from the catalog, with raw JSON only for a fee `filter`; cascade on a vendor's last product deletes the vendor (`would_leave_vendor_without_product` with `choices`, `unavailable`, `also_deletes`); `delete_pop` offers no rebind (`rebind_not_offered`); MCP has `undo_last {session_id, revision, confirm}` and `export_world {session_id}`, and the in-app assistant is offered neither. It adds no money movement and changes no simulation rule, shipped config, validation code or YAML contract. Where things are: `engine/world_builder/editor/` (sessions, operation registry, operations, drafts, inspect), `engine/world_builder/mcp/` (`python -m engine.world_builder.mcp [--with-ui --port N]`), `engine/world_builder/assistant.py`, `world-builder-frontend/` (bundle committed in `engine/world_builder/ui/`). Validity is always the loader's answer; the editor has no second validator. Operations and kits name no shipped vendor, product or Pop id. No editor source may contain the container names the test `tests/test_money_storage.py::test_default_world_runs_with_the_bank_renamed_and_no_engine_code_names_it` forbids under `engine/`. The fee-document tools are handoff `100`, not delivered. Handoff `105-world-builder-views-handoff.md` (chapter `104` criteria 1–10, spec `97` criteria 31–38, ADR-0012 decisions 32–40) is delivered on `main` (2027-01-02): the three-column page is replaced by six views under one bar, the minimap is the page's own and draws every node, and the kit rulings are in. A purchase or refund posting is read by its debit or credit of the holder's `customer_funds` row, and a rule with `amount_basis: fee_amount` on an intent trigger is neither (`editor/routes.py`, `posting_direction`). Kits read an authorization id from the destination's unused incoming ids and ask (`missing_argument`) when that gives no one answer; the issuer kit binds the roles a route fee or demand reads through `ctx.instrument.<role>` and declares its purchase and refund ids; two roles of one kit party with one name are refused. A preview carries `companion_fixes[]` entries `{fix_id, kind: fix | offer, code, text, operations}` (an offer adds `Load-Funding` to another rail fee and is never applied unasked; read the kind with `companion_fixes.of_kind`) and `withheld_fixes[]` of `{code, reason, text}`. Catalog reference entries carry `posts_customer_funds`, `declares_load`, `resolves_to_class`, and an `x-ref` mark may carry `where`. Every preview note carries `kind`, `message`, `operation`; a refused MCP tool returns `ok: false`, `reason`, `message` and no document. `engine/world_builder/validation.py` gives a loader diagnostic with no single location the node of the party its message quotes (`named_party_node`), which is beyond the handoff text and recorded as an open point. `100` starts after `105` and is not started. Readings, open points and limits are in the entries **World Builder views and kit rulings, ADR-0012 decisions 32–40 (handoff 105)** (the newest), **World Builder editor, review fixes, ADR-0012 decisions 24–31 (handoff 98)** and **World Builder editor and assistant, ADR-0012 (handoff 98)** of `docs/RELEASE-NOTES.md`.
