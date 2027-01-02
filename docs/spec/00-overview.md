# Overview

**Status:** Draft

## Purpose

Payments Mogul is a simulation platform for payments industry. Vision is for it to become a tool that professionals (and wannabes) can use to experiment by building virtual products in the retail payments space, and see how they would perform in a given simulation scenario. This spec sets out descriptions and instructions for agentic AI to implement the actual code, and for any human contributors to understand what was done, and hopefully why.

**Spec root:** `docs/spec/` (flat numbered files plus `72-adr/`).

---

## Elevator pitch & player fantasy

Payments Mogul strives to become the Dwarf Fortress of payments simulation, in a gaming shape. Its ultimate goal is to create simulation environment, combined with procedural generation capability to fill in the world, where users can explore cause and effect loops of the various events and decisions. Backbone of Payments Mogul is the accounting snapshot of the player and other modeled entities recorded every tick. It records the financial status of the world, and can be used to create reports, charts, and analyze behavior. It can be used for educational purposes, financial modeling, and complex what-if analysis. 

## Non-goals

Payments Mogul is the means to an end tool in the shape of the game. It does not strive to simulate the whole world with its infinite complexity. It will prioritize the simulation of relevant behavior in the computationally responsible way. 

## Glossary

Terms fixed by **ADR-0005**. Contracts live in the chapters named; this list only says what each word means.

| Term | Meaning | Where |
|---|---|---|
| **Pop** | An aggregate segment of consumers, modeled as stocks and flows, not as persons. | `31` |
| **Instrument** | A payment product a Pop holds and pays with, for example a prepaid card. Issued by an issuer. | `31` |
| **Issuer** | The institution that issues the instrument and holds the customer's balance. | `20` |
| **Channel** | Where a Pop spends: a card-accepting merchant, an ATM, a QR merchant. | `20`, `31` |
| **Acquirer** | The merchant's provider. Submits the merchant's transactions to the scheme. | `20` |
| **Scheme** | The payment network. Routes between acquirers and issuers and sets the rules. | `20` |
| **Processor** | The technical processor an issuer appoints. Sits between scheme and issuer. | `20` |
| **Funding rail** | The rail that carries money into and out of an instrument: bank transfer, card top-up, cash agent. | `20` |
| **Rest-of-World (RoTW)** | Parties that exist in the world but are not resolved as institutions. | `01`, `11` |
| **Path sink** | A Rest-of-World party that sits on a route and plugs into resolved agents: merchant, acquirer, scheme, processor, funding rail. | `31` |
| **`MAL` — Market At Large** | The terminal sink. Everything on the transacting side that the scenario does not simulate. It competes with resolved providers for pops and their funds, absorbs spend with no further simulation, and plugs into nothing. | `11`, `31` |
| **Root intent** | An economic intent that starts a flow. A Pop emits `Spend`, `Return`, `Load`, `Withdraw` and `Onboard`. | `31`, `33` |
| **Channel message** | What a channel turns a spend or a refund into: a single financial message, or an authorization followed by a clearing. | `33` |
| **Authorization** | The request to approve a spend or a refund. The issuer answers the same day; for a spend it reserves the money. | `20`, `33` |
| **Clearing** | The message that completes an authorized spend or refund and moves the money. The channel decides when to send it. | `20`, `33` |
| **Hold** | Money reserved at the issuer by an authorization until its clearing. | `31`, `32` |
| **Pop own funds** | The Pop's own money, linked to what people earn. Not spendable through an instrument. From ADR-0008: cash-in-hand plus a bank claim. | `32` |
| **Cash-in-hand** | Fiat the holder keeps. Self-custodied. | `32` |
| **E-money claim** | A fiat balance kept at a custodian. The holder reads it and instructs the custodian. | `32` |
| **Custodian** | The institution that holds the cash behind a claim. An issuer is custodian of customer funds. A bank is custodian of deposits. | `31`, `32` |
| **Instrument balance** | Money held at the issuer on the Pop's behalf. What a spend through that instrument draws on. | `32` |
| **Available balance** | Instrument balance minus holds. | `32` |
| **Share of wallet** | The part of a Pop's spend that a provider receives. Follows what the Pop has loaded. Spending needs decide what is bought; they do not choose the provider. | `31`, `32` |
| **Spending need** | One line of what a Pop pays for: geography, merchant category, in-person or e-commerce, share of spend, and average ticket. | `31` |
| **Acceptance ratio** | The share of a requested quantity that a product, or a whole route, accepts. | `33` |
| **Intent context** | The Pop, instrument, origin and upstream product carried by every intent. | `33` |

_Still to add: MDR, interchange and other fee terms, with **`21-fee-economics.md`**._

---

## Document map

### Root & framing

- **`00-overview.md`** — This file: pitch, fantasy, non-goals, glossary, doc map, conflict rules.
- **`01-principles.md`** — Sterman-style rules: feedback-first, “just enough” scope, agentic emergence, what is *not* simulated; success metrics (“planning tool” vs “game”).

### Product & game design

- **`10-player-journey.md`** — Session loop: start scenario → decisions → ticks → reports → win/lose or score; save/load; difficulty knobs.
- **`11-scenarios.md`** — Scenario catalog: starting market, competitors, regs, seed data; selection and parameterization (YAML entry points).
- **`12-ui-ux-spec.md`** — Information architecture, screens, density, keyboard paths; industrial/command-center aesthetic (palette, type, no plastic); map vs ledger vs “Victoria 3” industrial vibe.
- **`13-content-style.md`** — Voice for copy, labels, tooltips, error tone; number formatting (currency, basis points).

### Domain model (payments “physics”)

- **`20-payment-rails.md`** — Four-party model and extensions: who pays whom, settlement timing, chargebacks (in/out of scope).
- **`21-fee-economics.md`** — Fee types, caps, pass-through vs markup; constraints (**interchange vs MDR**, etc.); formulas in words + variables.
- **`22-regulatory-pressure.md`** — What regulation *does* in the sim (caps, routing, liability shifts); triggers and delayed effects (feedback loops).
- **`23-metrics-kpis.md`** — P&L lines, network stats, churn definitions; scoreboard vs drill-down.

### Simulation engine (Mesa + dynamics)

- **`30-architecture.md`** — Tick model, random seeds, determinism policy, performance targets, threading/async boundaries.
- **`31-agents.md`** — Agent types: state, behaviors per tick, observations, decisions (rules + tunables); interaction matrix.
- **`32-variables-stocks-flows.md`** — System dynamics: stocks, flows, delays, feedback loops; what is ABM vs aggregate.
- **`33-transaction-pipeline.md`** — Intent → auth → capture → settlement (as simplified as needed); failure modes vs P&L.
- **`34-events-scheduler.md`** — Shocks, calendars, scenario hooks.

### Configuration & data

- **`40-yaml-config.md`** — File layout, anchors/aliases, inheritance, validation ownership (Pydantic ↔ file shape).
- **`41-balance-knobs.md`** — Tunables: name, default, range, design intent, sensitivity notes.
- **`42-fixtures-and-snapshots.md`** — Golden runs, snapshot format for regression.

### Validation & APIs

- **`50-validation-rules.md`** — Hard vs soft constraints; error codes; invalid plans in UI.
- **`51-api-contract.md`** — REST/WebSocket or SSE: subscribe, stream deltas, pause/resume, export; OpenAPI-oriented outline.
- **`52-realtime-ui-protocol.md`** — Dashboard message shapes: throttling, coalescing, snapshot + patch.

### Frontend

- **`60-screen-specs.md`** — Per-screen components, data binding, empty/error states.
- **`61-charts-and-metrics.md`** — Chart ↔ loop mapping; axes, units, alert thresholds.
- **`62-design-tokens.md`** — Colors, spacing, typography (e.g. JetBrains Mono), sharp borders, primitives.

### Quality, ops, ADRs

- **`70-test-strategy.md`** — Property tests on economics, golden scenarios, API contract tests, UI smoke scope.
- **`71-implementation-roadmap.md`** — Phases and explicit “done” per phase.
- **`72-adr/`** — Architecture Decision Records for costly-to-reverse choices only. `0007` (non-payment consequences) is accepted; handoff `91` was delivered 2026-12-27. `0008` (money storage) is accepted; handoff `92` is implemented and not accepted. Decisions 71–108 answer the delivery review. Decision 93 rules the `Spend` ledger. Decision 94 rules the `Withdraw` ledger. Decision 95 retires payment failure for good from this delivery. `0009` (web client as primary UI) is accepted; handoff `93` is delivered and merged. Handoff `94` (web filters, World layout and in-app links) is delivered and merged. `0010` (pop lifecycle and cohort vintages) is proposed. `0011` (neighborhood flow diagram) is accepted; handoff `95` is delivered and merged. Handoff `96` (web gate labels and container kinds) is delivered and merged. Handoff `103` (Flows focus, canvas, layout, layer names, motion and Open in Flows) is ready and not delivered. `0012` (World Builder editor, design assistant, and local fee-document tools) is accepted. Handoff `98` was merged to `main` on 2026-12-31. Decisions 32–40 rule the kit review and the page views. Handoff `105` is ready, and `100` follows it.
- **`73-transaction-pipeline-handoff.md`** — RACI boundaries and prioritized implementation handoff backlog for transaction pipeline delivery.
- **`74-world-builder-config-designer.md`** — Standalone World Builder (`v0_viewer`) product and contract spec for YAML validate/normalize/visualize/export flow.
- **`75-world-builder-handoff.md`** — RACI boundaries and prioritized implementation handoff backlog for World Builder delivery.
- **`97-world-builder-editor.md`** — World Builder `v0.5_editor`: operation catalog, kits, saved drafts, structured widgets, guided delete, and design assistant. Amended 2027-01-02 by decisions 32–38.
- **`98-world-builder-editor-handoff.md`** — Editor handoff. Delivered and merged to `main` 2026-12-31. The review of those fixes is ruled. Follow-up is handoff `105`.
- **`99-world-builder-fee-documents.md`** — Local parsers and fee templates for confidential processor and MCBS documents. Ready. Handoff `100` starts after handoff `105`.
- **`100-world-builder-fee-documents-handoff.md`** — Fee-document handoff. Ready. Starts after the review fixes of `98`.
- **`101-world-builder-mcp.md`** — MCP interoperability contract so other AI hosts can add World Builder. Amended 2027-01-02 for preview notes and tool refusals.
- **`102-world-builder-learning-path.md`** — Short brief other AI tools read before calling World Builder. Served as MCP resource `payments-mogul://brief`.
- **`104-world-builder-views.md`** — World Builder page views: World, Graph, Kits, Checks, Assistant, and Draft, and a minimap that shows the nodes outside the current view. Ready 2027-01-02.
- **`105-world-builder-views-handoff.md`** — Handoff for those views and for kit decisions 32–38. Ready 2027-01-02. Not delivered.
- **`76-tui-reconnect-handoff.md`** — Implementation handoff for the TUI manual reconnect action.
- **`77-channel-routing-stage1-handoff.md`** — Implementation handoff for channel-directed spend, Stage 1 (ADR-0005; ready for implementation).
- **`78-message-patterns-stage2-handoff.md`** — Implementation handoff for Stage 2 of ADR-0005: authorization and clearing as channel message patterns (after `77`).
- **`79-funding-and-balances-stage3-handoff.md`** — Implementation handoff for Stage 3 of ADR-0005: pop own funds, instrument balances, `Load` / `Withdraw`, onboarding in the pipeline (after `78`).
- **`80-market-at-large-stage4-handoff.md`** — Implementation handoff for Stage 4 of ADR-0005: `MAL` (Market At Large) with exclusive onboarding (delivered 2026-12-26).
- **`81-share-of-wallet-stage5-handoff.md`** — Implementation handoff for Stage 5 of ADR-0005: multi-provider onboarding, spending needs, share of wallet, merchant coding, active and dormant stocks, and settlement of loads, withdrawals and `MAL` absorption (after `80`; ready).
- **`82-tui-bounded-history-stage1-handoff.md`** — Implementation handoff for Stage 1 of ADR-0006: the TUI holds a bounded window of recent events (client only). Delivered 2026-12-27 (`05b800c`).
- **`83-event-history-store-stage2-handoff.md`** — Implementation handoff for Stage 2 of ADR-0006: server event history store, history endpoint, snapshot additions. Delivered 2026-12-27 (`195b834`, clarification `95f3f27`).
- **`84-tui-history-browse-stage3-handoff.md`** — Implementation handoff for Stage 3 of ADR-0006: the TUI reads history from the server. Delivered 2026-12-27 (`30fde73`). ADR-0006 is closed.
- **`85-funding-rail-settlement-review-handoff.md`** — Review note from implementation to architecture (2026-12-26). The ruling is in ADR-0005 decisions 37–43 and handoff `81`. The note itself is not a contract.
- **`86-stage5-remediation-handoff.md`** — Remediation handoff after the Stage 5 delivery: settlement-demand `netting`, a `Load` rejected when the instrument cannot take it, and a settlement pass with no fixed round cap.
- **`87-tui-message-flood-and-fee-funding-review-handoff.md`** — Review note from implementation to architecture (2026-12-26). The owner ruled on 2026-12-27. The note itself is not a contract.
- **`88-settlement-message-flood-handoff.md`** — Handoff for the settlement retry rule, non-repeating failure messages, and issuer own funds opening at 15,000 (delivered 2026-12-27).
- **`89-load-cadence-and-funds-share-handoff.md`** — Handoff for `loads_per_month` and `withdraws_per_month`, and for a default world that holds about 25% of wallet funds on the cards on the first day of month 2. Delivered 2026-12-27 (`52a9612`). ADR-0005 is closed. The owner confirmed load targets Alpha `200` and Beta `120`.
- **`90-tui-section-layout-handoff.md`** — Handoff for TUI sub-tabs and scope selectors on World, Books and Accounts, and for detail panes on Obligations, Messages and Logs. Delivered 2026-12-27 (`05b800c`), with handoff `82`.
- **`91-non-payment-consequences-handoff.md`** — Handoff for ADR-0007: creditor-authored warning, penalty and `disable_tx`, and TUI `DisableTx` / `EnableTx` against one counterparty. Delivered 2026-12-27 (`e97a0dc`). The owner ruled that only overdue invoices count in the unpaid aggregate.
- **`92-money-storage-handoff.md`** — Handoff for ADR-0008: cash-in-hand and claims on a custodian, default bank, issuer cash at the correspondent. Implemented 2026-12-28 (`7091103`). Delivery review did not accept it. The third fix pass `2d9ea58` (decisions 95–104) is not accepted. Decision 105 is the current fix; decision 106 records accepted readings. Decisions 107 and 108 leave the short clearing transfer and a later `Withdraw` arrival as they are. Rebalancing `customer_funds_container` from own funds is deferred. Decision 95 retires payment failure for good from this delivery.
- **`93-web-client-handoff.md`** — Handoff for ADR-0009: browser UI at TUI parity, served by the simulation server. Delivered and merged 2026-12-28 (`3825345`).
- **`94-web-client-filters-handoff.md`** — Handoff for web-client filters, closed obligations, a merged World / Agents pane, and in-app links. Delivered on `web-client` 2026-12-29 (`e88236f`, `b91f2de`). Merged to `main` 2026-12-30.
- **`95-neighborhood-flows-handoff.md`** — Handoff for the web neighborhood diagram, an adjustable hop count, and snapshot `bound_products`. Delivered on `web-client` 2026-12-30 (`65819ce`, `4a1f1a9`, `b5b6473`). Merged to `main` 2026-12-30.
- **`96-web-gates-and-container-kinds-handoff.md`** — Handoff for web gate groups that name their scope, and for Balances rows that say cash in hand or claim. Delivered on `web-client` 2026-12-30 (`d9589ad`, `4387b28`). Merged to `main` 2026-12-30.
- **`103-flows-navigation-handoff.md`** — Handoff for a Flows focus picker, canvas pan and zoom, a layered layout, the layer names Transfers and Payments, motion along a committed-tick edge, and Open in Flows. Ready 2027-01-01. Not delivered.

### Ideation notes (non-authoritative)

- **`unstructured-notes/`** — Scratch and ideation notes only. These files are not implementation-driving specs and do not participate in conflict resolution.

---

## When specs conflict (which file wins)

1. **Numbers and formulas** — `21-fee-economics.md` and `40-yaml-config.md` are authoritative; other docs reference them, not duplicate literals.
2. **Agent behavior** — `31-agents.md` is authoritative for what each agent does; sim mechanics defer to `30`–`34` for mechanics detail.
3. **API and validation** — `50-validation-rules.md` and `51-api-contract.md` over informal mentions elsewhere.
4. **UI look and IA** — `12-ui-ux-spec.md`, `62-design-tokens.md`, and `60-screen-specs.md` over stray UI notes in backend docs.
5. **Recorded architecture choices** — a numbered ADR in `72-adr/` beats older narrative in other specs until those specs are updated.
6. **This overview** — authoritative for *where* topics live; if two non-ADR specs disagree on substance, prefer the more specific doc for that subdomain (see **Document map** above), then reconcile by editing the stale file.
7. **Unstructured notes do not override specs** — `docs/spec/unstructured-notes/` never overrides numbered specs or ADRs.

---

## Implementation lock order (for implementers)

1. `00` → `01`
2. Domain: `20`–`23`
3. Simulation: `31`–`34` (with `30` as cross-cutting architecture)
4. Config: `40`–`42`
5. API / validation: `50`–`52`
6. UI: `12` and `60`–`62`
**Single source of truth:** Put *numbers* and *formulas* in `21` and `40`; reference them from code or generated constants, not scattered READMEs.

**Agent coverage:** Every agent behavior should be traceable to an entry or subsection in `31` (inputs, outputs, tunables) so Mesa code maps 1:1 to spec.
