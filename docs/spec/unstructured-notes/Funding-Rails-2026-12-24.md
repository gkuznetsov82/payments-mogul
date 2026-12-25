# Funding rails — ideation (2026-12-24)

**Status:** Ideation only. Non-authoritative. Nothing here is an implementation-driving requirement until promoted into numbered specs (see `00-overview.md`, "Ideation notes").

**Origin:** Owner review of ADR-0005 decision 28, 2026-12-24: the single funding-rail sink is "ok for now; actual rails to be added in future releases".

---

## 1. Where things stand

Stage 3 of ADR-0005 models funding with one Rest-of-World path sink:

- The issuer hands it one synchronous leg of every `Load` and every `Withdraw`.
- Its gates can stop a load or a withdrawal, and it can bill the issuer.
- The money moves the same day, directly between the Pop's own funds and the instrument balance. It never rests on the rail.

This is enough to make loading a thing that can fail and cost money. It says nothing about which rail was used, how long it takes, who bears the cost, or what can go wrong afterwards.

## 2. The idea

Replace the single sink with actual rails, each with its own route, timing, cost and failure behavior. A Pop would choose among the rails an instrument offers, the same way it chooses among channels to spend at.

## 3. Candidate rails

Listed as a starting inventory, not a commitment. Characteristics are general industry shape, to be checked per market when a rail is specified.

| Rail | Direction | Typical shape | What makes it interesting to model |
|---|---|---|---|
| Bank credit transfer (push) | Load, Withdraw | Customer instructs their bank; funds arrive same day to a few days later depending on the scheme | Value dating; cheap; few returns |
| Instant credit transfer | Load, Withdraw | Arrives in seconds, irrevocable | Liquidity and prefunding at the issuer's bank |
| Direct debit (pull) | Load | Issuer pulls from the customer's bank account | Late returns for insufficient funds; the issuer has already credited the balance |
| Card top-up | Load | The instrument is loaded from another card, through an acquirer and a scheme | Reuses the spend route with the issuer as the merchant; acquiring cost; chargebacks |
| Cash agent / retail reload | Load, Withdraw | Cash handed to an agent network | Agent commission; settlement lag from the network; relevance for unbanked pops |
| Salary or benefit deposit | Load | Employer or agency pays straight onto the instrument | Load that bypasses the Pop's own funds; stickiness of the instrument |
| ATM cash-out | Withdraw | Cash from an ATM with the instrument | Overlaps with `Spend` at an ATM channel (ADR-0005 open question 3) |
| Transfer between instruments | Both | Person-to-person or own-account transfer between two resolved issuers | One issuer's `Withdraw` is another's `Load` |

## 4. Modeling questions to settle on promotion

- **Pop choice.** Does a Pop hold `funding_links[]` with a share per rail, like `channel_links[]`? Is rail choice per instrument or per Pop?
- **Availability.** An instrument declares which rails it supports. Does a rail declare which instrument classes or issuers it serves?
- **Value dating.** A load that lands after the day it was made needs a stock for money in transit. It belongs to neither the Pop's own funds nor the instrument balance while it travels.
- **Credit before settlement.** Pull rails and card top-ups let the issuer credit the balance before it has the money. That is credit risk for the issuer and needs a receivable from the rail.
- **Returns and chargebacks.** A returned direct debit or a charged-back top-up claws the load back, possibly after the balance was spent. This is the first place a customer balance could need to go negative.
- **Cost bearer.** Rail fees may fall on the issuer, on the customer, or both. Customer-borne fees reduce the amount that lands.
- **Settlement of the rail.** Today rails are sinks and their own settlement is not modeled. A rail promoted to a resolved institution would need positions and prefunding.
- **Card top-up as a route.** Top-up could reuse channel-directed routing unchanged, with the issuer acting as a merchant channel toward an acquirer. That would make acquiring cost and interchange on loads fall out of the existing machinery, once those exist.
- **Income that bypasses own funds.** Salary deposit is a flow from outside the model straight into an instrument balance. It breaks the rule that only `Load` funds a balance and must be reconciled with the two-stocks model (`32-variables-stocks-flows.md`).
- **Limits.** Per-rail limits on amount and frequency, and regulatory limits on prepaid balances, interact with the load target.

## 5. Dependencies

- ADR-0005 Stage 3 delivered (own funds, instrument balances, `Load`, `Withdraw`).
- Interchange and merchant discount in `21-fee-economics.md`, if card top-up is to carry realistic cost.
- A decision on ADR-0005 open question 3 (ATM cash-out against `Withdraw`).
- Value-dated transfers across products, which the Stage 3 transfer rules do not provide.

## 6. What this note is not

- Not a requirement, a schema, or an acceptance criterion.
- Not a claim about any specific scheme's rules, timings or prices.
