# Implementation Roadmap

**Status:** Draft

## Purpose

Phased delivery for Claude Code / teams: vertical slices and explicit "done" criteria.

## Contents (to complete)

- Phase 0: repo, CI, stub engine + API + UI shell; **tick = one simulated day**; **normal** vs **debug** retention (**`30-architecture.md`**, **`33-transaction-pipeline.md`**); **pause** at tick boundary; **Resume** vs **Next Day** (single-step); **intake-window command processing semantics**; **1×/2×/3×** pacing for **continuous** play vs configurable base interval; **queryable** store for debug rolling window (**`40-yaml-config.md`** cap)
- Phase 1: vertical slice (one scenario, one loop end-to-end)
- Phase 2: full agent set + regulation + charts
- Phase 3: polish, performance, content pass
- Exit criteria per phase

---

## Phase 1 vertical slice gate (prototype timing model)

Phase 1 is complete when all items below are true for `prototype_vendor_pop_v1`:

- Engine runs explicit tick phases in order:
  - intake window open
  - intake window closed
  - user inputs processed
  - simulation run
  - tick committed
- Simulation loop calls `Onboard()` and `Transact()` on all agent classes in fixed deterministic order each tick.
- A control command submitted before intake close for tick `T` (for example `CloseOnboarding`) changes outcomes in tick `T`.
- A control command submitted after intake close for tick `T` applies in tick `T+1`.
- Realtime emits `tick_user_inputs_processed` before `tick_committed` for each tick.
- Text UI can display lifecycle phases, command acknowledgements, and resulting action outcomes without charts.
- Text UI provides a discoverable **Exit** control so the operator can leave the TUI without closing the terminal window (**`12-ui-ux-spec.md`**, **`60-screen-specs.md`**).
- Determinism holds for same seed and same ordered command stream.

Future authority tightening (Person/PiC command scoping) is planned but not required to pass this phase gate.

---

## Consumer payment flow track (ADR-0005)

This track reshapes the consumer flow of `prototype_vendor_pop_v1` in five stages. Stages are delivered strictly in order. Each replaces earlier behavior in place; none is gated (**`CLAUDE.md`**, "No backward compatibility").

| Stage | Delivers | Handoff | Starts when |
|---|---|---|---|
| 1 | Pop spends at a channel; spend reaches the issuer through acquirer, scheme and processor | `77-channel-routing-stage1-handoff.md` | Delivered 2026-12-25 |
| 2 | Authorization and clearing as channel message patterns; holds at the issuer | `78-message-patterns-stage2-handoff.md` | Delivered 2026-12-25 |
| 3 | Pop own funds and income; instrument balances that limit spend; `Load`, `Withdraw`; onboarding in the pipeline | `79-funding-and-balances-stage3-handoff.md` | Delivered 2026-12-25 |
| 4 | `MAL` (Market At Large) with exclusive onboarding | `80-market-at-large-stage4-handoff.md` | Delivered 2026-12-26 |
| 5 | Multi-provider onboarding; spending needs; share of wallet; merchant coding; active and dormant stocks; funding and `MAL` settlement | `81-share-of-wallet-stage5-handoff.md`, remediation `86-stage5-remediation-handoff.md` | Delivered 2026-12-26 (`83cb572`) |

After Stage 5, in this order:

| Step | Delivers | Handoff | Starts when |
|---|---|---|---|
| Flood remediation | One retry rule for a failed payable; failure messages that do not repeat while the failure is unchanged; issuer own funds open at 15,000 | `88-settlement-message-flood-handoff.md` | Delivered 2026-12-27 (`b1aeb51`) |
| Load cadence and funds share | `loads_per_month` and `withdraws_per_month`; default world holds about 25% of wallet funds on the cards on the first day of month 2 | `89-load-cadence-and-funds-share-handoff.md` | Delivered 2026-12-27 (`52a9612`) |

ADR-0005 is closed. The owner confirmed the default-world load targets Alpha `200` and Beta `120` on 2026-12-27. ADR-0006 is closed. ADR-0007 is accepted. Handoff `91` was delivered 2026-12-27. The owner ruled that only overdue invoices count in the unpaid aggregate.

Done, for each stage:

- Every acceptance criterion of its handoff is met and covered by tests.
- The default config and the pipeline fixture are migrated in place, and the full test suite passes.
- No engine path, config or test depends on behavior the stage retires.
- `CLAUDE.md` reflects the new codes and layout.

Before a stage starts:

- The stage before it is delivered.
- The owner has reviewed the architect-derived decisions that stage rests on. Decisions 16–31 were reviewed on 2026-12-24. Decisions 34–36 and 41–44 were reviewed on 2026-12-26.

Not on this track: interchange and merchant discount (**`21-fee-economics.md`**), a second scheme or processor, provider attractiveness.

---

## Fee economics (chapter `21`)

This track is separate from World Builder. Interchange is not part of ADR-0012.

| Step | Delivers | Handoff | Starts when |
|---|---|---|---|
| Interchange and scheme pass-through | Interchange as a fee between acquirer and issuer; scheme pass-through of that fee; merchant discount when specified | later handoff | Not started. Chapter `21` is still a stub. |
| Scheme and processor fee schedules | Runtime for tiers, periodic triggers, and fee filters, if chapter `21` makes those drivers binding | later handoff | After the interchange contract, or earlier if the owner splits the work. |

---

## Client history track (ADR-0006)

This track bounds what the TUI holds and moves recent history to the server. It is separate from the consumer payment flow track. Stages are delivered in order.

| Stage | Delivers | Handoff | Starts when |
|---|---|---|---|
| 1 | TUI holds a window of recent ticks; display work no longer grows with the run. The Messages list is bounded by the line cap | `82-tui-bounded-history-stage1-handoff.md` | Delivered 2026-12-27 (`05b800c`) |
| 2 | Server event history store, `GET /history/events`, snapshot carries open obligations and totals | `83-event-history-store-stage2-handoff.md` | Delivered 2026-12-27 (`195b834`, clarification `95f3f27`) |
| 3 | TUI fills its window on connect and steps back through older ticks | `84-tui-history-browse-stage3-handoff.md` | Delivered 2026-12-27 (`30fde73`). ADR-0006 closed. |

Done, for each stage:

- Every acceptance criterion of its handoff is met and covered by tests.
- The full test suite passes.
- `CLAUDE.md` reflects the change.

Relation to the consumer payment flow track:

- Stage 1 and Stage 3 change the client only and do not wait for any stage of ADR-0005.
- Stage 2 changes the engine and waits only for Stage 1 of ADR-0005 to be committed.
- Later stages of ADR-0005 add event and snapshot fields. The history store keeps whole payloads and needs no change for them.

ADR-0006 is closed. Open questions 1–5 stay outside this close.

---

## TUI section layout

This step is separate from the client history track. It changes the client only.

| Step | Delivers | Handoff | Starts when |
|---|---|---|---|
| Section layout | Sub-tabs and scope selectors on World, Books and Accounts; detail panes on Obligations, Messages and Logs | `90-tui-section-layout-handoff.md` | Delivered 2026-12-27 (`05b800c`), with handoff `82` |

Done when every acceptance criterion of the handoff is met and covered by tests, and the full test suite passes.

---

## Non-payment consequences (ADR-0007)

This step is separate from the closed ADR-0005 and ADR-0006 tracks. ADR-0008 money storage stays on its own track and is not part of this handoff.

| Step | Delivers | Handoff | Starts when |
|---|---|---|---|
| Non-payment consequences | Creditor-authored warning, penalty and disable_tx; TUI `DisableTx` / `EnableTx` against one counterparty | `91-non-payment-consequences-handoff.md` | Delivered 2026-12-27 (`e97a0dc`). Owner ruled that only overdue invoices count. |

Done when every acceptance criterion of the handoff is met and covered by tests, and the full test suite passes.

---

## Money storage (ADR-0008)

This step starts after ADR-0007 handoff `91` is delivered.

| Step | Delivers | Handoff | Starts when |
|---|---|---|---|
| Money storage | Cash-in-hand and claims on a custodian; default bank; issuer cash at the correspondent | `92-money-storage-handoff.md` | Implemented 2026-12-28 (`7091103`). Third fix pass `2d9ea58` (decisions 95–104) is on `main` and not accepted. Decision 105 is ready for the next pass. Decisions 107 and 108 leave current behavior. Decision 95 retires payment failure for good from this delivery. |
| Customer-funds rebalance | An agent may rebalance its `customer_funds_container` from its own funds so settlement obligations can still be met after a clearing the container could not cover. | later handoff | Deferred. Not part of handoff `92`. |
| Payment failure actions | A payment that cannot complete takes another action instead of retrying forever. A settlement demand or invoice stays due, because another party requested it. A payment need that starts with the paying agent may pay what it can. | later handoff | Deferred. Not part of handoff `92`. |

Done when every acceptance criterion of the handoff is met and covered by tests, and the full test suite passes.

---

## Web client (ADR-0009)

This track is separate from the main pipeline. Specs land on `main`. Implementation lands on branch `web-client`.

| Step | Delivers | Handoff | Starts when |
|---|---|---|---|
| TUI parity | Serve the React UI; session; run controls; World, Pipeline, Books, Accounts, Obligations, Messages, Logs | `93-web-client-handoff.md` | Delivered and merged 2026-12-28 (`3825345`). |
| Filters and World layout | Web filters, closed obligations, merged World / Agents, in-app links | `94-web-client-filters-handoff.md` | Delivered on `web-client` 2026-12-29 (`e88236f`, `b91f2de`). Merged to `main` 2026-12-30. |
| Neighborhood flows | Web Flows section, adjustable hop count, snapshot `bound_products` | `95-neighborhood-flows-handoff.md` | Delivered on `web-client` 2026-12-30 (`65819ce`, `4a1f1a9`, `b5b6473`). Merged to `main` 2026-12-30. Review accepted. |
| Gate labels and container kinds | Web gate groups that name every counterparty or one counterparty; Balances rows that say cash in hand or claim, with links | `96-web-gates-and-container-kinds-handoff.md` | Delivered on `web-client` 2026-12-30 (`d9589ad`, `4387b28`). Merged to `main` 2026-12-30. Review accepted. |
| Flows navigation | Focus picker, canvas pan and zoom, layered layout, Transfers and Payments names, tick motion, Open in Flows | `103-flows-navigation-handoff.md` | Ready 2027-01-01. Not delivered. |
| Slim TUI | TUI reduced to world-level controls, status, a short live log and a world summary | later handoff | Unblocked. Handoff not written. |

Done when every acceptance criterion of the handoff is met and covered by tests. Time-series charts stay after this track. The neighborhood diagram is handoff `95`. Filters, the merged World pane and the in-app links are handoff `94`.

---

## World Builder editor (ADR-0012)

This track was built on branch `world-builder` and merged to `main` on 2026-12-31. Later specs and implementation land on `main`.

| Step | Delivers | Handoff | Starts when |
|---|---|---|---|
| Editor, kits, MCP, and in-app assistant | Create and modify a world through named operations; preview, undo, and saved drafts; structured widgets; guided delete; assistant limited to those operations | `98-world-builder-editor-handoff.md` | Delivered and merged to `main` 2026-12-31. Review ruled 2027-01-02. |
| Views, minimap, and kit review | Six readable views, a minimap that shows nodes outside the view, and kit rulings 32–38 | `105-world-builder-views-handoff.md` | Ready 2027-01-02. |
| Local fee documents | Parse confidential processor and MCBS documents on a local instance and import runnable fee lines | `100-world-builder-fee-documents-handoff.md` | Ready. Starts after handoff `105`. |
| MCP interoperability | Stdio MCP server addable to Claude Code, Cursor, and other hosts, with learning-path resources and prompts | part of handoff `98`, contracts `101` and `102` | Delivered with handoff `98`. Undo and export are in its review fixes. |
