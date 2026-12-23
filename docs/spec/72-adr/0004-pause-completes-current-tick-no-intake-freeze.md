# ADR 0004: Pause Completes the Current Tick; Intake Freeze Removed

- **Status:** Accepted
- **Date:** 2026-12-20
- **Supersedes (behavioral drift):** prototype runtime behavior where **Pause** during an open intake window froze the intake countdown until **Resume**

## Context

`10-player-journey.md` and `30-architecture.md` have always stated that pause stops the run at the end of the current tick and that there is no mid-tick interactive pause.

The prototype runtime drifted from that intent. Pausing while the intake window was open froze the intake countdown and waited for **Resume** to release it. **Resume** also cleared the pause request. Combined, the two rules meant:

- A paused state could only be reached by pressing **Pause** in the short slice between intake close and the next intake open.
- With the shipped timing (`tick_wall_clock_base_ms = 10000`, `intake_window_ms = 9500`) that slice is about 0.5 s of every 10 s tick.
- In every other case the run sat in **pause pending / intake frozen** indefinitely, and the only way out was **Resume**, which resumed continuous play instead of pausing.

Operators could not reliably pause the simulation, and **Next Day** (which requires `paused`) was effectively unreachable from continuous play.

## Decision

1. **Pause never freezes intake.**
   - The intake window of an in-progress tick always runs to its configured (speed-adjusted) end.
   - Commands submitted during that remaining intake are still applied in that tick.

2. **Pause takes effect at the tick boundary.**
   - If a tick is in progress when **Pause** is requested, the run enters `pause_pending`, the tick runs to commit, and the run then becomes `paused`.
   - If no tick is in progress (the last tick has committed and the engine is in the inter-tick wait), the run becomes `paused` immediately and the next tick does not start.

3. **Resume during `pause_pending` cancels the pause.**
   - Continuous play carries on without interruption.
   - **Resume** from `paused` starts continuous play as before.

4. **Intake-freeze contract surface is retired.**
   - Events `intake_countdown_paused` and `intake_countdown_resumed`.
   - Snapshot fields `intake_frozen` and `intake_remaining_ms`.
   - `pause_requested.freeze_intake`.
   - Servers must not emit these; clients must not depend on them.

5. **Pause state changes must be observable on the stream.**
   - `pause_requested` when a pause is accepted.
   - `pause_cancelled` when **Resume** cancels a pending pause.
   - A `state_snapshot` with `run_mode = paused` once the run is paused.

Normative wording lives in `12-ui-ux-spec.md`, `51-api-contract.md`, `52-realtime-ui-protocol.md`, and `60-screen-specs.md`.

## Consequences

- **Positive:** Pause is reachable from any point in a tick; worst-case latency from request to `paused` is one tick budget.
- **Positive:** Runtime matches the long-standing intent in `10` and `30`; no mid-tick state needs to be modelled or persisted.
- **Positive:** Determinism contract is unaffected. Pause only decides whether another tick starts; it never changes what a tick computes.
- **Tradeoff:** The operator can no longer hold an intake window open indefinitely to compose commands for the current tick. Commands composed while `paused` apply in the next tick instead.
- **Tradeoff:** A pause requested early in a long intake window takes up to the full tick budget to land. If that proves too slow in play, the remedy is shorter tick budgets or higher speed, not a return to freezing intake.

## Implementation status and provenance

- The engine, TUI, and test changes for decisions 1–3 landed in commit `b45bc29`.
- That commit was authored by the architect/analyst agent, outside the role boundary in `CLAUDE.md`. It has not been through Claude's implementation review.
- Verification at merge time: full `tests/` suite, 263 passed.
- Decision 4 is only partly implemented and decision 5 is partly unmet; see follow-ups.

## Required follow-ups (Claude handoff)

Each item is runtime work owned by Claude. Acceptance criteria are stated per item.

1. **Review commit `b45bc29` as implementation owner.**
   - Accept: Claude confirms the engine pause/resume control flow against decisions 1–3, or raises discrepancies back to spec.

2. **Remove the retired intake-freeze surface from the engine.**
   - Scope: internal `_intake_frozen` / `_intake_remaining_ms` state; `intake_frozen` and `intake_remaining_ms` in `state_snapshot`; `freeze_intake` in `pause_requested`.
   - Accept: none of those names appear in any emitted payload or in `GET /snapshot`; full test suite passes.

3. **Remove the retired intake-freeze surface from the TUI.**
   - Scope: handlers for `intake_countdown_paused` / `intake_countdown_resumed`; `FROZEN` intake status and `Intake frozen:` countdown; `intake_frozen` handling in snapshot application; tests that feed those names.
   - Accept: the TUI neither reads nor renders any retired name; TUI tests pass.

4. **Emit `pause_cancelled` and reflect it in the TUI.**
   - Defect today: when **Resume** cancels a pending pause the server emits nothing, so the TUI status line keeps showing `PAUSE PENDING` until the next post-commit snapshot (up to one tick budget).
   - Accept: cancelling a pending pause emits `pause_cancelled` with the in-progress `tick_id`; the TUI status line returns to `RUNNING` on receipt without waiting for a snapshot; covered by an engine test and a TUI test.

5. **Add an integration-level test for pause requested after intake close.**
   - Today this case is covered only by a unit-style test that sets engine flags directly, because the post-intake slice has no observable yield point.
   - Accept: a test drives a real tick, requests pause after `tick_intake_window_closed` and before `tick_committed`, and asserts `pause_after_tick_commit` followed by `paused`; or Claude documents why this cannot be made deterministic.
