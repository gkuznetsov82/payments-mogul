# Payment Rails

**Status:** Draft

## Purpose

Domain model of the 4-party (and extended) payment network as implemented in the sim: who moves value, when, and how that ties to **daily** aggregate simulation.

**Cross-references:** pipeline and tick aggregation **`33-transaction-pipeline.md`**; fees **`21-fee-economics.md`**; corporate graph **`31-agents.md`**.

---

## Time grain

- **Fund transfers and settlement** semantics apply to activity **within a simulated day** (one **tick**). The pipeline resolves how intra-day stages roll up to **postings** for that day (**`33-transaction-pipeline.md`**).

---

## Consumer card rail (target model, ADR-0005)

**Binding:** domain description (**ADR-0005**, Accepted 2026-12-23). Runtime obligations are in **`31-agents.md`** and **`33-transaction-pipeline.md`**.

### Parties

| Party | Role | Modeled as |
|---|---|---|
| Consumer | Holds an instrument; decides to spend, return, load, withdraw | Pop |
| Merchant / ATM / QR merchant | **Channel**: where spending happens; decides the message pattern | Rest-of-World sink, Pop-facing |
| Acquirer | Takes the channel's transactions into a scheme | Rest-of-World sink |
| Scheme | Switches between acquirers and issuers; runs settlement; bills both sides | Sink (today) |
| Processor | Operates the issuer's connection to the scheme; sits in the transaction path | Sink (today) |
| Issuer | Owns the instrument and the customer funds; approves or declines | Resolved institution |
| Funding rail | Carries money into and out of the instrument (bank transfer, card top-up, cash agent) | Rest-of-World sink (Stage 3) |
| `MAL` (Market At Large) | Everything on the transacting side that is not simulated; competes with resolved providers for pops and their funds | Terminal sink (Stage 4) |

Two kinds of sink:

- **Path sinks** (merchant, acquirer, scheme, processor, funding rail) are unresolved parties on a route. They plug into resolved agents, and any of them can later be promoted to a resolved institution without changing how the others are wired (**`01-principles.md`**, Rest-of-World).
- **The terminal sink** (`MAL`, **`11-scenarios.md`**) plugs into nothing. It absorbs the spend of pops onboarded to it, with no route behind it.

### What the consumer knows

A consumer deals with two kinds of counterparty and nothing else:

- **The issuer**, about the instrument itself: open it (`Onboard`), put money in (`Load`), take money out (`Withdraw`).
  - Consumers rarely close an instrument. They leave quietly: they move their spend elsewhere and withdraw their funds.
  - Closing (`Offboard`) is the issuer's decision, taken when it sheds customers. It is not modeled yet.
- **A channel**, to spend (`Spend`) or to return a purchase (`Return`), paying with an instrument the channel accepts.

The consumer knows nothing of authorization, capture, clearing or settlement. Those exist only between channel, acquirer, scheme, processor and issuer.

### Information flow

```text
Pop ──Spend / Return──▶ Channel ──▶ Acquirer ──▶ Scheme ──▶ Processor ──▶ Issuer

Pop ──Onboard─────────────▶ Issuer ──card lifecycle──▶ Processor
Pop ──Load / Withdraw─────▶ Issuer ──funding leg─────▶ Funding rail
```

- The acquirer reaches the scheme the instrument belongs to.
- The scheme reaches the processor the issuer has appointed; the processor reaches the issuer.
- A decline or outage anywhere on the spend route fails the spend at the channel.
- The processor sees transactions from the scheme and card lifecycle from the issuer.

### Money flow

The consumer's money sits in two separate stocks (**`32-variables-stocks-flows.md`**):

```text
Pop own funds ──Load──▶ Instrument balance (customer funds at the issuer)
Pop own funds ◀─Withdraw── Instrument balance
```

- **Pop own funds** is macroeconomic: it follows what people earn. No instrument spends from it. From ADR-0008 it is cash-in-hand plus a bank claim.
- **Instrument balance** is what a spend through that instrument can draw on. The pop sees it as its available balance, but it is held by the issuer.

From the instrument balance, money moves against the information flow:

```text
Customer funds (issuer) ──▶ Issuer settlement ──▶ Scheme ──▶ Acquirer ──▶ Merchant
```

- The scheme claims settlement from the issuer (settlement demand) and, for refunds, owes it back. Opposite directions net.
- Scheme and processor bill the issuer for their services.
- Interchange (acquirer to issuer through the scheme) and merchant discount (merchant to acquirer) are fee contracts and belong to **`21-fee-economics.md`**. They are not yet specified.
- Settlement between Rest-of-World sinks (scheme to acquirer, acquirer to merchant) is not modeled until one of those parties is promoted to a resolved institution.

### Message pattern by channel

The channel decides how a spend becomes network messages.

| Channel | Typical pattern | Modeled from |
|---|---|---|
| Card-accepting merchant | Dual message: authorization, then clearing | Stage 2 |
| ATM | Single message: authorization is the financial message | Stage 2 |
| QR merchant | Depends on the QR scheme; often single message or account-to-account | Later |

In Stage 1 every channel uses one clearing message, synchronous and same-day.

From Stage 2 the pattern is a property of the channel product (`message_pattern`, **`31-agents.md`**):

- **Dual message.** The authorization is answered the same day and reserves the money at the issuer. The clearing follows after the channel's capture delay and moves the money. Some authorizations are never cleared (`capture_rate`).
- **Single message.** One financial message both approves and moves the money.
- A refund follows the channel's pattern. At a dual-message channel it is authorized and then cleared, like a purchase. Its authorization can be declined, for example when the card is closed.
- Capture is the channel's decision, not the consumer's.

Not modeled: authorization expiry, reversals, partial and multiple captures, offline approval.

### Funding rail (Stage 3)

Money enters and leaves an instrument over a practical rail: bank transfer, card top-up, cash agent.

- The rail is a Rest-of-World path sink. From Stage 5 the Pop settles a `Load` with the rail, and the rail settles with the issuer. A `Withdraw` is addressed to the issuer, who settles with the rail, and the rail settles with the Pop.
- From ADR-0008, a banked Pop instructs its custodian. The custodian forwards `Load-Funding` to the rail and pays the rail. `load_payer` is the demand debtor.
- If the rail is closed, the load or withdrawal fails and the money stays where it was.
- The rail may charge the issuer per load or per withdrawal.
- Settlement follows the rail's dates. The stand-in rail uses `same_day`. If the cash has not arrived when `Spend` runs, the instrument balance is unchanged.
- One sink stands in for all rails for now. Actual rails are planned for later releases (ideation: `unstructured-notes/Funding-Rails-2026-12-24.md`, non-authoritative).
- Not modeled: ATM cash-out as a withdrawal route (**ADR-0005**, open question 3), reloads at merchants, value-dated funding.

### Terminal sink: `MAL` (Stages 4 and 5)

- `MAL` (Market At Large) is not a rail. Nothing is routed to it or from it.
- Spend that goes to `MAL` leaves the pop's own funds by a settlement demand and leaves the simulated world in `MAL`'s sink container.
- Stage 4: a unit of pop is on `MAL` or on one resolved instrument. Stage 5: pops hold several providers. Spending needs decide what is paid for; loaded funds decide which instrument pays; `MAL` wins the unloaded share and every need no channel serves.

### Staging

Stages 1–4 are runtime-binding. Stage 5 is specified and becomes binding when handoff **`81`** is delivered.

| Stage | Rail content |
|---|---|
| 1 | Spend and return over channel → acquirer → scheme → processor → issuer, one clearing message |
| 2 | Authorization and clearing as separate messages, chosen by the channel |
| 3 | Load and withdraw; pop own funds and instrument balances that limit spending; funding rail |
| 4 | `MAL` (Market At Large) as the terminal sink; a unit of pop is on `MAL` or on a resolved instrument |
| 5 | Pops onboard with many providers; spending needs set the mix; loaded funds set the instrument; `MAL` takes the unloaded share and unmatched needs; loads and withdrawals settle through the funding rail |

---

## Contents (to complete)

- Non-card rails (account-to-account, QR schemes, cash)
- Settlement and timing assumptions beyond Stage 1
- Chargebacks, reserves, fraud: in/out of scope for v1
- **Commercial vs control relationship** — Rails describe **who settles with whom** (e.g. **BIN sponsor**, processing agreements). That is **not** the same as **corporate control** (same economic group). Sponsor fees may be **intercompany** or **third-party** depending on the **institution graph**; see **`31-agents.md`** (consolidation and BIN sponsor example) and **`21-fee-economics.md`** for how fees post and net in group reporting.
