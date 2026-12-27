# TUI Message Flood and Issuer Fee Funding — Review Note for ADR-0006

**Status:** Ruled by the owner on 2026-12-27. The flood rules and the issuer opening float are in handoff `88`. Load cadence and the funds-share calibration were delivered in handoff `89` (`52a9612`). ADR-0005 is closed. The Messages bound stays with ADR-0006. Non-payment consequences are ADR-0007, now accepted. This note itself is not a contract. Raised by the project owner with the implementation agent on 2026-12-26, after ADR-0005 Stage 5 and its remediation (`86`) were delivered (`83cb572`).
**Direction:** Implementation → architecture. This note records what was observed in a long run of the default world, what the engine actually does, and the decisions the architect should take before or within ADR-0006 (handoffs `82`–`84`). It changes no contract. The implementation agent will change runtime behaviour on the items below only against a numbered spec or handoff.
**Binding level:** Non-binding review note. Behaviour stays governed by ADR-0005, ADR-0006 and chapters `33`, `40`, `41`, `52` and `60` as they stand today.

## What the owner saw

Running the default config (`configs/prototype_v3_runtime_example.yaml`) from a cold start, the TUI became unresponsive around tick 66. Restarting the TUI helped for a couple of ticks, then it froze again. The Messages view was flooded with critical `insufficient_funds` messages for the issuer, for example:

```
critical · insufficient_funds · agent=vendor_alpha · entity=inv_fee_funding_rail_load_2026-05-01_prod_bank_transfer_vendor_alpha_payable
```

"Open in Obligations" on such a message flickered and returned to Messages; the Obligations view showed nothing unpaid. The owner asked whether there is a log or dump to hand over.

## What the engine does (reproduced headless, 75 ticks, 3.8 s)

1. **Both issuers run out of fee money from tick 36.** The issuer pays fee invoices from its `own_funds_container` (the `fee` payment policy of `prepaid_card_pipeline`). That container is fed only by `fee_issuer_cardholder_2pct`, the 2% sweep of cleared card purchases. Under share of wallet the cards carry about 1% of the Pop's spend (see `41-balance-knobs.md` §Consumer funds, calibration notes), so the sweep is a few hundred a month. At tick 75 Alpha held 2,434 USD and Beta 217 USD of own funds against monthly fee invoices of roughly 10,000 each. The issuers' 10M settlement containers are never drawn on for fees.

2. **The large fees are not spend-driven.** The two invoices that fail are:
   - `fee_processor_card_issue`: `count_cost` 0.50 per onboarded unit on the `Card-Issue` leg of `Onboard`. The whole 10,000-person Pop onboards within the first month, so the invoice is about 5,000 per issuer regardless of spend.
   - `fee_funding_rail_load`: `count_cost` 0.10 per `Load` at the rail. The `Load` count is `active_count × daily_load`, roughly 9,000 × 0.25 = 2,250 loads a tick, so about 5,100 per issuer per month, again regardless of spend.
   The spend-driven scheme and processor transaction fees are small, as expected. Fee expense is priced on volume-insensitive counts (onboarding, funding) while fee income is a percentage of a volume that share of wallet made small. In Stages 3 and 4 the card carried the whole spend of the onboarded population and the sweep covered the fees; Stage 5 also moved the load fee onto the rail's `Load`, where its count is persons loading.

3. **A stuck invoice is retried every tick and emits a critical message on every attempt.** An unpaid payable stays open; autopay retries it each tick (`PipelineExecutor._attempt_autopay`) and each failed attempt emits `operator_message_event` with `severity critical`, `message_type insufficient_funds`. Spec `52` §Message and action acknowledgement contract lists the message but says nothing about repetition or de-duplication. From tick 36 the default world emits 9 to 18 such messages per tick, 444 by tick 75, and the count grows with every new monthly invoice that cannot be paid.

4. **Stage 5 tripled the rate.** The post-step settlement pass repeats until a round pays nothing (ADR-0005 decision 44). A normal tick has three rounds (loads; their follow-up demands; an empty round), and the failed payables are retried in every round, so one stuck invoice produces three messages per tick instead of one. This is an implementation regression of handoffs `81` / `86`, not a spec rule.

5. **The TUI cannot absorb it.** `client/tui.py` keeps every `operator_message_event` in an unbounded list (`_messages`) and re-renders the whole Messages view on each new one. The cost grows with the list and the client stops responding. A restart empties the list, which is why it ran a few more ticks before freezing again.

6. **Drill-through fails after a restart by design of the current stream.** Obligations are built from `invoice_transaction_event`s received on the live stream. The invoices in question were issued on the first of February and March; a TUI started later never saw them, so "Open in Obligations" has nothing to select. The engine's `_open_payables` still holds them unresolved.

7. **There is no log or dump to hand over.** The pipeline event store is an in-memory SQLite database (`PipelineStore(":memory:")`, `engine/simulation/engine.py`), the TUI persists nothing, and the API exposes only `GET /snapshot` (containers and the last 20 outcomes) and the live `GET /events` stream.

## Why this belongs with ADR-0006

ADR-0006 (bounded client history and server event history) is the home of items 5–7:

- **Stage 1, handoff `82` (client only):** the TUI holds a bounded window of recent ticks. The message list is the unbounded structure that froze the client; the handoff should state the bound for messages explicitly (per tick, or per message type and entity), and how the Messages view behaves when older messages fall out of the window. The freeze is a worked example of why the bound is needed.
- **Stage 2, handoff `83` (server store, `GET /history/events`):** a stuck invoice issued weeks ago is exactly the entity a reconnecting client has to recover; the store has to carry `invoice_transaction_event` and `settlement_resolution_event` far enough back for the Obligations view to resolve a message's `invoice_id`. `debug_history_max_ticks` is 30 in the default config; a monthly invoice is older than that by the time it has failed for a month. The store would also be the dump the owner asked for.
- **Stage 3, handoff `84` (TUI reads history):** the drill-through from a message to its invoice is the first use case that needs the history, not the live window.

Items 1–4 are not ADR-0006, but ADR-0006's bounds are sized by them: a per-tick repetition rule for failed payments decides how many messages a window of N ticks holds.

## Decisions requested

| # | Question | Owner | Implementation agent's view |
|---|---|---|---|
| 1 | Should a failed payable be attempted once per tick rather than once per settlement round? | Architect (spec `33` §Stage 5, the repeating pass) | Yes. The repeat exists so that same-day follow-ups settle in the same tick; a payable that failed this tick can only succeed in a later round if its source container was credited meanwhile, and that case can be kept by re-attempting only when the source balance changed. An implementation fix; no behaviour the specs describe is lost. |
| 2 | How often does a stuck invoice emit `insufficient_funds`? Every attempt (today), once when it first fails and on each status change, or once per tick with an attempt counter on the message? | Architect (spec `52` §Message and action acknowledgement contract) | Once when it fails and again only when something changes (amount, source balance, hold) gives the operator a signal without a flood. The settlement resolution events already record every failed attempt if an audit trail is wanted. |
| 3 | How does an issuer fund its fees? Pay fees from the settlement container, give the issuer a revenue line, price `fee_funding_rail_load` on amount rather than count, lower the placeholder `count_cost`s, or accept that the default world's issuers go broke as a scenario fact. | Owner / architect (spec `41` balancing, spec `21` fee economics) | A config and calibration decision. The shipped values are placeholders from Stage 3, when the card carried the whole spend. Whatever is chosen should also decide whether a world in which fees are structurally unpayable should load with a warning. |
| 4 | Should the default world's own-funds and load parameters be rebalanced so the cards hold a meaningful share of wallet (today about 1%), as the Stage 5 completion condition in `11-scenarios.md` seems to intend? | Owner / architect (spec `41`) | Income 30 per unit against spend demand 9 per unit makes own funds grow without bound (spec `41` already says so); a higher `load_target_amount` or `daily_load`, or income closer to demand, moves the share. Not an engine change. |
| 5 | Bound the TUI message list, and define the Messages view's behaviour at the bound. | Architect (ADR-0006 handoff `82`) | Part of Stage 1's window, with the bound stated per message type so one stuck invoice cannot evict everything else. |
| 6 | Make the server history long enough, and the Obligations drill-through history-aware, so a message about an old invoice resolves after a reconnect. | Architect (ADR-0006 handoffs `83`, `84`) | `debug_history_max_ticks` as the store depth is too short for monthly invoices; open payables may need to be served as state (they are in `_open_payables`) rather than replayed as events. |

## What the implementation agent will do without further instruction

Nothing on the engine or the TUI. Item 1 is an implementation fix of a Stage 5 regression and item 5 is a one-line cap; both are small, but item 5 is inside ADR-0006 Stage 1's scope and item 1 interacts with item 2, so both wait for the architect's word. If the owner wants the flood stopped before the architect answers, item 1 alone (one attempt per failed payable per tick) brings the default world back to the pre-Stage-5 rate of one message per stuck invoice per tick and can be done on request.

## Reproduction

Run from the repository root; it prints the message count per tick from the first failure and the unresolved payables at the end.

```python
import asyncio, yaml, pathlib, tempfile, collections
from engine.config.loader import load_config
from engine.simulation.engine import SimulationEngine

data = yaml.safe_load(open("configs/prototype_v3_runtime_example.yaml", encoding="utf-8"))
data["simulation"]["tick_wall_clock_base_ms"] = 0
data["simulation"]["intake_window_ms"] = 1
path = pathlib.Path(tempfile.gettempdir()) / "pm_t75.yaml"
path.write_text(yaml.safe_dump(data), encoding="utf-8")
cfg, _ = load_config(path)
eng = SimulationEngine(cfg, config_path=path)
eng.state_from_idle()

async def main():
    q = eng.subscribe()
    for tick in range(1, 76):
        await eng._run_one_tick(next_day_mode=True)
        events = []
        while True:
            try:
                events.append(await asyncio.wait_for(q.get(), timeout=0.02))
            except asyncio.TimeoutError:
                break
        msgs = [e["data"] for e in events if e["event"] == "operator_message_event"]
        if msgs:
            print(tick, eng.simulation_date, len(msgs), collections.Counter(m["message_type"] for m in msgs))
    print([(p.invoice_id, p.amount) for p in eng._pipeline_executor._open_payables.values() if not p.resolved])

asyncio.run(main())
```
