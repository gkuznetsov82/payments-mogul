# Variables: Stocks & Flows

**Status:** Draft

## Purpose

System dynamics layer explicitly: feedback loops named and linked to ABM outputs.

---

## Consumer funds: two stocks, not one

**Binding:** recorded from the project owner on 2026-12-23 (**ADR-0005**, decisions 4, 6 and 7). Specified; becomes runtime-binding stage by stage: holds with Stage 2 (handoff **`78`**), own funds and instrument balances with Stage 3 (**`79`**), `MAL` — Market At Large — with Stage 4 (**`80`**), share of wallet with Stage 5 (**`81`**). Agent contracts: **`31-agents.md`**. Pipeline mechanics: **`33-transaction-pipeline.md`**.

### Stocks

| Stock | Belongs to | What it is |
|---|---|---|
| **Pop own funds** | Pop, in the Pop's own-funds container | What the pop has, linked to what people earn. It cannot be spent through any instrument. From Stage 5 the Pop settles this stock like any other agent. Bounded; fed by a simple exogenous income per pop. |
| **Instrument balance** | Held at the issuer as customer funds, on the pop's behalf | What a spend through that instrument can draw on. The pop can reach it and tracks it as its available balance, but for the simulation it is a different stock from the pop's own funds. The issuer keeps it split per pop segment and is the authority; the pop observes it. |

### Variables

| Variable | Kind | Owner | Unit | From stage |
|---|---|---|---|---|
| `own_funds` | stock | Pop | amount | 3 |
| `daily_income` | parameter | Pop | amount per pop unit per tick | 3 |
| Instrument balance | stock | Issuer product, per Pop | amount | 3 |
| Holds (open authorizations) | stock | Issuer product, per Pop | amount | 2 |
| Available balance | derived | Issuer product, per Pop | amount | 3 |
| `onboarded_count` | stock | Pop, per instrument link | population | 1 |
| `MAL` mass | derived | Pop | population | 4 (retired in 5) |
| Open authorizations | stock | Channel product | count, amount | 2 |
| `load_target_amount`, `loads_per_month`, `withdraws_per_month` | parameters | Pop, per instrument link | amount per onboarded unit; times per 30 ticks | 3 |

Identities:

- Available balance = the Pop's `customer_funds` ledger balance − open authorization holds. An accepted `Spend` and an accepted `Withdraw` reduce the ledger in the tick they are accepted. A clearing may drive the ledger row below zero. Available balance used for a later `Spend` or `Withdraw` is not below zero.
- `MAL` mass = `pop_count − Σ onboarded_count` (Stage 4).
- The balance-container row `>= 0`, holds `>= 0`, `own_funds >= 0`, at every tick boundary. The `customer_funds` ledger row may be negative after a clearing. When that clearing's balance-container row cannot cover the cleared amount, the asset transfer fails whole and is not retried (ADR-0008 decision 107).

### Flows

| Flow | From | To | Pop intent | From stage |
|---|---|---|---|---|
| Income | outside the model | Pop own funds | none (macroeconomic) | 3 |
| Load | Pop own funds | Instrument balance, through the funding rail | `Load` | 3; from Stage 5 the path is two settlement demands, and the balance rises when the rail has paid the issuer |
| Withdraw | Instrument balance | Pop own funds, through the funding rail | `Withdraw` | 3; from Stage 5 the issuer settles with the rail and the rail settles with the Pop |
| Authorization | Available balance | Holds | `Spend` at a dual-message channel | 2 |
| Spend through an instrument | Instrument balance | issuer settlement, then the route | `Spend` | 1 (balance-limited from 3) |
| Refund | the route, issuer settlement | Instrument balance | `Return` (at a dual-message channel, when the refund clears) | 1 |
| Absorbed by `MAL` | Pop own funds | `MAL` (terminal sink) | none; from Stage 5 a settlement demand, creditor `MAL`, debtor the Pop | 4 |

Flow equations (per tick, per Pop; accepted quantities are what the path returns):

- Income = `pop_count × daily_income`.
- Load requested, per instrument = `max(0, onboarded_count × load_target_amount − available balance) × min(1, loads_per_month / 30)`. The count is `active_count × min(1, loads_per_month / 30)`.
- Withdraw requested, per instrument = `available balance × min(1, withdraws_per_month / 30)`, capped at the largest amount for which that amount plus the fees taken from the same `customer_funds` row fits in available balance, in whole units of `amount_scale_dp` (ADR-0008 decision 105). The count is `active_count × min(1, withdraws_per_month / 30)`.
- Spend approved at the issuer = `requested × (1 − friction) × min(1, available balance / requested)`.
- Absorbed by `MAL` (Stage 4) = `min(MAL mass × daily_active × daily_transact_amount, own_funds × MAL mass / pop_count)`.

### Limits

- `Load` cannot exceed the pop's own funds.
  - Stage 4 narrows this to the share of own funds that belongs to pop mass on resolved instruments: `own_funds × Σ onboarded_count / pop_count`.
  - Stage 5 returns to the plain limit.
- `Spend` through an instrument cannot exceed that instrument's available balance. A `Withdraw` is accepted only when available balance covers the amount that would be accepted plus every fee that acceptance will take from the same `customer_funds` row.
- Absorption by `MAL` cannot exceed the pop's own funds (Stage 4: the share that belongs to `MAL` mass).

### Leaving an instrument

- **Customers leave quietly.** They load less and withdraw, and their spend moves elsewhere. No intent says "I am leaving", and `onboarded_count` does not fall.
- **Issuers offboard.** `Offboard` is the issuer's policy decision to shed customers. It is not specified in any stage yet; it will come with dormancy and profitability rules (**ADR-0005**, open question 8). Until then `onboarded_count` never falls.
- An instrument can therefore carry dormant customers: onboarded population with little or no balance and no spend.

### Limit of a segment-level balance

- The instrument balance is one stock per Pop segment, not per customer.
- Declines for insufficient balance come from the issuer, but appear only when the segment's whole available balance falls short of a tick's demand. Individual customers running dry earlier is not modeled (**ADR-0005**, open question 7).

### Conservation

Within the simulated world, money is created only by income and destroyed only by absorption into `MAL`. Every other flow is a transfer between two stocks.

- Path sinks may hold negative balances; the identity still holds.
- The identity is checked over: Pop own funds, every value container, and the cumulative `MAL` absorbed amount.
- From Stage 5, Pop own funds and the `MAL` receipt are containers. The identity is the change in all container balances equals that tick's income.

## Money storage (ADR-0008)

**Binding** when handoff `92` is delivered.

| Stock | Belongs to | What it is |
|---|---|---|
| **Cash-in-hand** | The holder | Self-custodied fiat. A Pop's cash is `pop_cash`. |
| **E-money claim** | The holder, as a row at the custodian | What the holder can instruct the custodian to pay. The cash sits at the custodian. |
| **Instrument balance** | Claim of the Pop on the issuer | Unchanged in meaning. The issuer is the custodian. Backing cash is `customer_funds_cash_container` at the issuer. |
| **Issuer settlement and fee claims** | Issuer instrument, at its correspondent | The issuer's money, kept at the correspondent. Holder is the instrument `product_id`. Each claim is named by the issuer's `claim_ref`. |

- Pop `own_funds` = cash-in-hand + claims at the Pop's custodian.
- `F` = unreserved cash + unreserved claims the Pop can pay from. A claim counts only when its custodian can act. An unpaid banked `Load` demand reserves those own funds even though the demand debtor is the custodian.
- Income credits cash and claims by `cash_share`.
- Conservation counts cash containers, including `pop_cash`, custodian cash and issuer `customer_funds_cash_container`, plus path-sink and rail vaults and the `MAL` sink. Claims are not added again. The change in those cash stocks equals that tick's income.

### Why the distinction matters

- Loaded money has left the pop's own funds. It is the issuer's float and liability until spent or withdrawn.
- `MAL` and resolved providers compete for the same two things: the pop's population share and the pop's own funds. Funds and share that `MAL` absorbs are unavailable to resolved providers.

### Onboarding and share of wallet

- **Stage 4:** exclusive. Pop mass is partitioned across `MAL` and resolved instruments; onboarding to a resolved instrument moves mass out of `MAL`. Nothing returns it until issuer offboarding is specified.
- **Stage 5:** pops hold several providers at once. Spending needs decide what the Pop pays for. `Load` decides which instrument pays: each need is split in proportion to funds. `MAL` competes for that share like any other provider, and it also absorbs any need that no channel serves.
  - For each need, instrument `i` receives `need × B_i / W` and `MAL` receives `need × F / W`, where `B_i` is the available balance at an instrument that still has active customers, `F` is own funds minus unpaid demands of which the Pop is debtor and minus unpaid banked `Load` demands of that Pop, and `W = Σ B_i + F`.
  - Per instrument link, onboarded mass splits into active and dormant. Only active mass spends. Mass denied at onboarding returns to those who have not onboarded on that link and may apply again.

---

## Contents (to complete)

- Stock variables (levels)
- Flow variables (rates)
- Delays and pipelines
- Loop diagrams or bullet R-charts (Reinforcing / Balancing)
- What remains aggregate vs per-agent
