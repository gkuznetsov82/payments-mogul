# ADR 0008: Money Storage

- **Status:** Accepted
- **Date:** 2026-12-27
- **Builds on:** ADR-0005 (Pop as settlement party; instrument balance as a context-scoped container; `MAL` as terminal sink)
- **Acceptance:** Opened by the owner on 2026-12-27 from `unstructured-notes/Money-storage-ideation-2026-12-26.md`. The owner asked for a separate ADR, and asked that the existing "money held elsewhere" layer be made universal rather than a Pop-only special case. The owner reviewed the proposed decisions the same day: decisions 5–11 and 13–17 accepted with the revisions recorded below; decision 12 withdrawn as a staged exception; open questions 1–7 answered as decisions 18–24. No handoff is ready. Numbered chapters stay unchanged until that handoff.

## Context

Money in the running world still sits in the agent that "has" it.

- A Pop's own funds are a built-in container, `pop_own_funds`. The Pop is holder and custodian. Income credits that container from outside the model. `Load` and `MAL` absorption pay from it. The world does not author a Pop profile.
- An issuer keeps settlement cash and fee cash in its own containers (`settlement_funds_container`, `own_funds_container`). A payment policy names one of those containers as the source. The issuer is treated as holding the cash in its own vault.
- Path sinks and the stand-in funding rail likewise hold settlement cash in their own containers.

One layer already does the opposite, and it is the right shape:

- An instrument balance is money the Pop has loaded into the provider. The issuer holds it, split per Pop, in a context-scoped container named by `balance_container_ref`. The Pop observes available balance and does not keep a second stock. `Spend` draws on that claim. The cash that backs it currently sits in the issuer's settlement container after the rail has paid.

That layer is hardcoded to Pops and to instruments. `{ctx.pop}` is the only depositor key. Pop own funds are a built-in exception. Issuers, rails and other institutions have no claim on money kept at a correspondent. A `Load` still leaves a Pop vault and arrives in an issuer vault, with the rail as a same-day settlement hop.

The ideation note asks for the missing physics, under just-enough modeling:

- Electronic money (deposit, trust, e-money, stored value) is kept at an underlying institution. The holder can instruct that institution and read the balance. The holder does not have the cash in hand.
- Intermediaries matter because they add friction, schedules, fees and credit risk. Unlimited correspondent nesting is not modeled unless a scenario needs that nesting visible.
- Pop own funds should sit as bank balances, at modeled banks or at one Proto-Bank that holds balances and can act as correspondent for funding rails. A `Load` is then directed at that bank, which transfers to the provider.
- Cash-in-hand is allowed. Pop own funds can start as cash. Cash can be deposited. Storing cash is free for now.
- Digital assets and equities are later.

ADR-0007 already parked this topic: money storage, container types, correspondents and Proto-Bank are taken on separately.

## Decision

### Owner direction (2026-12-27)

1. **Money storage is its own ADR.**
2. **The existing claim is the seed.** A Pop already knows it has money at the provider: loaded funds sit at the issuer; the Pop reads the balance and does not hold that cash.
3. **That layer is made universal.** Any agent may know it has money held elsewhere. The model is not a Pop-only or instrument-only special case.
4. **Pop own funds stop being a hardcoded Pop-only vault.** They become one use of the general storage model.

### Accepted decisions (owner review 2026-12-27)

5. **Two custody kinds in the first delivery: cash-in-hand and e-money claim.** Cash-in-hand is self-custodied. An e-money claim is a fiat balance kept at a named custodian. Digital assets and equities stay out of this ADR's first delivery.
6. **A claim is what the holder reads. The cash sits at the custodian.** The holder keeps no second cash copy of a claim. This is the instrument-balance rule, applied to every depositor.
7. **A custodian holds one deposit row per holder.** Context-scoped containers generalize from `{ctx.pop}` to one row per depositor of any party kind. The instrument balance remains one such row: holder the Pop, custodian the issuer.
8. **A payment from a claim is an instruction to the custodian.** The custodian moves the cash. The claim falls when that movement succeeds. Money between agents still moves by settlement demand and payment policy. The payment policy of a claim names the custodian, not a vault the payer does not hold.
9. **Cash-in-hand is a container the holder keeps.** It can be deposited to a custodian and withdrawn back. Storing cash is free in the first delivery. A Pop may start with cash, with a claim, or with both, as the world authors.
10. **Proto-Bank is a default vendor, not a built-in singleton.** The shipped world includes it by a naming convention the spec will name. The engine does not special-case its id. A world may replace it, rename it, or author further banks. It holds deposit rows as an ordinary custodian product, with the same gates, calendar and fees as any other vendor. It can act as correspondent for a funding rail. `MAL` stays the only built-in party of its kind: it is outside the pipeline. A bank is inside it.
11. **Nesting stops at one hop unless the world authors a further hop.** A fintech that keeps client money at a sponsor, which keeps it at a correspondent, is authored only when the scenario needs that depth visible.
12. **Withdrawn.** The earlier draft kept same-day custody for a first stage and deferred custodian hours, downtime and fees. That staged a special case. A custodian is a vendor. The gates, calendars and fee contracts that already apply to vendors apply to it. No custodian-only timing rule is added.
13. **Income still enters from outside the model**, into the Pop's designated own-funds stocks, whatever custody those stocks have.
14. **Share of wallet reads the same stocks as today, through the general model.** `B_i` stays the available instrument claim. `F` stays the Pop's unreserved own funds, read from cash-in-hand and from unreserved claims the Pop can pay from. `MAL` absorption still pays from those own funds.
15. **A `Load` still funds an instrument.** When the Pop's own funds are a bank claim, the Pop instructs the bank and the bank pays the rail. When the Pop pays from cash-in-hand, that cash is the source. The rail still settles with the issuer. The issuer still credits the Pop's instrument row only when the rail has paid.
16. **Issuer settlement cash and fee cash move to a correspondent in the first delivery.** The shipped world has to demonstrate the model on institutional money, not only on Pop funds. The issuer holds claims. The correspondent holds the cash. Payment policies pay from those claims.
17. **Numbered chapters stay unchanged until a handoff is ready.** Configs, fixtures and the engine stay on the current contracts until that handoff.

### Owner answers to the open questions (2026-12-27)

18. **The first shipped world splits Pop own funds 80/20: 80% as a claim at the default bank, 20% as cash-in-hand.** The opening amount uses that split. Daily income uses the same split unless a later calibration says otherwise.
19. **Issuer settlement cash and fee cash move to the correspondent** (decision 16). Leaving them as vault cash would leave nothing institutional to demonstrate.
20. **Proto-Bank is a default vendor with a naming convention** (decision 10). A singleton like `MAL` has no advantage here: `MAL` is special because it is outside the pipeline; a bank is not.
21. **The Pop instructs the bank, and the bank pays the rail.**
22. **A Pop may pay `MAL` and a `Load` from cash-in-hand and from a bank claim in the same tick.** `F` is the sum of unreserved cash and unreserved claims the Pop can pay from.
23. **A custodian uses the same agent gates, calendars and fees as any other vendor.** There is no separate stage for those. Insolvency of a custodian is the same open topic as insolvency of any institution; this ADR does not invent a bank-only failure mode.
24. **The instrument balance is a claim the Pop holds on the issuer.** The issuer is custodian of customer funds.

### Out of scope

- Non-payment consequences (ADR-0007).
- Actual funding rails in place of the stand-in sink (`unstructured-notes/Funding-Rails-2026-12-24.md`).
- Digital assets, self-custody of digital assets, and equities.
- Interest, overdraft, and a spread of balances within a Pop segment.
- Unlimited correspondent nesting, central-bank accounts, and nostro/vostro books.
- A bank-only insolvency or bail-in mechanic.

## Open questions

None.

## Consequences

- The engine gets one storage rule: cash the holder keeps, or a claim on a custodian. Pop own funds and instrument balances stop being two unrelated special cases.
- A world can bank the Pops, leave them on cash, or mix both, without a Pop-only container in the executor.
- The shipped world banks 80% of Pop own funds and moves issuer settlement and fee cash to the correspondent, so the claim is visible on both consumer and institutional money.
- Proto-Bank is an ordinary vendor in the shipped world. Replacing it with a modeled bank is a config change.
- A closed, non-operational or out-of-calendar custodian fails a payment the same way any other vendor fails a routed instruction.
- Tradeoff: the first delivery rewrites Pop own funds, issuer payment sources and conservation. Trajectories of the default world change.
- Tradeoff: every payment from a claim now depends on the custodian being able to act that tick.

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of proposed decisions 5–17 and open questions 1–7 | Project owner | Closed 2026-12-27: decisions accepted with decision 12 withdrawn; questions answered as 18–24 |
| 2 | Numbered-spec update and first-delivery handoff | Architect | Not started |
