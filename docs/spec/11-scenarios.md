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
  - `MAL` instance with which all `Pop` starts as onboarded 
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

**Binding:** runtime-binding (**ADR-0005**, Accepted 2026-12-23). This replaces the world shape bullets above; the old shape is retired, not kept as an alternative. `scenario.id` stays `prototype_vendor_pop_v1`. The world shape is:

- **One resolved institution:** the issuer `VendorAgent` with one `RetailPayment-Card-Prepaid` product (the instrument).
- **Four Rest-of-World sinks**, each a `VendorAgent` with one product:
  - card-accepting merchants (`SinkChannelProduct`, the channel Pops spend at),
  - acquirers (`SinkProduct`),
  - payment scheme (`SinkProduct`),
  - payment processor (`SinkProduct`).
- **One Pop segment** that holds the instrument (`product_links[]`) and spends at the merchant channel (`channel_links[]`).
- Initial state and completion condition are as above. A successful `Transact` outcome now means a `Spend` accepted along the whole route channel → acquirer → scheme → processor → issuer.

`MAL` is not part of this world shape yet and is **not** replaced by `channel_links[]`; see below.

### `MAL` — the terminal sink (definition; Stage 4 of ADR-0005, not in config or runtime yet)

Recorded from the project owner, 2026-12-23 (**ADR-0005**, decisions 6 and 7).

- `MAL` stands in for everything on the transacting side that the scenario does not simulate.
- It competes with resolved providers for pops. Per the world shape above, all pops start onboarded to it.
- A pop onboarded to `MAL` has its `Transact` intents absorbed by `MAL` with no further simulation. `MAL` takes market share and takes funds out of the pop's own funds, so neither is available to resolved providers.
- `MAL` connects to nothing else. It is the ultimate sink.
- It is different in kind from the merchant, acquirer, scheme and processor sinks. Those are **path sinks**: they sit on a route and plug into resolved agents.

Staging:

- **Stage 4:** `MAL` arrives with exclusive onboarding. A unit of pop is on `MAL` or on a resolved instrument; onboarding to a resolved instrument moves pop mass out of `MAL`.
- **Stage 5:** pops can onboard with many providers at once. Spend follows `Load`, and `MAL` takes its share of wallet on the same terms as every other provider.

Open (**ADR-0005**, open question 1): what the name abbreviates.

---

## Contents (to complete)

- Scenario list: names, intent, default markets, default player role
- Competitors, regulation hooks, and seed data references per scenario
- **Constraint profiles** for procedural scenarios (schema lives in **`40-yaml-config.md`**; validation in **`50-validation-rules.md`**)
- YAML (or config) entry points per scenario
- Unlock / progression (if any)
- Reproducibility: seeds, fixed vs random components (**`30-architecture.md`** for determinism policy)
