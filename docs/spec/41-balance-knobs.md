# Balance Knobs

**Status:** Draft

## Purpose

Central table of tunables: defaults, ranges, design intent (for scenarios and balancing), including **simulation pacing** and **debug retention** bounds.

**Cross-references:** YAML keys **`40-yaml-config.md`**; pacing semantics **`30-architecture.md`**.

---

## Simulation pacing and debug window (placeholders)

- **`tick_wall_clock_base_ms`** — Default minimum milliseconds between ticks at **1×** after simulated work completes; **min/max** bounds for UI sliders and config validation. Final defaults **after** performance testing.
- **`debug_history_max_ticks`** — Upper bound on rolling **debug** history length; may depend on target machine profile.
- **`debug_history_default_ticks`** — Optional default when enabling debug mode.

_Full knob table (units, linked formulas, sensitivity) still to complete._

---

## Consumer funds and message-pattern knobs (ADR-0005, Stages 2–5)

Keys: **`40-yaml-config.md`**. Formulas: **`32-variables-stocks-flows.md`**. Values in shipped configs are placeholders until a balancing pass.

| Knob | Where | Unit | Range | Design intent | What happens at the extremes |
|---|---|---|---|---|---|
| `capture_delay_days` | channel product | ticks | `>= 1` | How long money stays reserved before it moves, and how long a refund takes to arrive | Large values grow holds and shrink available balance |
| `capture_rate` | channel product | share | `0..1` | Share of approvals that become sales | `0`: nothing ever clears; holds are released without money moving |
| `own_funds.opening_amount` | Pop | amount per pop unit | `>= 0` | Starting wealth | `0`: the first loads wait for income |
| `own_funds.daily_income` | Pop | amount per pop unit per tick | `>= 0` | The macroeconomic ceiling on everything a Pop can load or spend | `0`: own funds only fall; spend dies out |
| `load_target_amount` | Pop instrument link | amount per onboarded unit | `>= 0` | How much a customer keeps on the instrument | `0`: never loads. Very high: own funds drain into the instrument |
| `daily_load` | Pop instrument link | share per tick | `0..1` | How fast the gap to the target closes | `1`: tops up fully every tick |
| `daily_withdraw` | Pop instrument link | share per tick | `0..1` | Leakage of balance back to own funds | High values fight `daily_load` and churn the funding rail |

Calibration notes:

- Income against demand. Per pop unit, spend demand per tick is `daily_active × daily_transact_amount`. If `daily_income` is above it, own funds grow without bound. If below, spend is income-limited and issuers see declines for insufficient balance.
- Target against demand. `load_target_amount` below one tick's demand per onboarded unit makes balance the binding limit on spend.
- Leaving quietly. A Pop leaves an instrument through `daily_load` of zero and `daily_withdraw` above zero. From Stage 5, `daily_attrition` also moves active customers to dormant. Denied onboarding returns to those who have not onboarded and may apply again.
- Decline signal. Declines for insufficient balance start only when a segment's whole available balance is below one tick's demand. With a target of several ticks of demand, they appear late and abruptly.
- Stage 4. `MAL` can absorb at most its per-capita share of own funds per tick. With income above demand, own funds accumulate on the `MAL` side as well.
- Stage 5. Share of wallet is the ratio of loaded balance to all funds, applied inside each spending need. `load_target_amount` and `daily_load` are the levers a provider's attractiveness will act on later. Need shares set the mix of what is bought; they do not choose the instrument. A load raises the balance only after the rail has paid the issuer.

---

## Contents (to complete)

- Knob name, unit, default, min/max (broader catalog)
- Linked agents or formulas
- Sensitivity notes and failure modes when extreme
