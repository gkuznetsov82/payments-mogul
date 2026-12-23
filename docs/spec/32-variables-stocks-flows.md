# Variables: Stocks & Flows

**Status:** Draft

## Purpose

System dynamics layer explicitly: feedback loops named and linked to ABM outputs.

---

## Consumer funds: two stocks, not one (direction only)

**Binding:** direction recorded from the project owner on 2026-12-23 (**ADR-0005**, decisions 4, 6 and 7). Not runtime-binding yet. Own funds and instrument balances arrive in Stage 3, `MAL` in Stage 4, share of wallet in Stage 5; exact variables and parameters are specified with each stage.

### Stocks

| Stock | Belongs to | What it is |
|---|---|---|
| **Pop own funds** | Pop (macroeconomic) | What the pop has, linked to what people earn. It cannot be spent through any instrument. Cash on hand would be the exception; cash is not modeled. Bounded; fed by a simple exogenous income per pop. |
| **Instrument balance** | Held at the issuer as customer funds, on the pop's behalf | What a spend through that instrument can draw on. The pop can reach it and tracks it as its available balance, but for the simulation it is a different stock from the pop's own funds. The issuer keeps it split per pop segment and is the authority; the pop observes it. |

### Flows

| Flow | From | To | Pop intent |
|---|---|---|---|
| Income | outside the model | Pop own funds | none (macroeconomic) |
| Load | Pop own funds | Instrument balance | `Load` |
| Withdraw | Instrument balance | Pop own funds | `Withdraw` |
| Spend through an instrument | Instrument balance | issuer settlement, then the route | `Spend` |
| Refund | the route, issuer settlement | Instrument balance | `Return` |
| Absorbed by `MAL` | Pop own funds | `MAL` (terminal sink) | `Transact` of pops onboarded to `MAL` |

### Limits

- `Load` cannot exceed the pop's own funds.
- `Spend` and `Withdraw` through an instrument cannot exceed that instrument's balance.

### Why the distinction matters

- Loaded money has left the pop's own funds. It is the issuer's float and liability until spent or withdrawn.
- `MAL` and resolved providers compete for the same two things: the pop's population share and the pop's own funds. Funds and share that `MAL` absorbs are unavailable to resolved providers.

### Onboarding and share of wallet

- **Stage 4:** exclusive. Pop mass is partitioned across `MAL` and resolved instruments; onboarding to a resolved instrument moves mass out of `MAL`.
- **Stage 5:** pops hold several providers at once. `Load` decides where spend follows: a pop spends through an instrument what it has loaded onto it. `MAL` competes for that share like any other provider.

---

## Contents (to complete)

- Stock variables (levels)
- Flow variables (rates)
- Delays and pipelines
- Loop diagrams or bullet R-charts (Reinforcing / Balancing)
- What remains aggregate vs per-agent
