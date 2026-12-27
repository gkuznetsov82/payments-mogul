# Funding Rail Settlement Review — Handoff to the Architect

**Status:** Closed 2026-12-26. The owner ruled that the Pop settles with the funding rail and the rail settles with the issuer. The contract is ADR-0005 decisions 37–43 and handoff `81`. This note remains non-binding. Raised by the project owner with the implementation agent on 2026-12-26, after ADR-0005 Stage 4 was delivered.
**Direction:** Implementation → architecture. This note records an observation about the shipped design and asks for a decision. It changes no contract. The implementation agent will not change runtime, config or tests on this matter until a numbered spec or ADR says what the new contract is.
**Binding level:** Non-binding review note. Behaviour stays governed by ADR-0005 and chapters `31`, `32`, `33`, `40` and `50` as they stand today.

## Question raised

The owner asked why `funding_rail_pipeline` in `configs/prototype_v3_runtime_example.yaml` authors no settlement demands, and whether that means no money moves between agents on a `Load`. The follow-up question is the one that matters:

> Is anything stopping us from configuring the load properly as a same-day settlement demand between Vendor Alpha and the funding rail? Asset transfers are not meant for cross-agent movement and we should consider disallowing it. Inter-agent fund exchanges are based on the settlement mechanics; asset transfers are for ledgers within a single agent. Isn't this what we designed this for?

## What the shipped design does on a `Load`

Three movements happen around a load. None of them is a settlement demand.

| Movement | Mechanism | Where authored |
|---|---|---|
| Principal: Pop own funds → the Pop's row of the issuer's customer-funds container, same tick | asset-transfer rule, trigger `Load`, source `ctx.pop.own_funds` | issuer profile `prepaid_card_pipeline` (spec `33` §Money movements at the issuer) |
| Rail fee accrual: 0.10 USD per load billed to the issuer | fee `fee_funding_rail_load` on the `Load-Funding` leg, invoiced next month | rail profile `funding_rail_pipeline` |
| Rail fee payment: issuer own funds → rail | autopay from the issuer's `fee` payment policy | issuer profile |

The rail itself has `asset_transfer_rules: []` and no settlement demands. It is a path sink on a synchronous leg (ADR-0005 decision 28): the principal does not rest there.

## Findings

1. **Asset transfers are already intra-agent by construction.** `asset_transfer_rules[].source_container_ref` and `destination_container_ref` must name a `container_ref` of the same profile (spec `40` §asset_transfer_rules). A product cannot address another agent's container. There is nothing to disallow at the schema level.

2. **The single exception is `ctx.pop.own_funds`** (ADR-0005 decision 23, owner-confirmed; spec `33` §Instrument balance; spec `40`, spec `50` `E_POP_FUNDS_REF_INVALID`). It exists because the Pop is not a pipeline participant: it has no profile, no containers, no ledgers and no payment policy, so it can be neither creditor nor debtor of a settlement demand. Roles resolve to agents only; `ctx.pop` is not a valid role (`E_PIPELINE_CONTEXT_REF_INVALID`). The owner's question is therefore really whether decision 23 was the right call.

3. **A same-day settlement demand can be authored today, but it would not carry the load.** Four things stop it:
   - **The Pop leg stays an asset transfer.** The money must leave the Pop somehow. The rail would need its own `ctx.pop.own_funds` rule into its settlement container before it could pay the issuer. The exception moves from the issuer to the rail; it does not go away.
   - **The payment lands in the wrong container.** A settlement payment credits the creditor's destination container, resolved from the creditor's payment policy for the category (`PipelineExecutor._resolve_creditor_destination`). For Vendor Alpha that is the issuer's settlement container, the issuer's own money. Nothing would credit the Pop's row of the customer-funds container, which is what the `Spend` approval rule reads (spec `33` §Available balance and the approval rule). No trigger exists to fan a payment resolution into a context-scoped container, and `E_CONTEXT_CONTAINER_MISUSE` forbids such a container as a settlement endpoint.
   - **Timing changes a Stage 3 contract.** Autopay runs in the executor's per-tick lifecycle pass after the Mesa step, so the issuer would be credited after every Pop's `Spend` pass. Stage 3 says a load is spendable in the same `Transact()`. In the default world the first tick's spends would all fail with `INSUFFICIENT_BALANCE`. That may well be the realistic behaviour of a bank transfer, but it is a spec change.
   - **Decision 28 says the opposite.** The owner accepted the rail as a path sink "for now", with actual rails deferred (ideation in `unstructured-notes/Funding-Rails-2026-12-24.md`, non-authoritative).

4. **The owner's model is the more faithful one.** The rail is the Pop's bank. A load is a bank transfer the rail owes the issuer, settled through settlement mechanics. The issuer books customer funds as a liability funded by the settled cash. The shipped design shortcuts this with a Pop-to-issuer transfer that bypasses the rail and treats the per-Pop balance as a container rather than as a liability.

## What a change would touch

A faithful version is a spec change, not a config change. The implementation agent's estimate of the blast radius:

- **ADR-0005** decisions 23 (own funds as transfer endpoint) and 28 (rail as path sink). Possibly a new ADR if the Pop gets a place in the pipeline.
- **Spec `33`** §Money movements at the issuer, §Instrument balance, §Available balance and the approval rule; the Stage 3 statement that a load is spendable in the same tick.
- **Spec `40`** and **spec `50`**: the `ctx.pop.own_funds` reference and its codes (`E_POP_FUNDS_REF_INVALID`, `E_OPENING_BALANCE_WITHOUT_CONTAINER`, `W_BALANCE_NOT_FUNDED`, `W_POP_NEVER_LOADS`); whether a context-scoped container may be a settlement destination.
- **Spec `32`**: the stock-and-flow picture of own funds, rail float and customer funds; the Stage 4 conservation identity Δ(own funds + containers) = income − absorbed.
- **Stage 4 (`MAL`)**: absorption draws straight from own funds with no pipeline event (decision 29). If own funds live in a container at the rail, absorption becomes a withdrawal from a pipeline container, which contradicts "`MAL` is outside the pipeline".
- **Stage 5 (`81`)**: the share-of-wallet formula reads own funds `F` and instrument balances `B_i` as two Pop-level stocks.
- **Tests**: `tests/test_funding_and_balances.py` (handoff `79` criteria on same-tick availability, own-funds identities, conservation) and `tests/test_market_at_large.py` (conservation, isolation).
- **Configs**: `prototype_v3_runtime_example.yaml`, `tests/fixtures/v3_pipeline_full.yaml`.

Candidate shapes the architect may want to weigh (not recommendations, just the ones that came up):

- **A. Keep decision 23**, record explicitly that `ctx.pop.own_funds` is the one sanctioned cross-party asset transfer and why, and leave the rail as a sink until actual rails are specified.
- **B. Move the exception to the rail.** The Pop's own funds become a container at the funding rail (the Pop's bank). `Load` is a same-day settlement demand from the issuer on the rail; `Withdraw` the reverse. The instrument balance is derived from the issuer's customer-funds liability per Pop instead of being a container row. Resolves finding 3 fully, needs a new way for a settlement payment to reach a per-Pop liability and a decision on same-tick vs next-tick availability.
- **C. Make the Pop a pipeline participant** with its own minimal profile (one container, one payment policy), so it can be a settlement counterparty and the `ctx.pop.own_funds` reference disappears. Largest change; also the only one where "asset transfers are intra-agent, inter-agent exchange is settlement" holds with no exception at all.

## Standing request to the architect: design purity

The owner asks that the architect act as the paladin of design purity. Concretely: when a stage introduces an exception to a structural rule (here: "asset transfers are intra-agent; inter-agent money moves through settlement mechanics"), the ADR must call the exception out as an exception, state what integrity it compromises and what would remove it, and the owner must accept it knowingly. Decision 23 was accepted but the trade-off against the settlement design was not named. The owner would like that named now, and for future stages, before implementation.

## What the implementation agent needs to proceed

- A decision on A, B, C or another shape, recorded in `72-adr/` (an amendment to ADR-0005 or a new ADR).
- If B or C: revised chapters `32`, `33`, `40`, `50` and a numbered handoff with acceptance criteria, including which Stage 3 and Stage 4 tests are retired.
- A ruling on the order of this work relative to ADR-0005 Stage 5 (`81`) and ADR-0006 Stages 1–3 (`82`–`84`), since Stage 5's formula depends on where own funds live.
