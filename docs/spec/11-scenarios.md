# Scenarios

**Status:** Draft

## Purpose

Scenario catalog, **world construction** (resolved markets vs ROW), and how runs are parameterized from configuration. For *why* worlds are layered, how pops vs institutions work, and procedural vs authored philosophy, see **`01-principles.md`**.

---

## Scenario types (overview)

Scenarios differ by **what is resolved at full fidelity**, **what ROW supplies**, and **how the initial world is produced**:

- **Authored / curated** — Hand-tuned starting graphs, pops, and parameters (closest to a fixed “historical” or designer scenario). Use when you want exact reproducibility and narrative control.
- **Data-informed** — Starting aggregates (or partial institution lists) imported or copied from real-world summaries; remainder filled by generators or defaults. Roadmap item; depends on data pipeline and validation rules.
- **Procedural (seed + constraints)** — **Seed-based** generation that satisfies a **constraint profile** (schemes, concentration, population/macro proxies, penetration, tourism/seasonality, etc.) without listing every entity by hand. Primary path for “impossible to fully observe” markets.

Pre-play **world history** (burn-in / legends) is specified in principle in **`01-principles.md`**; schedule and mechanics belong in **`30-architecture.md`** and **`34-events-scheduler.md`** when implemented.

---

## Markets vs Rest-of-World

Each scenario declares one or more **Markets** (fully simulated slices) and an optional **ROW** aggregate. Definitions and rationale: **`01-principles.md`** (Markets and Rest-of-World).

- **Market** — Closure of institutions, pops, rails, and local rules simulated in detail for that run. May be geographic (e.g. country, region) or **logical** (e.g. addressable user universe for a global platform).
- **ROW** — Boundary conditions and aggregate counterparties; not individual foreign issuers/acquirers unless promoted into a market for that scenario.

Scenario YAML (or equivalent) should make **market boundaries and ROW linkage** explicit so configs do not silently imply “one country = whole world.”

---

## Prototype starter scenario (vertical slice)

For the bare-bones server/client/API prototype, define one canonical scenario profile:

- **Scenario id:** `prototype_vendor_pop_v1`
- **Intent:** Validate end-to-end command flow and realtime state updates with minimal simulation complexity.
- **World shape:**
  - Exactly **one** `VendorAgent` who has **one** `Product` of type `RetailPayment-Card-Prepaid`
  - Exactly **one** `Pop` segment
  - `MAL` (Market At Large) instance with which all `Pop` starts as onboarded
  - No additional institutions required beyond optional placeholder environment defaults
- **Deterministic initialization:**
  - Fixed scenario seed (single default seed value for test fixtures)
  - Stable generated identifiers for vendor and pop in this scenario profile
- **Initial action state:**
  - Pop starts as **not onboarded** to the vendor
  - Vendor starts as **accepting onboarding** and **accepting transact actions**
- **Prototype completion condition (scenario-local):**
  - At least one successful `Onboard` outcome and at least one successful `Transact` outcome are observed in committed ticks.

All richer scenario variety (multiple vendors/pops, competitive structures, regulation depth) is deferred to later phases.

### World shape after ADR-0005

**Binding:** runtime-binding (**ADR-0005**, closed 2026-12-27). This replaces the world shape bullets above; the old shape is retired, not kept as an alternative. `scenario.id` stays `prototype_vendor_pop_v1`. The world shape is:

- **One resolved institution:** the issuer `VendorAgent` with one `RetailPayment-Card-Prepaid` product (the instrument).
- **Four Rest-of-World sinks**, each a `VendorAgent` with one product:
  - card-accepting merchants (`SinkChannelProduct`, the channel Pops spend at),
  - acquirers (`SinkProduct`),
  - payment scheme (`SinkProduct`),
  - payment processor (`SinkProduct`).
- **One Pop segment** that holds the instrument (`product_links[]`) and spends at the merchant channel (`channel_links[]`).
- Initial state and completion condition are as above. A successful `Transact` outcome now means a `Spend` accepted along the whole route channel → acquirer → scheme → processor → issuer.

`MAL` is not part of this world shape yet and is **not** replaced by `channel_links[]`; see below.

### World shape by stage of ADR-0005

Each stage changes the one prototype world in place. `scenario.id` stays `prototype_vendor_pop_v1`. Stages 2–5 apply when their handoffs (**`78`**–**`81`**) are delivered.

| Stage | Change to the world |
|---|---|
| 1 | As in "World shape after ADR-0005". |
| 2 | The merchant channel becomes a dual-message channel: authorization on the day of the spend, clearing one day later. Refunds follow the same pattern. |
| 3 | A fifth Rest-of-World sink is added: the funding rail (`SinkProduct`). The Pop gets own funds and income, and loads the instrument. The issuer's seeded customer-funds balance is removed. |
| 4 | `MAL` is present. The whole Pop starts on `MAL`; the issuer wins population from it by onboarding. |
| 5 | A second resolved issuer with its own instrument is added. The Pop declares spending needs. The merchant channel serves the domestic needs it can take; overseas needs have no channel and go to `MAL`. Both issuers appoint the same scheme, processor and funding rail. The Pop settles loads with the rail; the rail settles with the issuer. |
| ADR-0008 | A default bank vendor holds Pop claims and issuer settlement and fee claims. The Pop keeps 20% of own funds as cash. A banked `Load` is instructed to the bank, which forwards `Load-Funding` and pays the rail. Issuer customer-funds cash stays at the issuer. |

Completion condition by stage (scenario-local, in committed ticks):

- Stage 2: at least one `Spend` is authorized in one tick and cleared in a later tick.
- Stage 3: at least one `Load` succeeds, and at least one `Spend` is reduced or rejected because of the balance.
- Stage 4: `MAL` absorbs spend in the first tick, and its population share falls over time.
- Stage 5: both instruments and `MAL` receive spend in the same tick. Each need keeps its category mix, and the instrument split follows loaded funds. At least one need with no channel is absorbed by `MAL`. A `Load` accepted in one tick is spendable from the next tick, after the rail has paid the issuer.

### `MAL` — Market At Large, the terminal sink (Stage 4 of ADR-0005; delivered 2026-12-26)

Recorded from the project owner, 2026-12-23 (**ADR-0005**, decisions 6 and 7).

- `MAL` stands for **Market At Large**. It stands in for everything on the transacting side that the scenario does not simulate.
- It competes with resolved providers for pops. All pops start on it.
- Pop mass on `MAL` has its spend absorbed by `MAL` with no further simulation. `MAL` takes market share and takes funds out of the pop's own funds, so neither is available to resolved providers.
- `MAL` connects to nothing else. It is the ultimate sink.
- It is different in kind from the merchant, acquirer, scheme, processor and funding-rail sinks. Those are **path sinks**: they sit on a route and plug into resolved agents.

Staging:

- **Stage 4:** `MAL` arrives with exclusive onboarding. A unit of pop is on `MAL` or on a resolved instrument; onboarding to a resolved instrument moves pop mass out of `MAL`. Nothing moves it back until issuer offboarding is specified (**ADR-0005**, open question 8).
- **Stage 5:** pops can onboard with many providers at once. Spending needs decide what is paid for. Loaded funds decide which instrument pays. `MAL` takes its funds share, and it absorbs every need that no channel serves.

Contracts: **`31-agents.md`** (Stage 4 and Stage 5 contracts), **`32-variables-stocks-flows.md`**, **`40-yaml-config.md`** (`world.mal`).

---

## Contents (to complete)

- Scenario list: names, intent, default markets, default player role
- Competitors, regulation hooks, and seed data references per scenario
- **Constraint profiles** for procedural scenarios (schema lives in **`40-yaml-config.md`**; validation in **`50-validation-rules.md`**)
- YAML (or config) entry points per scenario
- Unlock / progression (if any)
- Reproducibility: seeds, fixed vs random components (**`30-architecture.md`** for determinism policy)
