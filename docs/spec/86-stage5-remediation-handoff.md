# Stage 5 Remediation Handoff

**Status:** Ready for implementation. Stage 5 was implemented on 2026-12-26 (`4dec444`). This handoff remediates the review of that delivery. Stage 5 is recorded as delivered only after this handoff is delivered.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0005 decisions 31 and 44–46, and by chapters `31`, `33`, `40` and `50`.

## Problem

The Stage 5 delivery follows share of wallet and the funding chain in the ordinary case. Three behaviors leave the contract.

- Same-day funding demands between the same Pop and the same rail are netted into one invoice. A load and a withdrawal can cancel, and the follow-up chain still runs on the gross amounts.
- A `Load` ends at the rail. The instrument is not on that path, so closing the instrument or taking the issuer offline does not reject the `Load`.
- The post-step settlement pass stops after 64 rounds. Decision 44 says the pass repeats until no demand that is due that day and payable remains. The number 64 is not in the spec.

Criterion 13 of handoff `81` asked for more than decision 31 guarantees. That criterion is corrected in `81`. No runtime change is required for it.

## Scope

- Add `netting` to settlement demands. A demand with `netting` false is paid for its own amount. The engine does not key this off demand ids. Shipped funding demands and `sd_mal_absorb` set `netting` false.
- Reject a `Load` when the issuer is not operational, the instrument is not accepting transact, or the instrument has no balance container.
- Remove the fixed 64-round cap. Stop the pass when a round pays nothing. If a demand already paid in this pass is paid again, stop and emit an operator message.
- Tests for the three behaviors.
- Release notes for the remediation.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` (decisions 31 and 44–46)
- `33-transaction-pipeline.md` §Stage 5 — share of wallet, Settlement of funding and of `MAL`
- `31-agents.md` §Stage 5 contracts — share of wallet
- `40-yaml-config.md` §Refund/purchase netting direction rule
- `81-share-of-wallet-stage5-handoff.md` criterion 13

## Must not change

- The share-of-wallet formula `B_i / W` and `F / W`.
- The funding chain: Pop pays the rail, then the rail pays the issuer; issuer pays the rail, then the rail pays the Pop.
- Decision 44: both legs of a `same_day` chain settle in the same tick, after `Spend`.
- Purchase and refund settlement-demand netting, which stays on by the default `netting` true.
- The shared fixture shape that keeps Stage 1 and Stage 2 quantities exact.

## Acceptance criteria

1. A Pop that loads and withdraws through the same rail in the same tick produces separate invoices for `sd_load_pop_to_rail` and `sd_withdraw_rail_to_pop`. Neither invoice is the net of the two. Both demands have `netting` false. A demand with `netting` true still nets with other `netting` true demands in its grouping tuple.
2. When those two amounts are equal, both demands are still paid in full. Own funds fall by the load and rise by the withdrawal. The instrument balance rises by the load and falls by the withdrawal, each when its own chain is paid.
3. `CloseTransacting` on the instrument rejects a `Load` to that instrument. No `sd_load_pop_to_rail` accrues. Own funds do not fall.
4. An issuer that is not `operational` rejects a `Load` to its instrument. Own funds do not fall.
5. A `Load` to an instrument with no balance container is rejected with `NO_BALANCE_CONTAINER`.
6. The rail's own closed gate still rejects a `Load`.
7. A `same_day` load still settles both legs in the post-step pass of the tick that accepted it, and the balance is spendable from the next tick.
8. The settlement pass has no fixed round cap. A normal load or withdrawal chain finishes without an operator message about exhausted rounds.
9. The full test suite passes. Tests cover criteria 1–8. `E_NETTING_INVALID` is returned, exactly as written, by a config whose `netting` is not a boolean.
10. Release notes record the remediation. The Agency Boundary Audit of ADR-0003 still passes.

## Out of scope

- Letting a load's cash leave the Pop and withholding the balance credit when the instrument cannot take it. That waits for the money-storage design.
- Changing the shared fixture back to a loading world.
- Netting of purchase and refund demands.
- Recording Stage 5 as delivered. That follows this handoff.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Remediate ADR-0005 Stage 5 against `docs/spec/86-stage5-remediation-handoff.md`. Read `CLAUDE.md` and the chapters listed under Read first before changing code.

Add `netting` to settlement demands. When it is false, invoice and pay that demand for its own amount. Do not hard-code funding-rail demand ids as the netting rule. Set `netting` false on the shipped funding demands and on `sd_mal_absorb`. Leave purchase and refund demands on the default `netting` true.

Reject a `Load` when the issuer is not operational, the instrument is not accepting transact, or the instrument has no balance container. Own funds stay where they are. The rail's own gates still apply.

Remove the 64-round settlement cap. Repeat the post-step pass until a round pays nothing. If a demand already paid in this pass is paid again, stop and emit an operator message.

Do not change the share-of-wallet formula. Criterion 13 of handoff `81` is already corrected. Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
