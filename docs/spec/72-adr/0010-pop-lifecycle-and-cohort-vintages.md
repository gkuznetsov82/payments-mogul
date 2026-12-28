# ADR 0010: Pop Lifecycle and Cohort Vintages

- **Status:** Proposed
- **Date:** 2026-12-27
- **Builds on:** ADR-0005 (active and dormant stocks; `daily_attrition`; one instrument balance per Pop), ADR-0008 (instrument balance as a claim keyed by holder and `claim_ref`)
- **Acceptance:** The owner asked on 2026-12-27 for a Sterman-style encoding of card-cohort lifecycle: retention and spend intensity as functions of time on books, daily tenure so that mass onboarded on day 1 and day 29 are not the same age, and monthly vintages so one intake can be read as a good or a poor book. The owner said that plan was sound and asked for this ADR, including how hazard is authored in config. Decisions below are proposed. Numbered chapters stay unchanged until the owner accepts the ADR and a handoff is ready.

## Context

Stage 5 splits each instrument link into `active_count` and `dormant_count`. Each tick, `daily_attrition` moves a constant share of active mass to dormant. The shipped world uses `0.01` and `0.02`. Survival is exponential: the hazard does not change with time on books.

Observed card cohorts do not follow that law. Retention falls steeply in the first months and then flattens. Surviving mass spends at a rising index. Programs and geographies differ in both the early drop and the tail. A constant daily rate cannot fit the cliff and the tail together.

The current stocks also cannot say which intake was a good book. The issuer holds one instrument claim per Pop. Spend, load, fees and dormant residue are not attributed to the month the mass onboarded.

Two grains were distinguished in the design discussion:

- **Time on books** drives hazard and intensity. Mass that onboarded on day 1 and day 29 of the same month is nearly a month apart in age. A monthly tenure stock smears that difference on the steep part of the curve.
- **Acquisition vintage** is the intake the player judges. The retention triangle is a row per intake month, followed across months on books.

Population stocks per onboard tick are counts. They are cheap. Balances and P&L at daily grain are not: they would multiply claim rows and ledger attribution by every tick, for a distinction the player does not manage.

`daily_attrition` stays the destination of quiet leaving: active mass becomes dormant, and `onboarded_count` does not fall. The rate law is what this ADR replaces.

## Decision

### Proposed decisions

1. **Pop lifecycle is its own ADR.** It replaces the constant `daily_attrition` rate with a tenure-dependent profile. It does not reopen offboarding, resurrection, or dormant sub-status (ADR-0005, open question 8).

2. **Tenure and vintage are different cuts.** Tenure is exact age in ticks and drives behavior. Vintage is the calendar month of the simulation date on which the mass onboarded, and is the cut for balance, holds, volume and fee attribution.

3. **The Pop owns the population stocks, on `ProductLinkState`.** One link holds one active stock per onboard tick, plus dormant mass of each vintage. The issuer, channel, rail and `MAL` hold no tenure stocks. No new Mesa agent is created.

4. **Each daily active stock carries `onboard_tick`, `age_ticks` and `active_count`.** Age rises by one each tick. Hazard and intensity are read from that age. Mass accepted by `Onboard` on tick `T` enters a new stock with `onboard_tick = T` and `age_ticks = 0`.

5. **Hazard moves active mass to dormant.** Once per tick, after `Withdraw`, each daily stock loses `active_count × h(age_ticks)` to the dormant stock of its vintage. `onboarded_count` does not change. Dormant mass does not load, spend or withdraw. Its vintage balance stays.

6. **Intensity scales spend and load of that stock.** `spend_intensity(age)` multiplies the stock's contribution to instrument spend. `load_intensity(age)` multiplies the stock's contribution to the load request. A mature intensity of `1` is the Pop's ordinary `daily_transact_amount` and load pattern. Withdraw stays on the link cadence unless a later decision adds a withdraw intensity.

7. **A lifecycle month is 30 ticks**, the same month already used by `loads_per_month` and `withdraws_per_month`. One tick remains one simulated day.

8. **Daily stocks roll into the vintage once the profile is flat.** After the last authored age point, remaining active mass of a vintage joins that vintage's mature active stock. Mature mass uses the mature hazard and intensity. The vintage remains identifiable for the life of the book. Daily stocks exist only while age still changes the rates.

9. **The issuer holds the instrument claim per Pop and vintage.** The claim row key gains `vintage_id` for the customer-funds claim only. Other claims stay keyed as ADR-0008 decision 54. The Pop's available balance at the instrument is the sum of its vintage rows. Holds are kept per vintage, so available balance of a vintage is that row minus that vintage's holds.

10. **Spend and load follow the vintage.** The Pop's instrument spend is allocated across vintages in proportion to each vintage's available balance. The issuer approves each vintage against that vintage's available balance. Active mass of a vintage loads, and the settled credit lands on that vintage's row. A dry vintage can decline while another vintage of the same Pop still spends.

11. **Vintage totals are the cohort P&L reading.** Per Pop, instrument and vintage, the snapshot carries active count, dormant count, balance, available balance, holds, spend amount, load amount, withdraw amount, and fee amount attributed to that vintage. The institutional ledger stays the book of record. The vintage totals are an attribution of that book, not a second ledger.

12. **The lifecycle profile is authored on the instrument link.** A Pop may carry a different profile on each instrument. Personality stays on the Pop: spending needs, income, and the link's load target and cadence. The profile is the tenure law of that relationship.

13. **Hazard is authored as a retention curve, not as a daily rate and not as a named distribution.** The author writes the share of a vintage still active at each lifecycle month, and the spend and load intensity at that month. The engine derives the daily hazard. Config shape is in the next section.

14. **`daily_attrition` is retired.** A link without a lifecycle profile has no attrition: active mass stays active. A link with a profile uses that profile only. There is no fallback from a profile to `daily_attrition`. Shipped configs and fixtures that today set `daily_attrition` are migrated to a profile, or the key is removed.

15. **Opening books may author vintages.** Each opening vintage names months on books, active count, dormant count and opening balance. Those counts sum to the link's opening `onboarded_count`. Opening active mass of a vintage is placed at the mid-tick of that age in months, so a lived-in book is not entirely age zero. A link that authors only `onboarded_count` opens that mass as one vintage of the start month, age zero, all active.

16. **Triggers stay outside the baseline.** Fees, declines, wallet-share loss and perceived cost may later multiply hazard or intensity. The authored curve is the baseline those loops act on. This ADR does not name the triggers.

17. **Numbered chapters stay unchanged until a handoff is ready.** Configs, fixtures and the engine stay on the current contracts until that handoff. The handoff waits for ADR-0008 handoff `92`, because the vintage claim key extends the claim row that `92` delivers.

### Hazard and intensity in config

The profile sits on `world.pops[].product_links[]` as `lifecycle_profile`.

The author writes the curve in the language of the cohort sheet: retention and intensity by lifecycle month. The engine does not ask for a Weibull shape, a daily hazard, or a formula.

```yaml
lifecycle_profile:
  points:
    - month: 0
      retention: 1.0
      spend_intensity: 0.45
      load_intensity: 0.60
    - month: 1
      retention: 0.62
      spend_intensity: 0.75
      load_intensity: 0.85
    - month: 2
      retention: 0.48
      spend_intensity: 0.90
      load_intensity: 0.95
    - month: 3
      retention: 0.41
      spend_intensity: 1.00
      load_intensity: 1.00
  mature:
    monthly_attrition: 0.02
    spend_intensity: 1.00
    load_intensity: 1.00
```

The numbers above are a shape example. They are not a calibration of any shipped program.

Meaning of the fields:

| Field | Meaning |
|---|---|
| `points[].month` | Lifecycle month. Month `k` starts at age `k × 30` ticks. Months are contiguous integers starting at `0`. |
| `points[].retention` | Share of the vintage's original onboarded mass that is still active at the start of that month, before that month's attrition. Month `0` is `1`. The series is non-increasing and each value is in `(0, 1]`. |
| `points[].spend_intensity` | Multiplier on spend for mass whose age falls in that month. Greater than `0`. |
| `points[].load_intensity` | Multiplier on the load request for mass whose age falls in that month. Greater than or equal to `0`. |
| `mature.monthly_attrition` | Share of mature active mass that becomes dormant over 30 ticks, after the last authored point. In `[0, 1]`. |
| `mature.spend_intensity`, `mature.load_intensity` | Intensities once the vintage has rolled into the mature stock. |

How the engine turns the curve into a daily hazard:

- Between the start of month `k` and the start of month `k+1`, monthly survival is `retention[k+1] / retention[k]`.
- Daily hazard on those 30 ticks is `1 − monthly_survival ** (1/30)`.
- After the last point, daily hazard is `1 − (1 − mature.monthly_attrition) ** (1/30)`.
- Intensity is constant inside the month and equal to that month's authored value. It does not interpolate across days.
- A retention that does not fall across a month gives hazard `0` for that month.
- A last point whose retention is already the residual book is followed by the mature rate. The author does not repeat the tail as further points.

Why this form:

- A retention triangle already reports `retention` by month. The author copies the curve.
- Daily hazard is a derived quantity. Authoring it directly makes the monthly cliff hard to see and easy to get wrong.
- A named distribution is compact and opaque. Two programs with the same Weibull label can still need different early cliffs. The point table shows the cliff.
- Band tables with a constant hazard per band are the same idea with fewer rows. The monthly point is the grain of the source charts, so the first contract uses months. An author who wants a flat stretch repeats the same retention ratio.

Omitted intensities default to `1`. A profile with retention points and no intensities is a pure attrition curve: spend and load stay at the Pop's ordinary rates, and only survival changes with age.

Validation, proposed:

- `lifecycle_profile` and `daily_attrition` together are a hard error. `daily_attrition` itself is retired (decision 14).
- `points` is non-empty, starts at month `0`, and uses contiguous months.
- `retention` at month `0` is `1`. Later values stay in `(0, 1]` and never rise.
- Intensities meet the ranges above.
- `mature.monthly_attrition` is in `[0, 1]`.
- Opening vintage counts are non-negative and sum to opening `onboarded_count`. Opening vintage balances sum to opening `opening_balance`.

`daily_attrition` of `0.01` is not re-expressed as a profile by the engine. An author who wants a constant hazard writes a retention series whose monthly ratio is constant, or a mature rate with a single month-0 point.

### Out of scope

- Issuer offboarding, resurrection of dormant mass, and dormant sub-status.
- Named triggers that raise or lower hazard.
- A spread of balances inside one vintage (ADR-0005, open question 7).
- Daily claim rows and daily vintage P&L.
- Fee pricing from MCC or 3DS.
- Money-storage delivery itself (ADR-0008, handoff `92`).

## Alternatives considered

- **Keep constant `daily_attrition`.** Rejected: it cannot fit the early cliff and the surviving tail together.
- **One active stock per lifecycle month.** Rejected for behavior: day 1 and day 29 of the same month would share one age.
- **One population stock per onboard tick, kept forever.** Rejected as the lasting grain: after the curve is flat, exact age no longer changes the rate, and the vintage is the unit the player judges.
- **Daily balances and daily P&L.** Rejected: beyond just-enough. Monthly vintages match the retention triangle and the cohort decision.
- **Author daily hazard or a Weibull curve.** Rejected as the config form: the source observation is monthly retention, and the point table is readable against that sheet.
- **Put tenure stocks on the issuer.** Rejected: population relationship state already lives on the Pop link. The issuer holds the money.

## Consequences

- A cohort can drop quickly in the first months and still leave a mature book, which constant `daily_attrition` cannot do.
- Day 1 and day 29 onboardings age on separate clocks while the curve is steep.
- The player can read one intake month's balance, residue, spend and fees against another's.
- A dry vintage declines on its own. The segment-balance limit remains inside the vintage month.
- Tradeoff: the customer-funds claim gains a vintage key, and load, spend, holds and approval become vintage-aware.
- Tradeoff: a lived-in world must author opening vintages, or every opening customer starts at age zero and the first months show the cliff.
- Tradeoff: trajectories of any world that today uses `daily_attrition` change when that key is retired.

## Structural exception

None proposed. Quiet leaving remains a Pop flow from active to dormant. Money still moves by the existing load, spend and settlement paths. The vintage key is a finer row of the same customer-funds claim.

## Open questions

| # | Question | Proposed answer |
|---|---|---|
| 1 | Is monthly cumulative retention the authored hazard form? | Yes (decision 13). |
| 2 | Should load intensity be in the first delivery, or only spend intensity? | Both, defaulting to `1`. |
| 3 | Is mid-month placement of opening vintages acceptable? | Yes (decision 15). |
| 4 | Does the first delivery include vintage fee attribution, or mass and balance first? | Include the vintage totals in decision 11. |
| 5 | Should a link with no profile keep today's `daily_attrition` until worlds are migrated? | No. Retire the key (decision 14). |

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of proposed decisions 1–17 and open questions 1–5 | Project owner | Open |
| 2 | Numbered-spec update and handoff | Architect | After acceptance, and after handoff `92` |
