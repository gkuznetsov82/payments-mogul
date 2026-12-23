# Variables: Stocks & Flows

**Status:** Draft

## Purpose

System dynamics layer explicitly: feedback loops named and linked to ABM outputs.

---

## Consumer funds: two stocks, not one (direction only)

**Binding:** direction recorded from the project owner on 2026-12-23 (**ADR-0005**, decisions 4 and 6). Not runtime-binding. Exact variables, parameters and the stage that introduces them are specified with Stage 3 of ADR-0005 or later.

### Stocks

| Stock | Belongs to | What it is |
|---|---|---|
| **Pop own funds** | Pop (macroeconomic) | What the pop has, linked to what people earn. It cannot be spent through any instrument. Cash on hand would be the exception; cash is not modeled. |
| **Instrument balance** | Held at the issuer as customer funds, on the pop's behalf | What a spend through that instrument can draw on. The pop can reach it and tracks it as its available balance, but for the simulation it is a different stock from the pop's own funds. |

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

Open points are listed in **ADR-0005** (open questions 1–5): where the per-pop instrument balance is kept, what feeds own funds, and how `MAL` onboarding relates to onboarding with resolved instruments.

---

## Contents (to complete)

- Stock variables (levels)
- Flow variables (rates)
- Delays and pipelines
- Loop diagrams or bullet R-charts (Reinforcing / Balancing)
- What remains aggregate vs per-agent
