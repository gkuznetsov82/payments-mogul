# ADR 0008: Money Storage

- **Status:** Proposed
- **Date:** 2026-12-27
- **Builds on:** ADR-0005 (Pop as settlement party; instrument balance as a context-scoped container; `MAL` as terminal sink)
- **Acceptance:** Opened by the owner on 2026-12-27 from `unstructured-notes/Money-storage-ideation-2026-12-26.md`. The owner asked for a separate ADR, and asked that the existing "money held elsewhere" layer be made universal rather than a Pop-only special case. Decisions below are proposed for owner review. Numbered chapters stay unchanged until a handoff is ready.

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
- Pop own funds should sit as bank balances, at modeled banks or at one Proto-Bank that holds balances MAL-style and can act as correspondent for funding rails. A `Load` is then directed at that bank, which transfers to the provider.
- Cash-in-hand is allowed. Pop own funds can start as cash. Cash can be deposited. Storing cash is free for now.
- Digital assets and equities are later.

ADR-0007 already parked this topic: money storage, container types, correspondents and Proto-Bank are taken on separately.

## Decision

### Owner direction (2026-12-27)

1. **Money storage is its own ADR.**
2. **The existing claim is the seed.** A Pop already knows it has money at the provider: loaded funds sit at the issuer; the Pop reads the balance and does not hold that cash.
3. **That layer is made universal.** Any agent may know it has money held elsewhere. The model is not a Pop-only or instrument-only special case.
4. **Pop own funds stop being a hardcoded Pop-only vault.** They become one use of the general storage model.

### Proposed decisions (architect, for owner review)

5. **Two custody kinds in the first stage: cash-in-hand and e-money claim.** Cash-in-hand is self-custodied. An e-money claim is a fiat balance kept at a named custodian. Digital assets and equities stay out of this ADR's first delivery.
6. **A claim is what the holder reads. The cash sits at the custodian.** The holder keeps no second cash copy of a claim. This is the instrument-balance rule, applied to every depositor.
7. **A custodian holds one deposit row per holder.** Context-scoped containers generalize from `{ctx.pop}` to one row per depositor of any party kind. The instrument balance remains one such row: holder the Pop, custodian the issuer.
8. **A payment from a claim is an instruction to the custodian.** The custodian moves the cash. The claim falls when that movement succeeds. Money between agents still moves by settlement demand and payment policy. The payment policy of a claim names the custodian, not a vault the payer does not hold.
9. **Cash-in-hand is a container the holder keeps.** It can be deposited to a custodian and withdrawn back. Storing cash is free in the first stage. A Pop may start with cash, with a claim, or with both, as the world authors.
10. **Proto-Bank is the built-in stand-in custodian** when the world does not resolve banks. It holds deposit rows MAL-style: one built-in party, no spend route, authored optionally like `world.mal`. A world may bind a resolved bank instead. Proto-Bank can act as correspondent for a funding rail.
11. **Nesting stops at one hop unless the world authors a further hop.** A fintech that keeps client money at a sponsor, which keeps it at a correspondent, is authored only when the scenario needs that depth visible.
12. **The first stage keeps same-day custody.** Custodian hours, downtime, deposit fees and custodian failure are why the intermediary exists. They land in a later stage of this ADR, after the claim/custody split is in the engine.
13. **Income still enters from outside the model**, into the Pop's designated own-funds stock, whatever custody that stock has.
14. **Share of wallet reads the same stocks as today, through the general model.** `B_i` stays the available instrument claim. `F` stays the Pop's unreserved own funds, read from cash-in-hand and from unreserved claims the Pop can pay from. `MAL` absorption still pays from those own funds.
15. **A `Load` still funds an instrument.** The first settlement of a `Load` is paid from the Pop's own-funds stock at its custodian when that stock is a claim, or from cash-in-hand when the world leaves the Pop unbanked. The rail still settles with the issuer. The issuer still credits the Pop's instrument row only when the rail has paid.
16. **Issuer settlement cash and fee cash are claims or cash as the world authors.** The first shipped world may keep them as cash-in-hand so the claim/custody split can land on Pop funds and instrument balances first. Moving issuer cash to a correspondent is the next use of the same rule, not a second mechanism.
17. **Numbered chapters stay unchanged until a handoff is ready.** Configs, fixtures and the engine stay on the current contracts until that handoff.

### Out of scope

- Non-payment consequences (ADR-0007).
- Actual funding rails in place of the stand-in sink (`unstructured-notes/Funding-Rails-2026-12-24.md`).
- Digital assets, self-custody of digital assets, and equities.
- Interest, overdraft, and a spread of balances within a Pop segment.
- Unlimited correspondent nesting, central-bank accounts, and nostro/vostro books.

## Open questions

| # | Question | Current assumption |
|---|---|---|
| 1 | In the first shipped world, do Pop own funds start as cash-in-hand, as a Proto-Bank deposit, or as both? | Cash-in-hand at world start, matching the ideation note. A later calibration may move them to Proto-Bank. |
| 2 | Does the first stage move issuer settlement and fee cash to a correspondent, or leave those containers as cash-in-hand? | Leave them as cash-in-hand (decision 16). |
| 3 | Is Proto-Bank a built-in singleton like `MAL`, or an authored vendor the world must declare? | Built-in singleton, optional `world.proto_bank`, present with defaults when omitted. |
| 4 | When own funds are a bank claim, does the Pop still emit `Load` toward the funding rail, or toward its bank? | The Pop instructs its bank. The bank pays the rail. The rail pays the issuer. Same-day in the first stage. |
| 5 | Can a Pop pay `MAL` and a `Load` from cash-in-hand and from a bank claim in the same tick? | Yes. `F` is the sum of unreserved cash and unreserved claims the Pop can pay from. |
| 6 | Does a custodian need its own `operational` / hours gates in the first stage? | No. Same-day custody (decision 12). |
| 7 | Is the instrument balance a claim the Pop holds on the issuer, with the issuer as custodian of customer funds? | Yes. That is the seed in decision 2, kept as the same rule. |

## Consequences

- The engine gets one storage rule: cash the holder keeps, or a claim on a custodian. Pop own funds and instrument balances stop being two unrelated special cases.
- A world can bank the Pops, leave them on cash, or mix both, without a Pop-only container in the executor.
- Issuers and other institutions can later keep settlement cash at a correspondent by the same rule.
- Intermediary friction, hours and failure have a place to attach, once the first stage has landed.
- Tradeoff: the first stage rewrites Pop own funds, payment sources and conservation. Trajectories of the default world change if own funds leave the built-in vault.
- Tradeoff: Proto-Bank is another built-in party beside `MAL`. It must stay off spend routes, like `MAL`.

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of proposed decisions 5–17 and open questions 1–7 | Project owner | Open |
| 2 | Numbered-spec update and first-stage handoff, after that review | Architect | Not started |
