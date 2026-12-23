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

*Updated 2026-12-22.*

- Decisions 1–5 are implemented and covered by the tests listed below.
- Decisions 1–3 landed in commit `b45bc29` (engine, TUI, tests).
  - That commit was authored by the architect/analyst agent, outside the role boundary in `CLAUDE.md`.
- Decisions 4–5 were completed in commit `b1b2b87`, which builds on the `b45bc29` engine control flow and adds the follow-up work below.
- The two lines of work were reconciled in merge `58544bc`. Verification on that merge: full `tests/` suite, 278 passed.

## Follow-ups

| # | Follow-up | Status | Evidence |
|---|---|---|---|
| 1 | Review commit `b45bc29` as implementation owner | **Open** | No record of an implementation-owner review exists. See below. |
| 2 | Remove the retired intake-freeze surface from the engine | Closed in `b1b2b87` | No retired name remains under `engine/`. Absence is asserted in `test_pause_during_intake_completes_tick_then_pauses` and `test_snapshot_includes_run_mode_and_world_generation`. |
| 3 | Remove the retired intake-freeze surface from the TUI | Closed in `b1b2b87` | No retired name remains under `client/` or in `tests/test_tui.py`. |
| 4 | Emit `pause_cancelled` and reflect it in the TUI | Closed in `b1b2b87` | Engine: `test_resume_during_pause_pending_emits_pause_cancelled` (asserts the in-progress `tick_id`). TUI: `test_pause_requested_then_cancelled_updates_status_line`. |
| 5 | Integration-level test for pause requested after intake close | Closed in `b1b2b87` | `test_pause_after_intake_close_during_real_tick_pauses_after_commit` drives a real tick and holds it between `tick_intake_window_closed` and `tick_committed` with a gating subscriber queue. |

### Open item: implementation-owner review (follow-up 1)

- Accept: Claude confirms the engine pause/resume control flow against decisions 1–3, or raises discrepancies back to spec.
- Scope is now the merged engine code, not `b45bc29` alone, since `b1b2b87` builds on it.
- Existing test coverage of decisions 1–3, for the reviewer's reference:
  - Decision 1 and decision 2 (tick in progress): `test_pause_during_intake_completes_tick_then_pauses`.
  - Decision 2 (no tick in progress): `test_pause_between_ticks_pauses_immediately`.
  - Decision 3: `test_resume_cancels_pause_pending_during_intake`.
